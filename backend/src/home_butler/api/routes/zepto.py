from html import escape

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import HTMLResponse

from home_butler.api.deps import NowDep, SessionDep, ZeptoDep
from home_butler.api.schemas import (
    ZeptoAddressesOut,
    ZeptoAddressIn,
    ZeptoAddressOut,
    ZeptoLoginOut,
    ZeptoStatusOut,
)
from home_butler.bot import chat
from home_butler.bot.telegram_app import tell_chat
from home_butler.core.errors import NotFoundError, NotReadyError
from home_butler.households.service import get_household
from home_butler.zepto import accounts, addresses, connect, history
from home_butler.zepto.oauth import OAuthError

# Zepto: login, delivery address and past orders into spending (products, cart and orders
# are reached through the assistant and the web app).
# Every route that reaches Zepto is async; database work in them is short and local.

router = APIRouter(tags=["zepto"])


def status_out(session, account):
    return ZeptoStatusOut(
        connected=True,
        address_id=account.address_id,
        address_label=account.address_label,
        login_expires_at=account.expires_at,
        orders_imported=history.imported_count(session, account.household_id),
    )


def html_page(text, code):
    body = (
        "<!doctype html><meta charset='utf-8'><title>Pantrio</title>"
        f"<p style='font:16px system-ui;margin:3rem'>{escape(text)}</p>"
    )
    return HTMLResponse(body, status_code=code)


# --------------------------------------------------
# 1. LOGIN
# --------------------------------------------------


@router.get("/households/{household_id}/zepto")
def zepto_status(household_id: int, session: SessionDep) -> ZeptoStatusOut:
    get_household(session, household_id)
    account = accounts.find_account(session, household_id)
    if account is None:
        return ZeptoStatusOut(connected=False)
    return status_out(session, account)


@router.post("/households/{household_id}/zepto/login")
async def start_login(
    household_id: int, session: SessionDep, now: NowDep, zepto: ZeptoDep
) -> ZeptoLoginOut:
    url = await accounts.start_login(session, zepto, household_id, now=now)
    return ZeptoLoginOut(login_url=url)


async def login_callback(
    request: Request,
    session: SessionDep,
    now: NowDep,
    zepto: ZeptoDep,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> HTMLResponse:
    # Where Zepto sends the browser after phone + OTP. Mounted at the redirect URI's path.
    if error or not code or not state:
        reason = error or "the answer from Zepto was incomplete"
        return html_page(f"Zepto login did not finish: {reason}", status.HTTP_400_BAD_REQUEST)
    chat_id = accounts.login_chat_id(session, state)
    try:
        account = await accounts.finish_login(session, zepto, state=state, code=code, now=now)
    except (NotFoundError, NotReadyError, OAuthError) as exc:
        return html_page(f"Zepto login did not finish: {exc}", status.HTTP_400_BAD_REQUEST)
    session.commit()

    # The delivery address, so nobody has to ask for it when there is only one
    household_id = account.household_id
    result = await connect.after_login(session, zepto, household_id, now)

    bot = getattr(request.app.state, "bot", None)
    if chat_id is not None and bot is not None:
        replies = chat.zepto_connected_replies(result)
        await tell_chat(bot, chat_id, replies)
        return html_page("Zepto is connected. Go back to Telegram to finish.", status.HTTP_200_OK)
    return html_page(
        "Zepto is connected. You can close this tab and go back to Pantrio.", status.HTTP_200_OK
    )


@router.delete("/households/{household_id}/zepto", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect(
    household_id: int, session: SessionDep, now: NowDep, zepto: ZeptoDep
) -> Response:
    await accounts.disconnect(session, zepto, household_id, now=now)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------
# 2. DELIVERY ADDRESS
# --------------------------------------------------


@router.get("/households/{household_id}/zepto/addresses")
async def list_addresses(
    household_id: int, session: SessionDep, now: NowDep, zepto: ZeptoDep
) -> ZeptoAddressesOut:
    found = await addresses.list_addresses(session, zepto, household_id, now=now)
    return ZeptoAddressesOut(
        addresses=[ZeptoAddressOut(**a) for a in found["addresses"]],
        chosen_id=found["chosen_id"],
    )


@router.put("/households/{household_id}/zepto/address")
async def choose_address(
    household_id: int, body: ZeptoAddressIn, session: SessionDep, now: NowDep, zepto: ZeptoDep
) -> ZeptoStatusOut:
    account = await addresses.choose_address(session, zepto, household_id, body.address_id, now)
    return status_out(session, account)


# --------------------------------------------------
# ORDER HISTORY INTO SPENDING (read-only calls to Zepto)
# --------------------------------------------------


@router.post("/households/{household_id}/zepto/import-orders")
async def import_orders(household_id: int, session: SessionDep, now: NowDep, zepto: ZeptoDep):
    summary = await history.import_orders(session, zepto, household_id, now=now)
    session.commit()
    return history.summary_out(summary)
