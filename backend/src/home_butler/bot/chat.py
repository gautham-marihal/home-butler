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
from home_butler.swiggy import checkout as checkout_service
from home_butler.swiggy.oauth import OAuthError
from home_butler.swiggy.tools import SwiggyError
from home_butler.web import auth

# What the bot says and does, without Telegram itself (telegram_app.py does the sending).
#
# A message in is a dict: {"chat_id", "is_group", "user_id", "user_name", "text"}.
# A reply out is a dict: {"text", "buttons"}; buttons is a list of (label, data) pairs.
# deps is a dict: {"get_model", "get_transcriber", "get_speaker", "get_photo_reader",
# "get_frames", "gateway", "locks", "admins", "bot_username"}.
# A reply may also have "voice": MP3 bytes sent as a voice note with it.

log = logging.getLogger("home_butler.bot")

MAX_LENGTH = 4000  # Telegram allows 4096 characters in one message
ANSWER_LENGTH = 190  # and 200 in a button's pop-up answer

HELP = (
    "Talk to me like a person: tell me what you have, what ran out, or ask for this "
    "week's list. I place an order only after you tap Confirm.\n\n"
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


def reply(text, buttons=None):
    return {"text": text, "buttons": buttons}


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
    for proposal in turn["proposals"]:
        if proposal.id not in shown:
            replies.append(proposal_reply(proposal))
    return replies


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
    return {"answer": "This button is not used any more", "reply": None}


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
