"""Placing the order, guarded the way Swiggy's docs require.

- Only a reviewed cart is ordered, only with the household's explicit confirmation, only with
  a payment method Swiggy offers for that cart right now, and only while the live cart still
  matches what was shown.
- `checkout` is sent once. The attempt is saved as PLACING before it goes out, so a crash or a
  lost answer can never lead to a second order. A lost answer becomes UNKNOWN: the household
  checks its recent Swiggy orders (`recovery` lists the likely ones) and tells us, and nothing
  new is ordered until then.
- UPI: the household pays through Swiggy's payment link; we check the payment and confirm the
  order only when Swiggy has not already done so.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session, aliased

from home_butler.core.errors import ConflictError
from home_butler.db.models import (
    CheckoutStatus,
    Item,
    Purchase,
    PurchaseSource,
    SwiggyCheckout,
)
from home_butler.households.service import household_today
from home_butler.spending.service import LineInput, record_purchase
from home_butler.swiggy.accounts import instamart
from home_butler.swiggy.cart import UNSETTLED, fingerprint, get_checkout, refuse_if_unsettled
from home_butler.swiggy.gateway import SwiggyGateway
from home_butler.swiggy.tools import Instamart, SwiggyAuthError, SwiggyToolError, ToolResult

log = logging.getLogger("home_butler.swiggy")

QR_METHOD_IDS = {"paywithqr", "pay_with_qr", "qr"}  # Swiggy's names for scan-to-pay
UNCLEAR_MESSAGE = (
    "Swiggy did not confirm whether the order went through. Look at your recent Swiggy orders "
    "(the butler can list the likely ones), then tell it whether this order was placed. "
    "Nothing will be re-sent."
)


@dataclass(frozen=True)
class PaymentChoice:
    id: str  # what the household picks; stable for this cart
    label: str
    kind: str  # upi_app, upi_qr, cash, swiggy_money
    checkout_args: dict[str, Any]


def payment_choices(options: dict[str, Any]) -> list[PaymentChoice]:
    """The methods Swiggy offers for this cart, as `checkout` needs them (never invented)."""
    choices: list[PaymentChoice] = []
    platforms = options.get("platforms") or {}
    for method in (platforms.get("mobile") or {}).get("methods") or []:
        if method.get("enabled") is False or not method.get("id"):
            continue
        choices.append(
            PaymentChoice(
                id=f"upi_app:{method['id']}",
                label=method.get("displayName") or str(method["id"]),
                kind="upi_app",
                checkout_args={"paymentMethod": "UPI", "intentApp": method["id"]},
            )
        )
    for method in (platforms.get("desktop") or {}).get("methods") or []:
        if method.get("enabled") is False or str(method.get("id", "")).lower() not in QR_METHOD_IDS:
            continue
        choices.append(
            PaymentChoice(
                id=f"upi_qr:{method['id']}",
                label=method.get("displayName") or "Scan a UPI QR code",
                kind="upi_qr",
                checkout_args={"paymentMethod": "UPI", "generateUPIQR": True},
            )
        )
    for key, kind in (("cod", "cash"), ("swiggyMoney", "swiggy_money")):
        option = options.get(key) or {}
        if option.get("available") and option.get("id"):
            choices.append(
                PaymentChoice(
                    id=f"{kind}:{option['id']}",
                    label=option.get("displayName") or str(option["id"]),
                    kind=kind,
                    checkout_args={"paymentMethod": option["id"]},
                )
            )
    return choices


async def list_payment_choices(
    session: Session, gateway: SwiggyGateway, household_id: int, *, now: datetime
) -> list[PaymentChoice]:
    async with instamart(session, gateway, household_id, now=now) as im:
        options = (await im.call("get_payment_options", {})).data
    return payment_choices(options if isinstance(options, dict) else {})


@dataclass
class Outcome:
    checkout: SwiggyCheckout
    message: str | None  # Swiggy's words, shown as given


def household_checkout(session: Session, household_id: int, checkout_id: int) -> SwiggyCheckout:
    checkout = get_checkout(session, checkout_id)
    if checkout.household_id != household_id:
        raise ConflictError(f"Checkout {checkout_id} belongs to another household")
    return checkout


def _record(session: Session, checkout: SwiggyCheckout, order_id: str, now: datetime) -> None:
    """The order goes into spending, and linked items into the pantry."""
    lines = []
    for line in checkout.lines:
        item_id, pack_amount = line.get("item_id"), line.get("pack_amount")
        # None when the item was deleted after the review: the line is kept, unlinked.
        item = session.get(Item, item_id) if item_id else None
        if item is not None and item.household_id != checkout.household_id:
            item = None
        lines.append(
            LineInput(
                description=str(line.get("name") or line.get("spin_id")),
                # Swiggy's item-level prices are not confirmed to be per line; the total is.
                price_paise=None,
                item_id=item.id if item else None,
                amount=line["quantity"] * pack_amount if item and pack_amount else None,
                unit=item.unit.value if item and pack_amount else None,
                packs=line.get("quantity"),
            )
        )
    try:
        purchase = record_purchase(
            session,
            checkout.household_id,
            source=PurchaseSource.SWIGGY,
            bought_on=household_today(session, checkout.household_id, now),
            total_paise=checkout.total_paise,
            lines=lines,
            store="Swiggy Instamart",
            external_id=order_id,
        )
    except ConflictError:  # an order-history import got there first: link that purchase
        checkout.purchase_id = session.scalar(
            select(Purchase.id).where(
                Purchase.household_id == checkout.household_id,
                Purchase.source == PurchaseSource.SWIGGY,
                Purchase.external_id == order_id,
            )
        )
        return
    checkout.purchase_id = purchase.id


def _set(checkout: SwiggyCheckout, status: CheckoutStatus, message: str | None) -> None:
    checkout.status = status
    if message:
        checkout.message = message[:500]


async def place_order(
    session: Session,
    gateway: SwiggyGateway,
    household_id: int,
    checkout_id: int,
    *,
    payment_choice: str,
    confirmed: bool,
    now: datetime,
) -> Outcome:
    if not confirmed:
        raise ValueError("Placing an order needs the household's explicit confirmation")
    checkout = household_checkout(session, household_id, checkout_id)
    if checkout.status != CheckoutStatus.REVIEWED:
        raise ConflictError(f"This cart is {checkout.status}; build and review a new one")
    refuse_if_unsettled(session, household_id)
    _claim(session, checkout, now)

    sent = False
    try:
        async with instamart(session, gateway, household_id, now=now) as im:
            cart = (await im.call("get_cart", {})).data
            if fingerprint(cart, checkout.address_id) != checkout.fingerprint:
                _set(checkout, CheckoutStatus.SUPERSEDED, "The cart changed after it was reviewed")
                session.commit()
                raise ConflictError("The Swiggy cart changed since it was shown; review it again")
            options = (await im.call("get_payment_options", {})).data
            choices = payment_choices(options if isinstance(options, dict) else {})
            choice = next((c for c in choices if c.id == payment_choice), None)
            if choice is None:
                raise ConflictError("That payment method is not offered for this cart now")
            checkout.payment_method = choice.kind
            session.commit()
            sent = True  # from here on, the order may have gone out
            return await _send_checkout(session, im, checkout, choice, now)
    except BaseException:
        if not sent:
            _release(session, checkout)
        raise


def _release(session: Session, checkout: SwiggyCheckout) -> None:
    """Nothing went out to Swiggy: the reviewed cart can be ordered again."""
    if checkout.status == CheckoutStatus.PLACING:
        checkout.status = CheckoutStatus.REVIEWED
        checkout.placing_at = None
        session.commit()


def _claim(session: Session, checkout: SwiggyCheckout, now: datetime) -> None:
    """Mark the cart as being ordered, in one step, before anything goes to Swiggy.

    Two requests at once (a double tap) both see a reviewed cart; only one of them can move it
    to PLACING, so only one order goes out. It also refuses while another attempt is open.
    """
    other = aliased(SwiggyCheckout)
    claimed = session.scalar(
        update(SwiggyCheckout)
        .where(
            SwiggyCheckout.id == checkout.id,
            SwiggyCheckout.status == CheckoutStatus.REVIEWED,
            ~select(other.id)
            .where(other.household_id == checkout.household_id, other.status.in_(UNSETTLED))
            .exists(),
        )
        .values(status=CheckoutStatus.PLACING, placing_at=now)
        .returning(SwiggyCheckout.id)
        .execution_options(synchronize_session=False)
    )
    session.commit()
    session.refresh(checkout)
    if claimed is None:
        raise ConflictError("This cart is already being ordered, or another order is not settled")


async def _send_checkout(
    session: Session,
    im: Instamart,
    checkout: SwiggyCheckout,
    choice: PaymentChoice,
    now: datetime,
) -> Outcome:
    try:
        result = await im.call_once(
            "checkout", {"addressId": checkout.address_id, **choice.checkout_args}
        )
    except SwiggyToolError as exc:  # Swiggy answered: nothing was placed
        _set(checkout, CheckoutStatus.FAILED, str(exc))
        session.commit()
        return Outcome(checkout, str(exc))
    except SwiggyAuthError:  # refused before it was processed
        message = "The Swiggy login expired before the order went out; log in and try again"
        _set(checkout, CheckoutStatus.FAILED, message)
        session.commit()
        return Outcome(checkout, message)
    except Exception:
        log.exception("Swiggy checkout %s: no usable answer", checkout.id)
        _set(checkout, CheckoutStatus.UNKNOWN, UNCLEAR_MESSAGE)
        session.commit()
        return Outcome(checkout, UNCLEAR_MESSAGE)

    try:
        _apply_answer(session, checkout, result, now)
    except Exception:  # Swiggy answered, in a shape we cannot read: it may have been placed
        log.exception("Swiggy checkout %s: answer could not be read", checkout.id)
        session.rollback()  # back to the committed PLACING; drop anything half-recorded
        _set(checkout, CheckoutStatus.UNKNOWN, UNCLEAR_MESSAGE)
    session.commit()  # kept even if closing the connection fails afterwards
    return Outcome(checkout, checkout.message)  # Swiggy's words, plus any note of ours


def _apply_answer(
    session: Session, checkout: SwiggyCheckout, result: ToolResult, now: datetime
) -> None:
    data = result.data if isinstance(result.data, dict) else {}
    if "orders" in data:  # one order per store
        placed = [
            str(order["orderId"])
            for order in data["orders"]
            if order.get("orderId") and not order.get("error")
        ]
        checkout.order_ids = placed
        partial = "" if data.get("allSucceeded") else " Some stores failed; see the Swiggy app."
        _set(
            checkout,
            CheckoutStatus.PLACED if placed else CheckoutStatus.FAILED,
            (result.message or "") + partial,
        )
        # Lines are not split by store: the order-history import records each store's order.
    elif data.get("status") == "PENDING_PAYMENT":
        checkout.order_ids = [str(data["orderId"])]
        checkout.paas_id = str(data.get("paasId") or "") or None
        checkout.transaction_id = str(data.get("transactionId") or "") or None
        checkout.payment_url = data.get("bridgeUrl")
        checkout.poll_interval_ms = data.get("pollingIntervalInMs")
        if data.get("maxTimeToPollForInMs"):
            checkout.poll_until = now + timedelta(milliseconds=int(data["maxTimeToPollForInMs"]))
        _set(checkout, CheckoutStatus.AWAITING_PAYMENT, result.message)
    elif data.get("orderId"):
        checkout.order_ids = [str(data["orderId"])]
        _set(checkout, CheckoutStatus.PLACED, result.message)
        _record(session, checkout, str(data["orderId"]), now)
    else:
        _set(checkout, CheckoutStatus.UNKNOWN, result.message or "Swiggy's answer had no order id")


async def check_payment(
    session: Session, gateway: SwiggyGateway, household_id: int, checkout_id: int, *, now: datetime
) -> Outcome:
    """One payment check for a UPI order; confirm it when Swiggy has not already."""
    checkout = household_checkout(session, household_id, checkout_id)
    if checkout.status != CheckoutStatus.AWAITING_PAYMENT:
        raise ConflictError(f"This order is {checkout.status}, not waiting for payment")
    order_id = (checkout.order_ids or [""])[0]
    async with instamart(session, gateway, household_id, now=now) as im:
        status = (
            await im.call("check_payment_status", {"paasId": checkout.paas_id, "orderId": order_id})
        ).data
        if status.get("isTerminalSuccess"):
            if status.get("confirmed"):
                _set(checkout, CheckoutStatus.PLACED, None)
                _record(session, checkout, order_id, now)
                return Outcome(checkout, None)
            return await _confirm(session, im, checkout, order_id, now)
        if status.get("isTerminalFailure") or status.get("terminal"):
            message = f"Payment {status.get('status')}: nothing more will happen for this attempt"
            _set(checkout, CheckoutStatus.FAILED, message)
            return Outcome(checkout, message)
        if checkout.poll_until is not None and now >= checkout.poll_until:
            # Swiggy: at the polling cap, call confirm_order once to settle it.
            return await _confirm(session, im, checkout, order_id, now)
    return Outcome(checkout, "Waiting for the payment")


async def _confirm(
    session: Session, im: Instamart, checkout: SwiggyCheckout, order_id: str, now: datetime
) -> Outcome:
    args = {"orderId": order_id, "paasId": checkout.paas_id}
    if checkout.transaction_id:
        args["transactionId"] = checkout.transaction_id
    result = await im.call("confirm_order", args)
    outcome = str((result.data or {}).get("result", "")).lower()
    if outcome == "success":
        _set(checkout, CheckoutStatus.PLACED, result.message)
        _record(session, checkout, order_id, now)
    elif outcome == "failed":
        _set(
            checkout, CheckoutStatus.FAILED, result.message or "Swiggy could not complete the order"
        )
    elif checkout.poll_until is not None and now >= checkout.poll_until:
        _set(
            checkout,
            CheckoutStatus.UNKNOWN,
            "The payment did not settle in time. Check the order in the Swiggy app.",
        )
    session.flush()
    return Outcome(checkout, result.message)


def claimed_order_ids(session: Session, household_id: int, *, besides: int) -> set[str]:
    """Swiggy order ids that other order attempts of this household already own."""
    checkouts = session.scalars(
        select(SwiggyCheckout).where(
            SwiggyCheckout.household_id == household_id, SwiggyCheckout.id != besides
        )
    )
    return {order_id for checkout in checkouts for order_id in checkout.order_ids or []}


def settle(
    session: Session,
    household_id: int,
    checkout_id: int,
    *,
    placed: bool,
    order_id: str | None = None,
    now: datetime,
) -> SwiggyCheckout:
    """The household looked at its Swiggy orders after an unclear answer, and tells us.

    With the order's id (or one Swiggy already gave), the order goes into spending and the
    pantry; without it, the next order-history import records it.
    """
    checkout = household_checkout(session, household_id, checkout_id)
    if checkout.status not in (CheckoutStatus.PLACING, CheckoutStatus.UNKNOWN):
        raise ConflictError(f"This order is {checkout.status}; there is nothing to settle")
    if not placed:
        if order_id:
            raise ValueError("An order id goes only with an order that was placed")
        _set(checkout, CheckoutStatus.FAILED, "Not placed, as seen in the Swiggy app")
        session.flush()
        return checkout
    if order_id is None and len(checkout.order_ids or []) == 1:
        order_id = (checkout.order_ids or [])[0]  # Swiggy gave it before the answer was lost
    if order_id and order_id in claimed_order_ids(session, household_id, besides=checkout.id):
        raise ConflictError(f"Swiggy order {order_id} belongs to another order attempt")
    _set(checkout, CheckoutStatus.PLACED, "Placed, as seen in the Swiggy app")
    if order_id:
        checkout.order_ids = [order_id]
        _record(session, checkout, order_id, checkout.placing_at or now)
    session.flush()
    return checkout


@dataclass(frozen=True)
class Delivery:
    order_id: str
    eta_text: str | None
    delivery_by: datetime | None
    status_text: str | None
    delivered: bool
    cancelled: bool
    live_eta_available: bool
    poll_interval_s: int | None


async def delivery_status(
    session: Session, gateway: SwiggyGateway, household_id: int, checkout_id: int, *, now: datetime
) -> list[Delivery]:
    checkout = household_checkout(session, household_id, checkout_id)
    if not checkout.order_ids:
        raise ConflictError("This attempt has no Swiggy order to track")
    found = []
    async with instamart(session, gateway, household_id, now=now) as im:
        for order_id in checkout.order_ids:
            data = (
                await im.call(
                    "get_delivery_status", {"orderId": order_id, "addressId": checkout.address_id}
                )
            ).data
            by = data.get("deliveryBy")
            found.append(
                Delivery(
                    order_id=order_id,
                    eta_text=data.get("etaText"),
                    delivery_by=datetime.fromtimestamp(by / 1000, tz=now.tzinfo) if by else None,
                    status_text=data.get("statusText"),
                    delivered=bool(data.get("delivered")),
                    cancelled=bool(data.get("cancelled")),
                    live_eta_available=not data.get("disabled"),
                    poll_interval_s=data.get("pollIntervalSec"),
                )
            )
    return found
