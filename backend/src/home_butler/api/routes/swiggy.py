from html import escape
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status
from fastapi.responses import HTMLResponse

from home_butler.api.deps import NowDep, SessionDep, SwiggyDep
from home_butler.api.schemas import (
    SwiggyAddressesOut,
    SwiggyAddressIn,
    SwiggyAddressOut,
    SwiggyBillRowOut,
    SwiggyCartIn,
    SwiggyCartLineOut,
    SwiggyCartReviewOut,
    SwiggyCheckoutOut,
    SwiggyDeliveryOut,
    SwiggyImportOut,
    SwiggyLinkOut,
    SwiggyLoginOut,
    SwiggyOrderLineOut,
    SwiggyPaymentChoiceOut,
    SwiggyPlaceIn,
    SwiggyPossibleOrderOut,
    SwiggyProductChoiceOut,
    SwiggyProductLinkIn,
    SwiggyProductOut,
    SwiggySettleIn,
    SwiggyStatusOut,
    SwiggyUnlinkedOut,
)
from home_butler.bot import chat
from home_butler.bot.telegram_app import tell_chat
from home_butler.core.errors import NotFoundError, NotReadyError
from home_butler.core.money import to_rupees
from home_butler.households.service import get_household, household_today
from home_butler.swiggy import accounts, addresses, catalog, connect, history, recovery
from home_butler.swiggy import cart as cart_service
from home_butler.swiggy import checkout as checkout_service
from home_butler.swiggy.oauth import OAuthError

# Swiggy Instamart: login, address, products, cart review, guarded ordering, tracking.
# Every route that reaches Swiggy is async; database work in them is short and local.

router = APIRouter(tags=["swiggy"])


def rupees(paise):
    if paise is None:
        return None
    return to_rupees(paise)


def choice_out(choice):
    return SwiggyProductChoiceOut(
        spin_id=choice["spin_id"],
        sku_id=choice["sku_id"],
        name=choice["name"],
        brand=choice["brand"],
        size=choice["size"],
        pack_amount=choice["pack_amount"],
        pack_unit=choice["pack_unit"],
        price=rupees(choice["price_paise"]),
        mrp=rupees(choice["mrp_paise"]),
        in_stock=choice["in_stock"],
        max_quantity=choice["max_quantity"],
    )


def checkout_out(checkout, message=None):
    return SwiggyCheckoutOut(
        id=checkout.id,
        status=checkout.status,
        total=to_rupees(checkout.total_paise),
        payment_method=checkout.payment_method,
        order_ids=checkout.order_ids or [],
        payment_url=checkout.payment_url,
        poll_interval_ms=checkout.poll_interval_ms,
        message=message or checkout.message,
        purchase_id=checkout.purchase_id,
    )


def status_out(account):
    return SwiggyStatusOut(
        connected=True,
        address_id=account.address_id,
        address_label=account.address_label,
        login_expires_at=account.expires_at,
    )


def html_page(text, code):
    body = (
        "<!doctype html><meta charset='utf-8'><title>Home Butler</title>"
        f"<p style='font:16px system-ui;margin:3rem'>{escape(text)}</p>"
    )
    return HTMLResponse(body, status_code=code)


# --------------------------------------------------
# 1. LOGIN
# --------------------------------------------------


@router.get("/households/{household_id}/swiggy")
def swiggy_status(household_id: int, session: SessionDep) -> SwiggyStatusOut:
    get_household(session, household_id)
    account = accounts.find_account(session, household_id)
    if account is None:
        return SwiggyStatusOut(connected=False)
    return status_out(account)


@router.post("/households/{household_id}/swiggy/login")
async def start_login(
    household_id: int, session: SessionDep, now: NowDep, swiggy: SwiggyDep
) -> SwiggyLoginOut:
    url = await accounts.start_login(session, swiggy, household_id, now=now)
    return SwiggyLoginOut(login_url=url)


async def login_callback(
    request: Request,
    session: SessionDep,
    now: NowDep,
    swiggy: SwiggyDep,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> HTMLResponse:
    # Where Swiggy sends the browser after phone + OTP. Mounted at the redirect URI's path.
    if error or not code or not state:
        reason = error or "the answer from Swiggy was incomplete"
        return html_page(f"Swiggy login did not finish: {reason}", status.HTTP_400_BAD_REQUEST)
    chat_id = accounts.login_chat_id(session, state)
    try:
        account = await accounts.finish_login(session, swiggy, state=state, code=code, now=now)
    except (NotFoundError, NotReadyError, OAuthError) as exc:
        return html_page(f"Swiggy login did not finish: {exc}", status.HTTP_400_BAD_REQUEST)
    session.commit()

    # Recent orders and the delivery address, so nobody has to ask for them
    household_id = account.household_id
    result = await connect.after_login(session, swiggy, household_id, now)

    bot = getattr(request.app.state, "bot", None)
    if chat_id is not None and bot is not None:
        replies = chat.swiggy_connected_replies(session, household_id, result)
        await tell_chat(bot, chat_id, replies)
        return html_page("Swiggy is connected. Go back to Telegram to finish.", status.HTTP_200_OK)
    return html_page(
        "Swiggy is connected. You can close this tab and go back to Pantrio.", status.HTTP_200_OK
    )


@router.delete("/households/{household_id}/swiggy", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect(
    household_id: int, session: SessionDep, now: NowDep, swiggy: SwiggyDep
) -> Response:
    await accounts.disconnect(session, swiggy, household_id, now=now)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------
# 2. DELIVERY ADDRESS
# --------------------------------------------------


@router.get("/households/{household_id}/swiggy/addresses")
async def list_addresses(
    household_id: int, session: SessionDep, now: NowDep, swiggy: SwiggyDep
) -> SwiggyAddressesOut:
    found = await addresses.list_addresses(session, swiggy, household_id, now=now)
    return SwiggyAddressesOut(
        addresses=[SwiggyAddressOut(**a) for a in found["addresses"]],
        suggested_id=found["suggested_id"],
        chosen_id=found["chosen_id"],
    )


@router.put("/households/{household_id}/swiggy/address")
async def choose_address(
    household_id: int, body: SwiggyAddressIn, session: SessionDep, now: NowDep, swiggy: SwiggyDep
) -> SwiggyStatusOut:
    account = await addresses.choose_address(
        session, swiggy, household_id, body.address_id, now=now
    )
    return status_out(account)


# --------------------------------------------------
# 3. PRODUCTS
# --------------------------------------------------


@router.get("/items/{item_id}/swiggy/search")
async def search_products(
    item_id: int,
    session: SessionDep,
    now: NowDep,
    swiggy: SwiggyDep,
    query: Annotated[str | None, Query(max_length=100, description="Default: item name")] = None,
) -> list[SwiggyProductChoiceOut]:
    found = await catalog.search(session, swiggy, item_id, query=query, now=now)
    return [choice_out(choice) for choice in found]


@router.get("/households/{household_id}/swiggy/go-to-items")
async def go_to_items(
    household_id: int, session: SessionDep, now: NowDep, swiggy: SwiggyDep
) -> list[SwiggyProductChoiceOut]:
    found = await catalog.go_to_items(session, swiggy, household_id, now=now)
    return [choice_out(choice) for choice in found]


@router.get("/items/{item_id}/swiggy-products")
def list_products(item_id: int, session: SessionDep) -> list[SwiggyProductOut]:
    return [SwiggyProductOut.model_validate(p) for p in catalog.list_products(session, item_id)]


@router.put("/items/{item_id}/swiggy-products")
def link_product(item_id: int, body: SwiggyProductLinkIn, session: SessionDep) -> SwiggyLinkOut:
    product, restocked = catalog.link_product(
        session,
        item_id,
        name=body.name,
        pack_amount=body.pack_amount,
        pack_unit=body.pack_unit,
        spin_id=body.spin_id,
        sku_id=body.sku_id,
    )
    return SwiggyLinkOut(
        product=SwiggyProductOut.model_validate(product), restocked_lines=restocked
    )


@router.delete("/swiggy-products/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
def unlink_product(product_id: int, session: SessionDep) -> Response:
    catalog.unlink_product(session, product_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/households/{household_id}/swiggy/unlinked")
def unlinked(household_id: int, session: SessionDep) -> list[SwiggyUnlinkedOut]:
    get_household(session, household_id)
    return [SwiggyUnlinkedOut(**u) for u in catalog.unlinked_names(session, household_id)]


# --------------------------------------------------
# 4. CART AND ORDERING
# --------------------------------------------------


@router.post("/households/{household_id}/swiggy/cart")
async def build_cart(
    household_id: int, body: SwiggyCartIn, session: SessionDep, now: NowDep, swiggy: SwiggyDep
) -> SwiggyCartReviewOut:
    lines = None
    if body.lines is not None:
        lines = [line.model_dump() for line in body.lines]

    review = await cart_service.build_cart(
        session,
        swiggy,
        household_id,
        now=now,
        today=household_today(session, household_id, now),
        lines=lines,
        cover_days=body.cover_days,
    )

    lines_out = []
    for line in review["lines"]:
        lines_out.append(
            SwiggyCartLineOut(
                spin_id=line["spin_id"],
                sku_id=line["sku_id"],
                name=line["name"],
                variant=line["variant"],
                quantity=line["quantity"],
                in_stock=line["in_stock"],
                mrp=rupees(line["mrp_paise"]),
                price=rupees(line["price_paise"]),
                item_id=line["item_id"],
            )
        )

    return SwiggyCartReviewOut(
        checkout_id=review["checkout_id"],
        address_label=review["address_label"],
        lines=lines_out,
        bill=[SwiggyBillRowOut(**row) for row in review["bill"]],
        to_pay=review["to_pay"],
        total=rupees(review["total_paise"]),
        warnings=review["warnings"],
        not_linked=review["not_linked"],
    )


@router.get("/households/{household_id}/swiggy/payment-options")
async def payment_options(
    household_id: int, session: SessionDep, now: NowDep, swiggy: SwiggyDep
) -> list[SwiggyPaymentChoiceOut]:
    choices = await checkout_service.list_payment_choices(session, swiggy, household_id, now=now)
    return [SwiggyPaymentChoiceOut(id=c["id"], label=c["label"], kind=c["kind"]) for c in choices]


@router.get("/households/{household_id}/swiggy/checkouts/{checkout_id}")
def get_checkout(household_id: int, checkout_id: int, session: SessionDep) -> SwiggyCheckoutOut:
    checkout = cart_service.get_checkout(session, checkout_id)
    if checkout.household_id != household_id:
        raise NotFoundError(f"Swiggy checkout {checkout_id} not found")
    return checkout_out(checkout)


@router.post("/households/{household_id}/swiggy/checkouts/{checkout_id}/place")
async def place_order(
    household_id: int,
    checkout_id: int,
    body: SwiggyPlaceIn,
    session: SessionDep,
    now: NowDep,
    swiggy: SwiggyDep,
) -> SwiggyCheckoutOut:
    outcome = await checkout_service.place_order(
        session,
        swiggy,
        household_id,
        checkout_id,
        payment_choice=body.payment_choice,
        confirmed=body.confirmed,
        now=now,
    )
    return checkout_out(outcome["checkout"], outcome["message"])


@router.post("/households/{household_id}/swiggy/checkouts/{checkout_id}/payment")
async def check_payment(
    household_id: int, checkout_id: int, session: SessionDep, now: NowDep, swiggy: SwiggyDep
) -> SwiggyCheckoutOut:
    outcome = await checkout_service.check_payment(
        session, swiggy, household_id, checkout_id, now=now
    )
    return checkout_out(outcome["checkout"], outcome["message"])


@router.get("/households/{household_id}/swiggy/checkouts/{checkout_id}/possible-orders")
async def possible_orders(
    household_id: int, checkout_id: int, session: SessionDep, now: NowDep, swiggy: SwiggyDep
) -> list[SwiggyPossibleOrderOut]:
    # After an unclear answer: recent Swiggy orders that could be this attempt (read-only)
    found = await recovery.possible_orders(session, swiggy, household_id, checkout_id, now=now)
    result = []
    for match in found:
        result.append(
            SwiggyPossibleOrderOut(
                order_id=match["order_id"],
                created_at=match["created_at"],
                minutes_apart=match["minutes_apart"],
                status_text=match["status_text"],
                cancelled=match["cancelled"],
                total=rupees(match["total_paise"]),
                lines=[SwiggyOrderLineOut(**line) for line in match["lines"]],
                same_order_id=match["same_order_id"],
                same_total=match["same_total"],
                same_items=match["same_items"],
                likely=match["likely"],
            )
        )
    return result


@router.post("/households/{household_id}/swiggy/checkouts/{checkout_id}/settle")
def settle(
    household_id: int, checkout_id: int, body: SwiggySettleIn, session: SessionDep, now: NowDep
) -> SwiggyCheckoutOut:
    checkout = checkout_service.settle(
        session, household_id, checkout_id, placed=body.placed, order_id=body.order_id, now=now
    )
    return checkout_out(checkout)


@router.get("/households/{household_id}/swiggy/checkouts/{checkout_id}/delivery")
async def delivery(
    household_id: int, checkout_id: int, session: SessionDep, now: NowDep, swiggy: SwiggyDep
) -> list[SwiggyDeliveryOut]:
    found = await checkout_service.delivery_status(
        session, swiggy, household_id, checkout_id, now=now
    )
    return [SwiggyDeliveryOut(**d) for d in found]


# --------------------------------------------------
# 5. ORDER HISTORY
# --------------------------------------------------


@router.post("/households/{household_id}/swiggy/import-orders")
async def import_orders(
    household_id: int, session: SessionDep, now: NowDep, swiggy: SwiggyDep
) -> SwiggyImportOut:
    summary = await history.import_orders(session, swiggy, household_id, now=now)
    return SwiggyImportOut(
        imported=summary["imported"],
        already_recorded=summary["already_recorded"],
        still_active=summary["still_active"],
        cancelled=summary["cancelled"],
        unreadable=summary["unreadable"],
        unlinked_names=sorted(summary["unlinked_names"]),
    )
