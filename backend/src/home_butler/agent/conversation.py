import json
import logging
import re

import anyio
import httpx2

from home_butler.agent import confirmations
from home_butler.agent.prompt import instructions
from home_butler.agent.tools import TOOLS, TOOLS_BY_NAME, dump
from home_butler.core.clock import local_date
from home_butler.core.errors import ConflictError, NotFoundError, NotReadyError
from home_butler.db.models import AgentConversation, AgentItem, AgentItemKind
from home_butler.households.service import STORES, OtherStoreError, get_household
from home_butler.swiggy.accounts import SwiggyNoAddressError, SwiggyNotConnectedError
from home_butler.swiggy.oauth import OAuthError
from home_butler.swiggy.tools import (
    SwiggyAuthError,
    SwiggyError,
    SwiggyForbiddenError,
    SwiggyRateLimitError,
    SwiggyToolError,
)
from home_butler.zepto.accounts import ZeptoNoAddressError, ZeptoNotConnectedError
from home_butler.zepto.oauth import OAuthError as ZeptoOAuthError
from home_butler.zepto.tools import (
    ZeptoAuthError,
    ZeptoError,
    ZeptoForbiddenError,
    ZeptoRateLimitError,
    ZeptoToolError,
)

# One turn with the agent: the model calls tools until it has an answer for the household.
# Every item (the household's words, the model's output, tool results) is saved as it happens.
# Each tool call is committed on its own, or rolled back and told to the model as an error,
# so a refused call never leaves half a change behind. One turn at a time per conversation.

log = logging.getLogger("home_butler.agent")

MAX_STEPS = 12  # model calls in one turn, so a confused model cannot loop forever
# The household's last messages the model is sent, with everything after them: a long chat
# would otherwise send its whole history every turn (slow and costly). The database keeps all.
HISTORY_TURNS = 10
OUT_OF_STEPS = "I could not finish that in one go. Tell me what to do next."
CUT_SHORT = "My answer was cut short. Please ask again."


# --------------------------------------------------
# 1. FIND A CONVERSATION
# --------------------------------------------------


def get_conversation(session, household_id, conversation_id):
    conversation = session.get(AgentConversation, conversation_id)
    if conversation is None or conversation.household_id != household_id:
        raise NotFoundError(f"Conversation {conversation_id} not found")
    return conversation


# --------------------------------------------------
# 2. ONE TURN
# --------------------------------------------------
# run_turn returns {"conversation", "reply", "cut_short", "proposals", "swiggy_needs",
# "zepto_needs", "picks_shown", "dishes_shown", "follow_ups"}; proposals are the orders
# waiting for the household's Confirm. gateways: {"swiggy", "zepto"}, the ways to each store.


async def run_turn(session, model, gateways, locks, household_id, text, conversation_id, now):
    # `locks` lives as long as the app: one lock per conversation id
    get_household(session, household_id)
    if not text.strip():
        raise ValueError("Write something for the agent")

    if conversation_id is None:
        conversation = AgentConversation(
            household_id=household_id, provider=model.provider, created_at=now
        )
        session.add(conversation)
        session.commit()
    else:
        conversation = get_conversation(session, household_id, conversation_id)
        if conversation.provider != model.provider:
            raise ConflictError(
                "This conversation was with another model provider; start a new one"
            )

    # One turn at a time per conversation
    lock = locks.setdefault(conversation.id, anyio.Lock())
    if lock.locked():
        raise ConflictError("Still answering the last message here; wait for that answer")
    async with lock:
        return await take_turn(session, model, gateways, conversation, text.strip(), now)


async def take_turn(session, model, gateways, conversation, text, now):
    household = get_household(session, conversation.household_id)
    today = local_date(now, household.timezone)

    # What the household decided since last time, then their words
    for note in confirmations.news_for_agent(session, conversation.id):
        keep_item(conversation, model.note_item(note), now)
    note = store_note(conversation, household.store)
    if note is not None:
        keep_item(conversation, model.note_item(note), now)
    keep_item(conversation, model.user_item(text), now)
    session.commit()

    ctx = {
        "session": session,
        "gateway": gateways["swiggy"],
        "zepto": gateways["zepto"],
        "household_id": household.id,
        "conversation_id": conversation.id,
        "now": now,
        "today": today,
        "swiggy_needs": None,  # "login" or "address" when a tool found Swiggy not ready
        "zepto_needs": None,  # the same for Zepto
        "picks_shown": False,  # show_products or show_range put a new board up
        "dishes_shown": False,  # suggest_dishes put new dish ideas up
        "follow_ups": [],  # short things the household might say next, shown as chips
    }
    system = instructions(today, household.timezone, STORES[household.store])

    called = False  # a tool ran in this turn
    asked_to_search = False
    for _ in range(MAX_STEPS):
        step = await model.step(
            instructions=system,
            history=recent_history(conversation.items),
            tools=TOOLS,
        )
        # An answer about products from an earlier search, with nothing checked now: the
        # board would not show them and the stock may have changed. That answer is dropped
        # and the model is asked, once, to search first.
        if not step["calls"] and not called and not asked_to_search:
            if answered_from_memory(conversation, text, step["text"]):
                log.info("Agent answered about an earlier product without searching; asked again")
                asked_to_search = True
                keep_item(conversation, model.note_item(SEARCH_FIRST), now)
                session.commit()
                continue
        called = called or bool(step["calls"])
        for item in step["items"]:
            keep_item(conversation, item, now)
        session.commit()

        if not step["calls"]:
            reply = step["text"] or (CUT_SHORT if step["cut_short"] else "")
            return turn_result(session, ctx, conversation, reply, step["cut_short"])

        # Every call gets an output, or the model refuses the next step
        for call in step["calls"]:
            output = await run_tool(ctx, call)
            keep_item(conversation, model.tool_output_item(call, output), now)
            session.commit()

    return turn_result(session, ctx, conversation, OUT_OF_STEPS, True)


SEARCH_FIRST = (
    "Your answer was about store products from an earlier search, but nothing was checked "
    "in this turn, so the app shows no cards for them. Check with the tools now before "
    "answering: show_range for a brand or kind, show_products for particular products, "
    "or the pantry and list tools when they asked about those."
)
PRODUCT_LISTS = ("picks", "products")  # where tool outputs list store products


def products_in(value, in_list=False):
    # Product names in one tool output: "product" fields, and "name" fields of the entries
    # of a picks or products list
    names = []
    if isinstance(value, dict):
        for key, inner in value.items():
            if isinstance(inner, str) and (key == "product" or (in_list and key == "name")):
                names.append(inner)
            else:
                names.extend(products_in(inner, key in PRODUCT_LISTS))
    elif isinstance(value, list):
        for inner in value:
            names.extend(products_in(inner, in_list))
    return names


def words_text(text):
    # Lower-case words joined by single spaces, so names compare whatever the punctuation
    return " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def recent_history(items):
    # The items from the household's HISTORY_TURNS-th last message on. A cut at one of their
    # messages never splits a tool call from its output.
    users = [i for i, item in enumerate(items) if item.kind == AgentItemKind.USER]
    start = users[-HISTORY_TURNS] if len(users) > HISTORY_TURNS else 0
    return [item.payload for item in items[start:]]


# Words in product names that say nothing about the product
NAME_FILLER = {"with", "from", "pack", "packs", "each", "free", "combo"}


def earlier_products(conversation):
    # The store products earlier tool outputs in this conversation listed
    names = []
    for item in conversation.items:
        if item.kind != AgentItemKind.TOOL_OUTPUT:
            continue
        try:
            output = json.loads(item.payload.get("output") or "")
        except (TypeError, ValueError):
            continue
        names.extend(products_in(output))
    return names


def answered_from_memory(conversation, asked, reply):
    # True when an answer, given with no tool in the turn, is about store products seen
    # earlier: the household's words name one of their words ("magnum"), or the reply names
    # one in full (two words or more, so a plain word like "Milk" does not count)
    asked_words = set(words_text(asked).split())
    said = f" {words_text(reply)} "
    for name in earlier_products(conversation):
        words = words_text(name)
        for word in words.split():
            if len(word) >= 4 and word not in NAME_FILLER and word in asked_words:
                return True
        if len(words.split()) >= 2 and f" {words} " in said:
            return True
    return False


STORE_NOTE = "Store: "


def store_note(conversation, store):
    # A note in the conversation when the store orders go to changed since it was last told
    # (the household can switch between messages), so the model does not go on from what
    # the other store said earlier. None when nothing changed, or nothing came before.
    if not conversation.items:
        return None
    note = (
        f"{STORE_NOTE}the household orders from {STORES[store]} now. Anything earlier in this "
        "conversation about another store (its login, products, carts) does not apply: check "
        "again with the tools."
    )
    for item in reversed(conversation.items):
        if item.kind == AgentItemKind.NOTE and (item.text or "").startswith(STORE_NOTE):
            return None if item.text == note else note
    if store == "swiggy":
        return None  # Swiggy was the only store before notes were kept
    return note


def keep_item(conversation, item, now):
    conversation.items.append(
        AgentItem(kind=item["kind"], text=item["text"], payload=item["payload"], created_at=now)
    )


def turn_result(session, ctx, conversation, reply, cut_short):
    # swiggy_needs, zepto_needs: the apps add a Connect or Choose address button under the
    # reply.
    # picks_shown: the web app turns to the board; the bot lists the picks.
    return {
        "conversation": conversation,
        "reply": reply,
        "cut_short": cut_short,
        "proposals": confirmations.pending(session, conversation.id),
        "swiggy_needs": ctx["swiggy_needs"],
        "zepto_needs": ctx["zepto_needs"],
        "picks_shown": ctx["picks_shown"],
        "dishes_shown": ctx["dishes_shown"],
        "follow_ups": ctx["follow_ups"],
    }


# --------------------------------------------------
# 3. RUN ONE TOOL CALL
# --------------------------------------------------


async def run_tool(ctx, call):
    # Committed on success; rolled back and told to the model as an error otherwise
    session = ctx["session"]
    tool = TOOLS_BY_NAME.get(call["name"])
    if tool is None:
        return dump({"error": f"There is no tool called {call['name']}"})
    if call["arguments"] is None:
        return dump({"error": "The arguments were not a JSON object"})

    try:
        result = await tool["run"](ctx, call["arguments"])
    except (
        NotFoundError,
        ValueError,
        SwiggyError,
        OAuthError,
        ZeptoError,
        ZeptoOAuthError,
        httpx2.HTTPError,
    ) as exc:
        session.rollback()
        log.info("Tool %s refused: %s", call["name"], type(exc).__name__)
        note_needs(ctx, exc)
        return dump(tool_error(exc))
    except (KeyError, TypeError) as exc:
        # Arguments not shaped as the schema says
        session.rollback()
        log.warning("Tool %s got bad arguments: %r", call["name"], exc)
        return dump({"error": f"Bad arguments for {call['name']}", "kind": "bad_arguments"})
    except BaseException:
        session.rollback()
        raise

    session.commit()
    return dump(result)


def note_needs(ctx, exc):
    # A store that needs a login or an address gets its button under the reply
    if isinstance(exc, SwiggyAuthError | SwiggyNotConnectedError):
        ctx["swiggy_needs"] = "login"
    elif isinstance(exc, SwiggyNoAddressError) and ctx["swiggy_needs"] is None:
        ctx["swiggy_needs"] = "address"
    elif isinstance(exc, ZeptoAuthError | ZeptoNotConnectedError):
        ctx["zepto_needs"] = "login"
    elif isinstance(exc, ZeptoNoAddressError) and ctx["zepto_needs"] is None:
        ctx["zepto_needs"] = "address"


def zepto_error(exc):
    # The kind and next step of a refused call to Zepto, or None if exc is not Zepto's
    if isinstance(exc, ZeptoAuthError):
        return "zepto_login_needed", "Ask them to tap Connect Zepto to log in again."
    if isinstance(exc, ZeptoForbiddenError):
        return "zepto_forbidden", (
            "Tell them Zepto is refusing requests for their account right now. Their login "
            "is fine: do not ask them to connect or log in again."
        )
    if isinstance(exc, ZeptoNotConnectedError):
        return "zepto_not_connected", "Ask them to tap Connect Zepto; the app shows the button."
    if isinstance(exc, ZeptoNoAddressError):
        return "zepto_no_address", "Ask them to choose the delivery address; the app shows it."
    if isinstance(exc, ZeptoRateLimitError):
        return "zepto_busy", "Zepto asked us to slow down: try again in a little while."
    if isinstance(exc, ZeptoToolError):
        return "zepto_refused", None
    if isinstance(exc, ZeptoError | ZeptoOAuthError):
        return "zepto_down", None
    return None


def tool_error(exc):
    # A refused tool call, told to the model so it can explain or try another way
    answer = {"error": str(exc)}
    zepto = zepto_error(exc)
    if zepto is not None:
        answer["kind"] = zepto[0]
        if zepto[1] is not None:
            answer["next"] = zepto[1]
        if zepto[0] == "zepto_down":
            answer["error"] = "Zepto could not be reached"
    elif isinstance(exc, SwiggyAuthError):
        answer["kind"] = "swiggy_login_needed"
        answer["next"] = "Ask them to tap Connect Swiggy to log in again; the app shows it."
    elif isinstance(exc, SwiggyForbiddenError):
        answer["kind"] = "swiggy_forbidden"
        answer["next"] = (
            "Tell them Swiggy is refusing requests for their account right now. Their login is "
            "fine: do not ask them to connect or log in again. Swiggy has to restore access."
        )
    elif isinstance(exc, SwiggyNotConnectedError):
        answer["kind"] = "swiggy_not_connected"
        answer["next"] = "Ask them to tap Connect Swiggy; the app shows the button."
    elif isinstance(exc, SwiggyNoAddressError):
        answer["kind"] = "swiggy_no_address"
        answer["next"] = "Ask them to choose the delivery address; the app shows the buttons."
    elif isinstance(exc, SwiggyRateLimitError):
        answer["kind"] = "swiggy_busy"
        answer["next"] = "Swiggy asked us to slow down: try again in a little while."
    elif isinstance(exc, SwiggyToolError):
        answer["kind"] = "swiggy_refused"
        if exc.report_id:
            answer["report_id"] = exc.report_id
    elif isinstance(exc, SwiggyError | OAuthError):
        answer["kind"] = "swiggy_down"
        answer["error"] = "Swiggy could not be reached"
    elif isinstance(exc, httpx2.HTTPError):
        answer["kind"] = "store_down"
        answer["error"] = "The store could not be reached"
    elif isinstance(exc, OtherStoreError):
        answer["kind"] = "other_store"
        answer["next"] = (
            "Tell them plainly what the error says: they can switch stores in the store menu "
            "(/store in Telegram), or use the tools for the store they order from now."
        )
    elif isinstance(exc, NotFoundError):
        answer["kind"] = "not_found"
    elif isinstance(exc, NotReadyError):
        answer["kind"] = "not_ready"
    elif isinstance(exc, ConflictError):
        answer["kind"] = "conflict"
    else:
        answer["kind"] = "invalid"
    return answer
