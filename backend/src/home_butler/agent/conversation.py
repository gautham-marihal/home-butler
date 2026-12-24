import logging

import anyio
import httpx2

from home_butler.agent import confirmations
from home_butler.agent.prompt import instructions
from home_butler.agent.tools import TOOLS, TOOLS_BY_NAME, dump
from home_butler.core.clock import local_date
from home_butler.core.errors import ConflictError, NotFoundError, NotReadyError
from home_butler.db.models import AgentConversation, AgentItem
from home_butler.households.service import get_household
from home_butler.swiggy.accounts import SwiggyNoAddressError, SwiggyNotConnectedError
from home_butler.swiggy.oauth import OAuthError
from home_butler.swiggy.tools import (
    SwiggyAuthError,
    SwiggyError,
    SwiggyRateLimitError,
    SwiggyToolError,
)

# One turn with the agent: the model calls tools until it has an answer for the household.
# Every item (the household's words, the model's output, tool results) is saved as it happens.
# Each tool call is committed on its own, or rolled back and told to the model as an error,
# so a refused call never leaves half a change behind. One turn at a time per conversation.

log = logging.getLogger("home_butler.agent")

MAX_STEPS = 12  # model calls in one turn, so a confused model cannot loop forever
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
# "picks_shown", "follow_ups"}; proposals are the orders waiting for the household's Confirm.


async def run_turn(session, model, gateway, locks, household_id, text, conversation_id, now):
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
        return await take_turn(session, model, gateway, conversation, text.strip(), now)


async def take_turn(session, model, gateway, conversation, text, now):
    household = get_household(session, conversation.household_id)
    today = local_date(now, household.timezone)

    # What the household decided since last time, then their words
    for note in confirmations.news_for_agent(session, conversation.id):
        keep_item(conversation, model.note_item(note), now)
    keep_item(conversation, model.user_item(text), now)
    session.commit()

    ctx = {
        "session": session,
        "gateway": gateway,
        "household_id": household.id,
        "conversation_id": conversation.id,
        "now": now,
        "today": today,
        "swiggy_needs": None,  # "login" or "address" when a tool found Swiggy not ready
        "picks_shown": False,  # show_products put a new board of Swiggy picks up
        "follow_ups": [],  # short things the household might say next, shown as chips
    }
    system = instructions(today, household.timezone)

    for _ in range(MAX_STEPS):
        step = await model.step(
            instructions=system,
            history=[item.payload for item in conversation.items],
            tools=TOOLS,
        )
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


def keep_item(conversation, item, now):
    conversation.items.append(
        AgentItem(kind=item["kind"], text=item["text"], payload=item["payload"], created_at=now)
    )


def turn_result(session, ctx, conversation, reply, cut_short):
    # swiggy_needs: the apps add a Connect Swiggy or Choose address button under the reply.
    # picks_shown: the web app turns to the board; the bot lists the picks.
    return {
        "conversation": conversation,
        "reply": reply,
        "cut_short": cut_short,
        "proposals": confirmations.pending(session, conversation.id),
        "swiggy_needs": ctx["swiggy_needs"],
        "picks_shown": ctx["picks_shown"],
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
    except (NotFoundError, ValueError, SwiggyError, OAuthError, httpx2.HTTPError) as exc:
        session.rollback()
        log.info("Tool %s refused: %s", call["name"], type(exc).__name__)
        if isinstance(exc, SwiggyAuthError | SwiggyNotConnectedError):
            ctx["swiggy_needs"] = "login"
        elif isinstance(exc, SwiggyNoAddressError) and ctx["swiggy_needs"] is None:
            ctx["swiggy_needs"] = "address"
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


def tool_error(exc):
    # A refused tool call, told to the model so it can explain or try another way
    answer = {"error": str(exc)}
    if isinstance(exc, SwiggyAuthError):
        answer["kind"] = "swiggy_login_needed"
        answer["next"] = "Ask them to tap Connect Swiggy to log in again; the app shows it."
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
    elif isinstance(exc, SwiggyError | OAuthError | httpx2.HTTPError):
        answer["kind"] = "swiggy_down"
        answer["error"] = "Swiggy could not be reached"
    elif isinstance(exc, NotFoundError):
        answer["kind"] = "not_found"
    elif isinstance(exc, NotReadyError):
        answer["kind"] = "not_ready"
    elif isinstance(exc, ConflictError):
        answer["kind"] = "conflict"
    else:
        answer["kind"] = "invalid"
    return answer
