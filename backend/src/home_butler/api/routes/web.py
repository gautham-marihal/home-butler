import base64
import logging
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from home_butler.agent import confirmations
from home_butler.agent.model import AgentBusyError, AgentNotReadyError, AgentUnavailableError
from home_butler.api.deps import (
    AgentLocksDep,
    AgentModelDep,
    NowDep,
    SessionDep,
    SwiggyDep,
    get_speaker,
    get_transcriber,
)
from home_butler.core.config import get_settings
from home_butler.core.errors import NotReadyError, TooManyRequestsError
from home_butler.db.models import Member, WebLogin
from home_butler.households.service import household_today
from home_butler.inputs.speech import SPEAK_LIMIT
from home_butler.inputs.voice import MAX_BYTES
from home_butler.swiggy import accounts, addresses, connect, picks
from home_butler.swiggy import checkout as checkout_service
from home_butler.web import auth, service

# The web app's own API (voice shopping page and dashboard), open through the tunnel.
# Everything except signing in needs "Authorization: Bearer <session>", and only ever
# shows the signed-in person's own household.

log = logging.getLogger("home_butler.web")

router = APIRouter(prefix="/web", tags=["web app"])

# Recorded audio from the browser: content type -> file name OpenAI understands
AUDIO_NAMES = {
    "audio/webm": "voice.webm",
    "audio/ogg": "voice.ogg",
    "audio/mp4": "voice.mp4",
    "audio/mpeg": "voice.mp3",
    "audio/wav": "voice.wav",
    "audio/x-wav": "voice.wav",
}


# Web logins one caller may start in a while (each one saves a code)
LOGIN_STARTS = 10
LOGIN_WINDOW = timedelta(minutes=5)


# --------------------------------------------------
# 1. WHO IS SIGNED IN
# --------------------------------------------------


def get_bot_token():
    token = get_settings().telegram_bot_token
    if token is None or not token.get_secret_value():
        raise NotReadyError("Set TELEGRAM_BOT_TOKEN in .env to use the web app")
    return token.get_secret_value()


BotTokenDep = Annotated[str, Depends(get_bot_token)]


def get_member(
    session: SessionDep, bot_token: BotTokenDep, authorization: Annotated[str, Header()] = ""
):
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise auth.AuthError("Please sign in")
    return auth.member_for_session(session, bot_token, token)


MemberDep = Annotated[Member, Depends(get_member)]


def optional_speaker():
    # Spoken replies are optional: without ElevenLabs set up the page shows text only
    try:
        return get_speaker()
    except AgentNotReadyError:
        return None


TranscriberDep = Annotated[object, Depends(get_transcriber)]
SpeakerDep = Annotated[object, Depends(optional_speaker)]


class InitDataIn(BaseModel):
    init_data: str = Field(min_length=1, max_length=4096)


class CodeIn(BaseModel):
    code: str = Field(min_length=1, max_length=64)


class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class AddressIn(BaseModel):
    address_id: str = Field(min_length=1, max_length=200)


def signed_in(session, bot_token, user_id):
    member = session.scalar(select(Member).where(Member.telegram_user_id == user_id))
    if member is None:
        raise auth.AuthError("Join a household in the Telegram bot first")
    return {"token": auth.make_session(bot_token, user_id), "name": member.name}


@router.post("/login/telegram")
def login_in_telegram(body: InitDataIn, session: SessionDep, now: NowDep, bot_token: BotTokenDep):
    # Inside Telegram: the Mini App's signed initData
    user_id = auth.check_init_data(body.init_data, bot_token, now)
    return signed_in(session, bot_token, user_id)


def caller(request):
    # Through the tunnel Cloudflare says who is calling; on this PC it is the address itself
    given = request.headers.get("cf-connecting-ip")
    if given:
        return given[:64]
    return request.client.host if request.client else ""


def count_login_start(starts, who, now):
    # At most LOGIN_STARTS per caller in LOGIN_WINDOW; callers with none left are dropped
    since = now - LOGIN_WINDOW
    for key in list(starts):
        starts[key] = [t for t in starts[key] if t > since]
        if not starts[key]:
            del starts[key]
    if len(starts.get(who, [])) >= LOGIN_STARTS:
        raise TooManyRequestsError("Too many logins started; try again in a few minutes")
    starts.setdefault(who, []).append(now)


@router.post("/login/start")
def login_start(request: Request, session: SessionDep, now: NowDep, bot_token: BotTokenDep):
    # In a browser: a one-time code to open in the bot
    username = getattr(request.app.state, "bot_username", None)
    if not username:
        raise NotReadyError("The Telegram bot is not running; start the backend with it")
    count_login_start(request.app.state.login_starts, caller(request), now)
    code, expires_at = auth.start_login(session, now)
    return {
        "code": code,
        "link": f"https://t.me/{username}?start=login_{code}",
        "expires_at": expires_at,
    }


@router.post("/login/check")
def login_check(body: CodeIn, session: SessionDep, now: NowDep, bot_token: BotTokenDep):
    user_id = auth.finish_login(session, body.code, now)
    if user_id is not None:
        return {"status": "done", **signed_in(session, bot_token, user_id)}

    row = session.scalar(select(WebLogin).where(WebLogin.code_hash == auth.code_hash(body.code)))
    if row is None or row.used_at is not None or row.expires_at <= now:
        return {"status": "expired"}
    return {"status": "waiting"}


@router.get("/me")
def me(member: MemberDep, request: Request):
    return {
        "name": member.name,
        "household": member.household.name,
        "bot_username": getattr(request.app.state, "bot_username", None),
    }


# --------------------------------------------------
# 2. SHOPPING: LIST, TALK, CONFIRM
# --------------------------------------------------


def today_for(session, member, now):
    return household_today(session, member.household_id, now)


@router.get("/list")
def get_list(member: MemberDep, session: SessionDep, now: NowDep):
    return service.shopping_list(session, member.household_id, today_for(session, member, now))


def turn_out(session, member, turn, now):
    # Proposals are the household's (from any chat), the same ones the list knows about
    shown = service.shopping_list(session, member.household_id, today_for(session, member, now))
    return {
        "reply": turn["reply"],
        "cut_short": turn["cut_short"],
        "proposals": shown["proposals"],
        "list": shown,
        "swiggy_setup_needed": turn["swiggy_needs"] is not None,  # opens the Swiggy panel
        "picks_shown": turn["picks_shown"],  # a new board of Swiggy picks: show it
        "follow_ups": turn["follow_ups"],  # the agent's suggestions, shown as buttons
    }


@router.post("/messages")
async def send_text(
    body: TextIn,
    member: MemberDep,
    session: SessionDep,
    now: NowDep,
    swiggy: SwiggyDep,
    model: AgentModelDep,
    locks: AgentLocksDep,
):
    turn = await service.web_turn(session, model, swiggy, locks, member, body.text, now)
    return turn_out(session, member, turn, now)


@router.post("/voice")
async def send_voice(
    request: Request,
    member: MemberDep,
    session: SessionDep,
    now: NowDep,
    swiggy: SwiggyDep,
    model: AgentModelDep,
    locks: AgentLocksDep,
    transcribe: TranscriberDep,
    speak: SpeakerDep,
):
    # The body is the recorded audio itself; its Content-Type says the format
    audio = await request.body()
    if not audio:
        raise ValueError("No audio was sent")
    if len(audio) > MAX_BYTES:
        raise ValueError("That recording is too long")
    kind = request.headers.get("content-type", "").split(";")[0].strip().lower()
    filename = AUDIO_NAMES.get(kind, "voice.webm")

    heard = await transcribe(audio, filename)
    if not heard:
        raise ValueError("I could not hear any words; try again a little closer")

    turn = await service.web_turn(session, model, swiggy, locks, member, heard, now)
    result = turn_out(session, member, turn, now)
    result["heard"] = heard
    result["audio"] = await spoken(speak, turn["reply"])
    return result


async def spoken(speak, text):
    # The reply as base64 MP3, or None (not set up, too long, or ElevenLabs failed)
    if speak is None or not text or len(text) > SPEAK_LIMIT:
        return None
    try:
        audio = await speak(text)
    except (AgentNotReadyError, AgentBusyError, AgentUnavailableError, ValueError) as exc:
        log.info("No spoken reply: %s", type(exc).__name__)
        return None
    return base64.b64encode(audio).decode()


def order_out(proposal, outcome):
    checkout = outcome["checkout"]
    return {
        "proposal_status": proposal.status,
        "checkout_id": checkout.id,
        "status": checkout.status,
        "message": outcome["message"] or checkout.message,
        "payment_url": checkout.payment_url,
    }


@router.post("/proposals/{proposal_id}/confirm")
async def confirm(
    proposal_id: int, member: MemberDep, session: SessionDep, now: NowDep, swiggy: SwiggyDep
):
    proposal, outcome = await confirmations.confirm(
        session, swiggy, member.household_id, proposal_id, now
    )
    return order_out(proposal, outcome)


@router.post("/proposals/{proposal_id}/decline")
def decline(proposal_id: int, member: MemberDep, session: SessionDep, now: NowDep):
    proposal = confirmations.decline(session, member.household_id, proposal_id, now)
    return {"proposal_status": proposal.status}


@router.post("/checkouts/{checkout_id}/payment")
async def check_payment(
    checkout_id: int, member: MemberDep, session: SessionDep, now: NowDep, swiggy: SwiggyDep
):
    outcome = await checkout_service.check_payment(
        session, swiggy, member.household_id, checkout_id, now
    )
    checkout = outcome["checkout"]
    return {"status": checkout.status, "message": outcome["message"]}


# --------------------------------------------------
# 3. CONNECTING SWIGGY
# --------------------------------------------------
# The login runs on Swiggy's page; the page polls /web/swiggy until it says connected.
# The callback brings in recent orders and chooses a single address by itself.


@router.get("/swiggy")
def swiggy_status(member: MemberDep, session: SessionDep, swiggy: SwiggyDep):
    return connect.status(session, swiggy, member.household_id)


@router.post("/swiggy/login")
async def swiggy_login(member: MemberDep, session: SessionDep, now: NowDep, swiggy: SwiggyDep):
    url = await accounts.start_login(session, swiggy, member.household_id, now=now)
    return {"login_url": url}


@router.get("/swiggy/addresses")
async def swiggy_addresses(member: MemberDep, session: SessionDep, now: NowDep, swiggy: SwiggyDep):
    # "line" is shown so they can choose; only the id and label are kept
    return await addresses.list_addresses(session, swiggy, member.household_id, now=now)


@router.put("/swiggy/address")
async def swiggy_address(
    body: AddressIn, member: MemberDep, session: SessionDep, now: NowDep, swiggy: SwiggyDep
):
    await addresses.choose_address(session, swiggy, member.household_id, body.address_id, now=now)
    return connect.status(session, swiggy, member.household_id)


# --------------------------------------------------
# 4. SWIGGY PICKS ON THE BOARD
# --------------------------------------------------
# Each answers with the whole list again (the board is in it), as /web/list does.


def list_now(session, member, now):
    return service.shopping_list(session, member.household_id, today_for(session, member, now))


@router.post("/picks/add-all")
def add_all_picks(member: MemberDep, session: SessionDep, now: NowDep):
    picks.add_all(session, member.household_id, now)
    return list_now(session, member, now)


@router.post("/picks/{pick_id}/add")
def add_pick(pick_id: int, member: MemberDep, session: SessionDep, now: NowDep):
    picks.add_pick(session, member.household_id, pick_id, now)
    return list_now(session, member, now)


@router.delete("/picks/{pick_id}")
def remove_pick(pick_id: int, member: MemberDep, session: SessionDep, now: NowDep):
    picks.remove_pick(session, member.household_id, pick_id)
    return list_now(session, member, now)


@router.post("/board/close")
def close_board(member: MemberDep, session: SessionDep, now: NowDep):
    picks.close_board(session, member.household_id)
    return list_now(session, member, now)


# --------------------------------------------------
# 5. DASHBOARD
# --------------------------------------------------


@router.get("/dashboard")
def get_dashboard(member: MemberDep, session: SessionDep, now: NowDep):
    return service.dashboard(session, member.household_id, today_for(session, member, now))
