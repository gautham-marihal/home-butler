import logging

import httpx2

from home_butler.agent import confirmations
from home_butler.agent.conversation import run_turn
from home_butler.agent.model import AgentBusyError, AgentNotReadyError, AgentUnavailableError
from home_butler.bot import members
from home_butler.core.errors import ConflictError, NotFoundError, NotReadyError
from home_butler.core.money import to_rupees
from home_butler.db.models import CheckoutStatus, ConfirmationStatus
from home_butler.households.service import household_today
from home_butler.inputs import readings
from home_butler.inputs.speech import SPEAK_LIMIT
from home_butler.pantry import items
from home_butler.swiggy import accounts, addresses, connect, picks
from home_butler.swiggy import checkout as checkout_service
from home_butler.swiggy.oauth import OAuthError
from home_butler.swiggy.tools import SwiggyAuthError, SwiggyError
from home_butler.web import auth

# What the bot says and does, without Telegram itself (telegram_app.py does the sending).
#
# A message in is a dict: {"chat_id", "is_group", "user_id", "user_name", "text"}.
# A reply out is a dict: {"text", "buttons"}; buttons is a list of (label, data) pairs,
# where data starting with https:// makes a link button. "stacked": True puts one per row.
# deps is a dict: {"get_model", "get_transcriber", "get_speaker", "get_photo_reader",
# "get_frames", "gateway", "locks", "admins", "bot_username"}.
# A reply may also have "voice": MP3 bytes sent as a voice note with it.

log = logging.getLogger("home_butler.bot")

MAX_LENGTH = 4000  # Telegram allows 4096 characters in one message
ANSWER_LENGTH = 190  # and 200 in a button's pop-up answer

HELP = (
    "Talk to me like a person: tell me what you have, what ran out, or ask for this "
    "week's list. I place an order only after you tap Confirm.\n\n"
    "/swiggy - connect Swiggy Instamart, or change the delivery address\n"
    "/invite - a one-time link for someone in your home\n"
    "/link - use me in this family group\n"
    "/new - start a fresh chat\n"
    "/help - this message"
)
STRANGER = (
    "This is a private home assistant. Ask someone in your home for an invite link.\n"
    "Your Telegram id is {user_id}."
)
ADMIN_START = "Welcome! Start your household with /newhousehold <name>, e.g. /newhousehold Our home"
CHECK_PAYMENT = "I've paid - check"
WEB_LOGIN = "login_"  # /start login_<code> comes from the web app's login page
CONNECT_SWIGGY = "Connect Swiggy"
LINK_REQUEST = "Help me match the products from my Swiggy orders to my pantry items."
BUTTON_TEXT = 60  # characters of an address shown on its button


def reply(text, buttons=None, stacked=False):
    out = {"text": text, "buttons": buttons}
    if stacked:
        out["stacked"] = True
    return out


def split_text(text):
    # Long answers go out as several messages, cut at line breaks where possible
    parts = []
    while len(text) > MAX_LENGTH:
        cut = text.rfind("\n", 0, MAX_LENGTH)
        if cut <= 0:
            cut = MAX_LENGTH
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        parts.append(text)
    return parts


# --------------------------------------------------
# 1. COMMANDS
# --------------------------------------------------


async def on_command(session, deps, msg, command, args, now):
    user_id = msg["user_id"]
    member = members.member_for_user(session, user_id)

    if command == "start":
        if msg["is_group"]:
            return [reply("Send /link here to use me in this group.")]
        if args and args[0].startswith(WEB_LOGIN):
            return web_login_question(member, msg, args[0].removeprefix(WEB_LOGIN))
        if args:
            return join_with_invite(session, msg, args[0], now)
        if member is not None:
            return [reply(f"Hello {member.name}!\n\n{HELP}")]
        if user_id in deps["admins"]:
            return [reply(ADMIN_START)]
        return [reply(STRANGER.format(user_id=user_id))]

    if command == "newhousehold":
        if msg["is_group"] or user_id not in deps["admins"]:
            return [reply("Only the bot's owner can start a household, in a private chat.")]
        try:
            member = members.start_household(session, user_id, msg["user_name"], " ".join(args))
        except (ConflictError, ValueError) as exc:
            return [reply(str(exc))]
        return [
            reply(
                f"Your household is ready, {member.name}. Send /invite to add the people "
                f"you live with.\n\n{HELP}"
            )
        ]

    # Everything below is for members only; strangers get nothing in groups
    if member is None:
        if msg["is_group"]:
            return []
        return [reply(STRANGER.format(user_id=user_id))]

    if command == "invite":
        if msg["is_group"]:
            # A link posted in a group could be used by anyone there
            return [reply("Send /invite to me in a private chat.")]
        invite = members.make_invite(session, member, now)
        link = f"https://t.me/{deps['bot_username']}?start={invite.code}"
        return [
            reply(
                f"Send this link to one person you live with. It works once, for "
                f"{members.INVITE_DAYS} days:\n{link}"
            )
        ]

    if command == "link":
        if not msg["is_group"]:
            return [reply("Send /link inside the family group you want me in.")]
        try:
            members.link_group(session, msg["chat_id"], member, now)
        except ConflictError as exc:
            return [reply(str(exc))]
        return [reply("This group is linked. Mention me or reply to me to talk.")]

    if command == "swiggy":
        if msg["is_group"]:
            # A login link posted in a group could be used by anyone there
            return [reply("Send /swiggy to me in a private chat.")]
        return await swiggy_command(session, deps, member, msg["chat_id"], now)

    if command == "new":
        chat = members.chat_for_message(session, msg["chat_id"], msg["is_group"], user_id, now)
        if chat is None:
            return [reply("Send /link here first.")]
        chat.conversation_id = None
        return [reply("Fresh start. What do you need?")]

    return [reply(HELP)]


def web_login_question(member, msg, code):
    # Opened from the web app's "Log in with Telegram": ask first, so a link someone else
    # sent cannot log their browser into this household
    if member is None:
        return [reply(STRANGER.format(user_id=msg["user_id"]))]
    text = (
        "Log in to Pantrio on the web?\n"
        'Only tap if you just pressed "Log in with Telegram" yourself.'
    )
    return [reply(text, [("Log in on the web", f"weblogin:{code}")])]


def join_with_invite(session, msg, code, now):
    try:
        member = members.join(session, code, msg["user_id"], msg["user_name"], now)
    except (ConflictError, NotFoundError) as exc:
        return [reply(str(exc))]
    return [reply(f"Welcome, {member.name}! You are in.\n\n{HELP}")]


# --------------------------------------------------
# 2. TALKING TO THE AGENT
# --------------------------------------------------


def not_for_us(msg):
    # Strangers: a note in a private chat, silence in a group
    if msg["is_group"]:
        return []
    return [reply(STRANGER.format(user_id=msg["user_id"]))]


async def on_text(session, deps, msg, now):
    chat = members.chat_for_message(session, msg["chat_id"], msg["is_group"], msg["user_id"], now)
    if chat is None:
        return not_for_us(msg)
    session.commit()
    return await agent_turn(session, deps, chat, msg["text"], now)


async def on_voice(session, deps, msg, audio, filename, now):
    # A voice note: checked to be from the household first, so strangers cost nothing
    chat = members.chat_for_message(session, msg["chat_id"], msg["is_group"], msg["user_id"], now)
    if chat is None:
        return not_for_us(msg)
    session.commit()

    try:
        transcribe = deps["get_transcriber"]()
        text = await transcribe(audio, filename)
    except AgentNotReadyError as exc:
        return [reply(f"Voice notes are not set up yet: {exc}")]
    except (AgentBusyError, AgentUnavailableError, ValueError) as exc:
        return [reply(str(exc))]
    if not text:
        return [reply("I could not hear any words in that voice note.")]

    # Show what was heard, so a wrong word is easy to spot
    answers = await agent_turn(session, deps, chat, text, now)
    await add_spoken_reply(deps, answers)
    return [reply(f'Heard: "{text}"')] + answers


async def add_spoken_reply(deps, answers):
    # Voice in, voice out: the answer's words (not the order buttons) as a voice note on
    # the first answer. Without ElevenLabs set up, or if it fails, the text alone is sent.
    words = "\n".join(r["text"] for r in answers if not r["buttons"])
    if not words or len(words) > SPEAK_LIMIT:
        return
    try:
        speak = deps["get_speaker"]()
        voice = await speak(words)
    except AgentNotReadyError:
        return
    except (AgentBusyError, AgentUnavailableError, ValueError) as exc:
        log.info("No spoken reply: %s", type(exc).__name__)
        return
    for r in answers:
        if not r["buttons"]:
            r["voice"] = voice
            return


async def on_photo(session, deps, msg, images, now):
    # A photo (or video frames) of the fridge, a shelf or a bill: read it, then wait for Save.
    # images is a list of (bytes, mime type); msg["text"] is the caption, if any.
    chat = members.chat_for_message(session, msg["chat_id"], msg["is_group"], msg["user_id"], now)
    if chat is None:
        return not_for_us(msg)
    session.commit()
    return await read_and_ask(session, deps, chat, msg, images, msg["text"], now)


async def on_video(session, deps, msg, video, duration_s, now):
    # A short kitchen video: a few frames from it are read like photos
    chat = members.chat_for_message(session, msg["chat_id"], msg["is_group"], msg["user_id"], now)
    if chat is None:
        return not_for_us(msg)
    session.commit()

    try:
        frames = await deps["get_frames"](video, duration_s)
    except NotReadyError as exc:
        return [reply(f"Videos are not set up yet: {exc}")]
    except ValueError as exc:
        return [reply(str(exc))]

    hint = f"These {len(frames)} pictures are frames from one video: count each thing once."
    if msg["text"]:
        hint += f" {msg['text']}"
    images = [(frame, "image/jpeg") for frame in frames]
    return await read_and_ask(session, deps, chat, msg, images, hint, now)


async def read_and_ask(session, deps, chat, msg, images, hint, now):
    names = [item.name for item in items.list_items(session, chat.household_id)]
    try:
        read = deps["get_photo_reader"]()
        reading = await read(images, names, hint)
    except AgentNotReadyError as exc:
        return [reply(f"Photos are not set up yet: {exc}")]
    except (AgentBusyError, AgentUnavailableError, ValueError) as exc:
        return [reply(str(exc))]
    if reading["kind"] == "unclear" or not reading["lines"]:
        return [reply("I could not see groceries or a bill in that. Try a clearer photo.")]

    member = members.member_for_user(session, msg["user_id"])
    row = readings.create_reading(session, chat.household_id, member.id, reading, now)
    session.commit()
    buttons = [("Save", f"photo:save:{row.id}"), ("Cancel", f"photo:cancel:{row.id}")]
    return [reply(readings.summary(reading), buttons)]


async def agent_turn(session, deps, chat, text, now):
    # Proposals already shown, so only new ones get buttons
    shown = set()
    if chat.conversation_id is not None:
        for proposal in confirmations.pending(session, chat.conversation_id):
            shown.add(proposal.id)

    try:
        turn = await run_turn(
            session,
            deps["get_model"](),
            deps["gateway"],
            deps["locks"],
            household_id=chat.household_id,
            text=text,
            conversation_id=chat.conversation_id,
            now=now,
        )
    except AgentNotReadyError as exc:
        return [reply(f"The assistant is not set up yet: {exc}")]
    except (AgentBusyError, AgentUnavailableError) as exc:
        return [reply(str(exc))]
    except ConflictError as exc:
        return [reply(f"{exc}. Send /new to start a fresh chat if this keeps happening.")]

    chat.conversation_id = turn["conversation"].id
    session.commit()

    replies = []
    for part in split_text(turn["reply"]):
        replies.append(reply(part))
    if turn["picks_shown"]:
        board = picks_reply(session, chat.household_id)
        if board is not None:
            replies.append(board)
    for proposal in turn["proposals"]:
        if proposal.id not in shown:
            replies.append(proposal_reply(proposal))
    needs = turn["swiggy_needs"]
    if needs and chat.is_group:
        replies.append(reply("Send /swiggy to me in a private chat to set up Swiggy."))
    elif needs == "login":
        replies.append(reply("Swiggy needs you to log in.", [(CONNECT_SWIGGY, "swiggy:login")]))
    elif needs == "address":
        buttons = [("Choose address", "swiggy:addresses")]
        replies.append(reply("Choose where Swiggy delivers.", buttons))
    return replies


async def on_agent_request(session, deps, msg, text, now):
    # Words a button asked the agent for (after the button itself was answered)
    chat = members.chat_for_message(session, msg["chat_id"], msg["is_group"], msg["user_id"], now)
    if chat is None:
        return not_for_us(msg)
    session.commit()
    return await agent_turn(session, deps, chat, text, now)


def pick_line(pick):
    # One pick of the board as a line of text
    if pick["status"] == "ordered":
        return f"✓ {pick['wanted']}: ordered"
    if pick["state"] == "not_found":
        return f"• {pick['wanted']}: not found on Swiggy"
    if pick["status"] == "suggested" and pick["state"] in ("at_home", "on_list"):
        return f"• {pick['wanted']}: {pick['note']}"

    text = f"{pick['wanted']}: {pick['name']}"
    if pick["size"]:
        text += f", {pick['size']}"
    if pick["price_paise"] is not None:
        text += f" · Rs {to_rupees(pick['price_paise'])}"
    if not pick["in_stock"]:
        text += " (out of stock)"
    if pick["status"] == "added":
        return f"✓ {text}"
    return f"• {text}"


def picks_reply(session, household_id):
    # The board as a message, with Add all while there is something left to add
    board = picks.board(session, household_id)
    if board is None:
        return None
    lines = [board["title"]]
    to_add = 0
    for pick in board["picks"]:
        lines.append(pick_line(pick))
        if pick["status"] == "suggested" and pick["state"] == "to_buy" and pick["in_stock"]:
            to_add += 1
    buttons = None
    if to_add:
        buttons = [(f"Add all {to_add} to the list", f"picks:addall:{board['picks'][0]['id']}")]
    return reply("\n".join(lines), buttons)


def proposal_reply(proposal):
    buttons = [
        ("Confirm order", f"order:confirm:{proposal.id}"),
        ("Decline", f"order:decline:{proposal.id}"),
    ]
    return reply(f"Order to confirm:\n{proposal.summary}", buttons)


# --------------------------------------------------
# 3. BUTTONS
# --------------------------------------------------
# on_button returns {"answer", "reply"}: a short pop-up, and the new text and buttons for
# the message the button was on (reply is None to leave it as it is).


async def on_button(session, deps, msg, data, now):
    if data.startswith("weblogin:"):
        try:
            auth.approve_login(session, data.removeprefix("weblogin:"), msg["user_id"], now)
        except NotFoundError as exc:
            return {"answer": short(exc), "reply": reply(str(exc))}
        text = "You are logged in on the web. Go back to your browser."
        return {"answer": "Logged in", "reply": reply(text)}

    if data.startswith(("swiggy:", "swaddr:")):
        member = members.member_for_user(session, msg["user_id"])
        if member is None or msg["is_group"]:
            return {"answer": "Send /swiggy to me in a private chat", "reply": None}
        return await swiggy_button(session, deps, member, msg["chat_id"], data, now)

    parts = data.split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        return {"answer": "This button is not used any more", "reply": None}
    kind, action, record_id = parts[0], parts[1], int(parts[2])

    chat = members.chat_for_message(session, msg["chat_id"], msg["is_group"], msg["user_id"], now)
    if chat is None:
        return {"answer": "Only the people in this household can do that", "reply": None}

    if kind == "order" and action in ("confirm", "decline"):
        return await order_button(session, deps, chat.household_id, action, record_id, now)
    if kind == "pay" and action == "check":
        return await payment_button(session, deps, chat.household_id, record_id, now)
    if kind == "photo" and action in ("save", "cancel"):
        return photo_button(session, chat.household_id, action, record_id, now)
    if kind == "picks" and action == "addall":
        return picks_button(session, chat.household_id, record_id, now)
    return {"answer": "This button is not used any more", "reply": None}


def picks_button(session, household_id, first_pick_id, now):
    # Add all from the board the button was under, if that board is still the one on show
    shown = picks.shown_picks(session, household_id)
    if not shown or shown[0].id != first_pick_id:
        return {"answer": "A newer list of products replaced this one", "reply": None}
    added = picks.add_all(session, household_id, now)
    session.commit()
    answer = f"Added {counted(len(added), 'item', 'items')} to the list"
    return {"answer": answer, "reply": picks_reply(session, household_id)}


def photo_button(session, household_id, action, reading_id, now):
    try:
        row = readings.get_reading(session, household_id, reading_id)
        text = readings.summary(row.reading).rsplit("\n\n", 1)[0]  # without the question
        if action == "cancel":
            readings.cancel(session, household_id, reading_id, now)
            return {"answer": "Cancelled", "reply": reply(f"{text}\n\nCancelled. Nothing saved.")}
        today = household_today(session, household_id, now)
        result = readings.save(session, household_id, reading_id, today, now)
    except NotFoundError as exc:
        return {"answer": short(exc), "reply": None}
    except ConflictError as exc:
        return {"answer": short(exc), "reply": reply(f"{text}\n\n{exc}.")}
    except ValueError as exc:
        # Nothing could be saved: the buttons stay, so they can cancel
        return {"answer": short(exc), "reply": None}

    lines = ["Saved:"] + [f"- {s}" for s in result["saved"]]
    if result["skipped"]:
        lines += ["Not saved:"] + [f"- {s}" for s in result["skipped"]]
    return {"answer": "Saved", "reply": reply(f"{text}\n\n" + "\n".join(lines))}


async def order_button(session, deps, household_id, action, proposal_id, now):
    try:
        proposal = confirmations.get_confirmation(session, household_id, proposal_id)
    except NotFoundError as exc:
        return {"answer": str(exc), "reply": None}

    if action == "decline":
        try:
            confirmations.decline(session, household_id, proposal_id, now)
        except ConflictError as exc:
            return {"answer": short(exc), "reply": decided_reply(proposal)}
        text = f"{proposal.summary}\n\nDeclined. Nothing was ordered."
        return {"answer": "Declined", "reply": reply(text)}

    try:
        proposal, outcome = await confirmations.confirm(
            session, deps["gateway"], household_id, proposal_id, now
        )
    except ConflictError as exc:
        # Already decided, maybe by someone else in the family
        session.refresh(proposal)
        return {"answer": short(exc), "reply": decided_reply(proposal)}
    except (ValueError, SwiggyError, OAuthError, httpx2.HTTPError) as exc:
        log.info("Order button refused: %s", type(exc).__name__)
        session.refresh(proposal)
        if proposal.status == ConfirmationStatus.PENDING:
            # Nothing reached Swiggy: the buttons stay so they can try again
            return {"answer": short(exc), "reply": None}
        return {"answer": "Not placed", "reply": decided_reply(proposal)}

    return {"answer": "Sent to Swiggy", "reply": order_reply(proposal, outcome)}


async def payment_button(session, deps, household_id, checkout_id, now):
    try:
        outcome = await checkout_service.check_payment(
            session, deps["gateway"], household_id, checkout_id, now
        )
    except (ValueError, LookupError, SwiggyError, OAuthError, httpx2.HTTPError) as exc:
        return {"answer": short(exc), "reply": None}

    checkout = outcome["checkout"]
    if checkout.status == CheckoutStatus.AWAITING_PAYMENT:
        return {"answer": outcome["message"] or "Still waiting for the payment", "reply": None}
    text = f"Order {checkout.status}. {outcome['message'] or ''}".strip()
    return {"answer": "Updated", "reply": reply(text)}


def order_reply(proposal, outcome):
    # Swiggy's own words are shown as they came
    checkout = outcome["checkout"]
    lines = [proposal.summary, "", f"Order {checkout.status}."]
    if outcome["message"]:
        lines.append(outcome["message"])

    buttons = None
    if checkout.status == CheckoutStatus.AWAITING_PAYMENT:
        if checkout.payment_url:
            lines.append(f"Pay here: {checkout.payment_url}")
        buttons = [(CHECK_PAYMENT, f"pay:check:{checkout.id}")]
    elif checkout.status == CheckoutStatus.PLACED:
        lines.append(f"Total: Rs {to_rupees(checkout.total_paise)}")
    return reply("\n".join(lines), buttons)


def decided_reply(proposal):
    text = f"{proposal.summary}\n\nThis order proposal is {proposal.status}."
    if proposal.outcome:
        text += f"\n{proposal.outcome}"
    return reply(text)


def short(exc):
    return str(exc)[:ANSWER_LENGTH]


def counted(n, one, many):
    return f"{n} {one if n == 1 else many}"


# --------------------------------------------------
# 4. CONNECTING SWIGGY
# --------------------------------------------------
# /swiggy and its buttons. The login itself happens on Swiggy's page; when it finishes,
# the app calls swiggy_connected_replies and sends them to the chat it was started from.


async def swiggy_command(session, deps, member, chat_id, now):
    gateway = deps["gateway"]
    account = accounts.find_account(session, member.household_id)
    if account is None:
        return [await swiggy_login_reply(session, gateway, member, chat_id, now)]
    if not account.address_id:
        return [await address_question(session, gateway, member.household_id, now)]
    text = f"Swiggy is connected. Orders go to {account.address_label or 'your saved address'}."
    buttons = [("Change address", "swiggy:addresses"), ("Log in again", "swiggy:login")]
    return [reply(text, buttons)]


async def swiggy_login_reply(session, gateway, member, chat_id, now):
    try:
        url = await accounts.start_login(
            session, gateway, member.household_id, now=now, telegram_chat_id=chat_id
        )
    except NotReadyError as exc:
        return reply(f"Swiggy is not set up yet: {exc}")
    except (OAuthError, httpx2.HTTPError) as exc:
        log.info("Swiggy login not started: %s", type(exc).__name__)
        return reply("Swiggy could not be reached. Try /swiggy again in a minute.")

    minutes = int(accounts.LOGIN_TIMEOUT.total_seconds() // 60)
    text = (
        "Tap the button and log in with your phone number and the OTP Swiggy sends. "
        f"The button works for {minutes} minutes."
    )
    if connect.works_only_here(gateway):
        text += "\n\nFor now, open it in a browser on the computer that runs Pantrio."
    return reply(text, [("Log in to Swiggy", url)])


async def address_question(session, gateway, household_id, now, changing=False):
    # Saved Swiggy addresses as buttons; with only one, it is chosen by itself.
    # changing: they asked to change it, so every address is shown even when one is chosen.
    try:
        found = await addresses.list_addresses(session, gateway, household_id, now=now)
    except SwiggyAuthError:
        return reply("Swiggy needs you to log in again.", [(CONNECT_SWIGGY, "swiggy:login")])
    except (SwiggyError, OAuthError, httpx2.HTTPError) as exc:
        log.info("Swiggy addresses not read: %s", type(exc).__name__)
        return reply("Swiggy could not be reached. Try /swiggy again in a minute.")
    return address_reply(session, household_id, found["addresses"], changing)


def address_reply(session, household_id, found, changing=False):
    account = accounts.find_account(session, household_id)
    if account is not None and account.address_id and not (changing and len(found) > 1):
        return reply(f"Orders go to {account.address_label or 'your saved address'}.")
    if not found:
        return reply(
            "Your Swiggy account has no saved address. Add one in the Swiggy app, "
            "then send /swiggy again."
        )
    chosen = account.address_id if account else None
    buttons = []
    for address in found:
        label = connect.address_text(address)[:BUTTON_TEXT]
        if address["id"] == chosen:
            label = f"✓ {label}"
        buttons.append((label, f"swaddr:{connect.address_key(address['id'])}"))
    return reply("Where should Swiggy deliver?", buttons, stacked=True)


def swiggy_connected_replies(session, household_id, result):
    # After the login: what came in from Swiggy, then where it delivers
    lines = ["Swiggy is connected."]
    buttons = None
    if result["imported"] is None:
        lines.append("I could not read your recent orders just now. Ask me to import them later.")
    elif result["imported"]:
        orders = counted(result["imported"], "recent order", "recent orders")
        lines.append(f"I added {orders} to your spending.")
    if result["to_link"] == 1:
        lines.append("1 product from your orders is not matched to a pantry item yet.")
        buttons = [("Match it now", "swiggy:link")]
    elif result["to_link"]:
        lines.append(
            f"{result['to_link']} products from your orders are not matched to pantry items yet."
        )
        buttons = [("Match them now", "swiggy:link")]
    replies = [reply("\n".join(lines), buttons)]

    if result["addresses"] is None:
        replies.append(reply("Swiggy's addresses could not be read. Send /swiggy to choose one."))
    else:
        replies.append(address_reply(session, household_id, result["addresses"]))
    return replies


async def swiggy_button(session, deps, member, chat_id, data, now):
    gateway = deps["gateway"]
    if data == "swiggy:login":
        login = await swiggy_login_reply(session, gateway, member, chat_id, now)
        return {"answer": "Log in on Swiggy's page", "reply": login}
    if data == "swiggy:addresses":
        question = await address_question(session, gateway, member.household_id, now, True)
        return {"answer": "Your addresses", "reply": question}
    if data == "swiggy:link":
        # The agent takes over; telegram_app sends its answer after this button's answer
        return {"answer": "Let's match them", "reply": None, "agent_text": LINK_REQUEST}
    if data.startswith("swaddr:"):
        return await address_button(session, gateway, member, data.removeprefix("swaddr:"), now)
    return {"answer": "This button is not used any more", "reply": None}


async def address_button(session, gateway, member, key, now):
    try:
        account = await connect.choose_by_key(session, gateway, member.household_id, key, now)
    except (NotFoundError, NotReadyError) as exc:
        return {"answer": short(exc), "reply": reply(str(exc))}
    except SwiggyAuthError:
        text = "Swiggy needs you to log in again."
        return {"answer": "Log in again", "reply": reply(text, [(CONNECT_SWIGGY, "swiggy:login")])}
    except (SwiggyError, OAuthError, httpx2.HTTPError):
        return {"answer": "Swiggy could not be reached; try again", "reply": None}
    label = account.address_label or "that address"
    return {"answer": "Saved", "reply": reply(f"Done. Swiggy orders go to {label}.")}
