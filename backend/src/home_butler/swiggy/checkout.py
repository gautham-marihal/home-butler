import logging
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import aliased

from home_butler.core.errors import ConflictError
from home_butler.db.models import CheckoutStatus, Item, Purchase, PurchaseSource, SwiggyCheckout
from home_butler.households.service import household_today, require_store
from home_butler.spending.service import record_purchase
from home_butler.swiggy.accounts import instamart
from home_butler.swiggy.cart import UNSETTLED, fingerprint, get_checkout, refuse_if_unsettled
from home_butler.swiggy.tools import SwiggyAuthError, SwiggyForbiddenError, SwiggyToolError

# Placing the order, guarded the way Swiggy's docs require:
# - only a reviewed cart, only with the household's explicit confirmation, only with a payment
#   method Swiggy offers for that cart right now, and only while the live cart still matches
#   what was shown
# - checkout is sent once. The attempt is saved as PLACING before it goes out, so a crash or a
#   lost answer can never lead to a second order. A lost answer becomes UNKNOWN: the household
#   checks its recent Swiggy orders (recovery lists the likely ones) and tells us, and nothing
#   new is ordered until then
# - UPI: the household pays through Swiggy's payment link; we check the payment and confirm
#   the order only when Swiggy has not already done so

log = logging.getLogger("home_butler.swiggy")

QR_METHOD_IDS = {"paywithqr", "pay_with_qr", "qr"}  # Swiggy's names for scan-to-pay
UNCLEAR_MESSAGE = (
    "Swiggy did not confirm whether the order went through. Look at your recent Swiggy orders "
    "(the butler can list the likely ones), then tell it whether this order was placed. "
    "Nothing will be re-sent."
)


# --------------------------------------------------
# 1. PAYMENT CHOICES
# --------------------------------------------------


def payment_choices(options):
    # The methods Swiggy offers for this cart, as checkout needs them (never invented).
    # Each is {"id" (stable for this cart), "label", "kind", "checkout_args"}.
    choices = []
    platforms = options.get("platforms") or {}

    # UPI apps on a phone
    for method in (platforms.get("mobile") or {}).get("methods") or []:
        if method.get("enabled") is False or not method.get("id"):
            continue
        choices.append(
            {
                "id": f"upi_app:{method['id']}",
                "label": method.get("displayName") or str(method["id"]),
                "kind": "upi_app",
                "checkout_args": {"paymentMethod": "UPI", "intentApp": method["id"]},
            }
        )

    # Scan a UPI QR code
    for method in (platforms.get("desktop") or {}).get("methods") or []:
        if method.get("enabled") is False:
            continue
        if str(method.get("id", "")).lower() not in QR_METHOD_IDS:
            continue
        choices.append(
            {
                "id": f"upi_qr:{method['id']}",
                "label": method.get("displayName") or "Scan a UPI QR code",
                "kind": "upi_qr",
                "checkout_args": {"paymentMethod": "UPI", "generateUPIQR": True},
            }
        )

    # Cash on delivery and Swiggy Money
    for key, kind in (("cod", "cash"), ("swiggyMoney", "swiggy_money")):
        option = options.get(key) or {}
        if option.get("available") and option.get("id"):
            choices.append(
                {
                    "id": f"{kind}:{option['id']}",
                    "label": option.get("displayName") or str(option["id"]),
                    "kind": kind,
                    "checkout_args": {"paymentMethod": option["id"]},
                }
            )
    return choices


async def list_payment_choices(session, gateway, household_id, now):
    async with instamart(session, gateway, household_id, now=now) as im:
        options = (await im.call("get_payment_options", {}))["data"]
    if not isinstance(options, dict):
        options = {}
    return payment_choices(options)


# --------------------------------------------------
# 2. SMALL HELPERS
# --------------------------------------------------


def household_checkout(session, household_id, checkout_id):
    checkout = get_checkout(session, checkout_id)
    if checkout.household_id != household_id:
        raise ConflictError(f"Checkout {checkout_id} belongs to another household")
    return checkout


def set_status(checkout, status, message):
    checkout.status = status
    if message:
        checkout.message = message[:500]


def record_order(session, checkout, order_id, now):
    # The order goes into spending, and linked items into the pantry
    lines = []
    for line in checkout.lines:
        item_id = line.get("item_id")
        pack_amount = line.get("pack_amount")

        # None when the item was deleted after the review: the line is kept, unlinked
        item = session.get(Item, item_id) if item_id else None
        if item is not None and item.household_id != checkout.household_id:
            item = None

        amount = None
        unit = None
        if item and pack_amount:
            amount = line["quantity"] * pack_amount
            unit = item.unit.value

        lines.append(
            {
                "description": str(line.get("name") or line.get("spin_id")),
                # Swiggy's item-level prices are not confirmed to be per line; the total is
                "price_paise": None,
                "item_id": item.id if item else None,
                "amount": amount,
                "unit": unit,
                "packs": line.get("quantity"),
            }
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
    except ConflictError:
        # An order-history import got there first: link that purchase
        checkout.purchase_id = session.scalar(
            select(Purchase.id).where(
                Purchase.household_id == checkout.household_id,
                Purchase.source == PurchaseSource.SWIGGY,
                Purchase.external_id == order_id,
            )
        )
        return
    checkout.purchase_id = purchase.id


# --------------------------------------------------
# 3. PLACE THE ORDER
# --------------------------------------------------
# place_order and check_payment return {"checkout", "message"}; the message is Swiggy's words.


async def place_order(session, gateway, household_id, checkout_id, payment_choice, confirmed, now):
    if not confirmed:
        raise ValueError("Placing an order needs the household's explicit confirmation")
    checkout = household_checkout(session, household_id, checkout_id)
    if checkout.status != CheckoutStatus.REVIEWED:
        raise ConflictError(f"This cart is {checkout.status}; build and review a new one")
    require_store(session, household_id, "swiggy")
    refuse_if_unsettled(session, household_id)
    claim(session, checkout, now)

    sent = False
    try:
        async with instamart(session, gateway, household_id, now=now) as im:
            # The live cart must still be the one the household reviewed
            cart = (await im.call("get_cart", {}))["data"]
            if fingerprint(cart, checkout.address_id) != checkout.fingerprint:
                set_status(
                    checkout, CheckoutStatus.SUPERSEDED, "The cart changed after it was reviewed"
                )
                session.commit()
                raise ConflictError("The Swiggy cart changed since it was shown; review it again")

            # The payment method must be offered for this cart now
            options = (await im.call("get_payment_options", {}))["data"]
            if not isinstance(options, dict):
                options = {}
            choice = None
            for offered in payment_choices(options):
                if offered["id"] == payment_choice:
                    choice = offered
                    break
            if choice is None:
                raise ConflictError("That payment method is not offered for this cart now")

            # Commit before checkout goes out: from here on, the order may have been sent
            checkout.payment_method = choice["kind"]
            session.commit()
            sent = True
            return await send_checkout(session, im, checkout, choice, now)
    except BaseException:
        if not sent:
            release(session, checkout)
        raise


def claim(session, checkout, now):
    # Mark the cart as being ordered, in one step, before anything goes to Swiggy.
    # Two requests at once (a double tap) both see a reviewed cart; only one of them can move
    # it to PLACING, so only one order goes out. It also refuses while another attempt is open.
    other = aliased(SwiggyCheckout)
    other_unsettled = (
        select(other.id)
        .where(other.household_id == checkout.household_id, other.status.in_(UNSETTLED))
        .exists()
    )
    claimed = session.scalar(
        update(SwiggyCheckout)
        .where(
            SwiggyCheckout.id == checkout.id,
            SwiggyCheckout.status == CheckoutStatus.REVIEWED,
            ~other_unsettled,
        )
        .values(status=CheckoutStatus.PLACING, placing_at=now)
        .returning(SwiggyCheckout.id)
        .execution_options(synchronize_session=False)
    )
    session.commit()
    session.refresh(checkout)
    if claimed is None:
        raise ConflictError("This cart is already being ordered, or another order is not settled")


def release(session, checkout):
    # Nothing went out to Swiggy: the reviewed cart can be ordered again
    if checkout.status == CheckoutStatus.PLACING:
        checkout.status = CheckoutStatus.REVIEWED
        checkout.placing_at = None
        session.commit()


async def send_checkout(session, im, checkout, choice, now):
    # Sent exactly once (call_once): Swiggy does not de-duplicate checkout
    try:
        result = await im.call_once(
            "checkout", {"addressId": checkout.address_id, **choice["checkout_args"]}
        )
    except SwiggyToolError as exc:
        # Swiggy answered: nothing was placed
        set_status(checkout, CheckoutStatus.FAILED, str(exc))
        session.commit()
        return {"checkout": checkout, "message": str(exc)}
    except SwiggyAuthError:
        # Refused before it was processed
        message = "The Swiggy login expired before the order went out; log in and try again"
        set_status(checkout, CheckoutStatus.FAILED, message)
        session.commit()
        return {"checkout": checkout, "message": message}
    except SwiggyForbiddenError as exc:
        # Refused before it was processed: nothing was placed
        message = f"{exc}. Nothing was ordered"
        set_status(checkout, CheckoutStatus.FAILED, message)
        session.commit()
        return {"checkout": checkout, "message": message}
    except Exception:
        # No usable answer: the order may or may not have gone through
        log.exception("Swiggy checkout %s: no usable answer", checkout.id)
        set_status(checkout, CheckoutStatus.UNKNOWN, UNCLEAR_MESSAGE)
        session.commit()
        return {"checkout": checkout, "message": UNCLEAR_MESSAGE}

    try:
        apply_answer(session, checkout, result, now)
    except Exception:
        # Swiggy answered, in a shape we cannot read: it may have been placed
        log.exception("Swiggy checkout %s: answer could not be read", checkout.id)
        session.rollback()  # back to the committed PLACING; drop anything half-recorded
        set_status(checkout, CheckoutStatus.UNKNOWN, UNCLEAR_MESSAGE)
    session.commit()  # kept even if closing the connection fails afterwards
    return {"checkout": checkout, "message": checkout.message}


def apply_answer(session, checkout, result, now):
    data = result["data"] if isinstance(result["data"], dict) else {}
    message = result["message"]

    if "orders" in data:
        # One order per store. Lines are not split by store: the order-history import
        # records each store's order.
        placed = []
        for order in data["orders"]:
            if order.get("orderId") and not order.get("error"):
                placed.append(str(order["orderId"]))
        checkout.order_ids = placed
        note = "" if data.get("allSucceeded") else " Some stores failed; see the Swiggy app."
        status = CheckoutStatus.PLACED if placed else CheckoutStatus.FAILED
        set_status(checkout, status, (message or "") + note)

    elif data.get("status") == "PENDING_PAYMENT":
        # UPI: waiting for the household to pay
        checkout.order_ids = [str(data["orderId"])]
        checkout.paas_id = str(data.get("paasId") or "") or None
        checkout.transaction_id = str(data.get("transactionId") or "") or None
        checkout.payment_url = data.get("bridgeUrl")
        checkout.poll_interval_ms = data.get("pollingIntervalInMs")
        if data.get("maxTimeToPollForInMs"):
            checkout.poll_until = now + timedelta(milliseconds=int(data["maxTimeToPollForInMs"]))
        set_status(checkout, CheckoutStatus.AWAITING_PAYMENT, message)

    elif data.get("orderId"):
        checkout.order_ids = [str(data["orderId"])]
        set_status(checkout, CheckoutStatus.PLACED, message)
        record_order(session, checkout, str(data["orderId"]), now)

    else:
        set_status(checkout, CheckoutStatus.UNKNOWN, message or "Swiggy's answer had no order id")


# --------------------------------------------------
# 4. UPI PAYMENT
# --------------------------------------------------


async def check_payment(session, gateway, household_id, checkout_id, now):
    # One payment check for a UPI order; confirm it when Swiggy has not already
    checkout = household_checkout(session, household_id, checkout_id)
    if checkout.status != CheckoutStatus.AWAITING_PAYMENT:
        raise ConflictError(f"This order is {checkout.status}, not waiting for payment")
    order_id = (checkout.order_ids or [""])[0]

    async with instamart(session, gateway, household_id, now=now) as im:
        args = {"paasId": checkout.paas_id, "orderId": order_id}
        status = (await im.call("check_payment_status", args))["data"]

        if status.get("isTerminalSuccess"):
            if status.get("confirmed"):
                set_status(checkout, CheckoutStatus.PLACED, None)
                record_order(session, checkout, order_id, now)
                return {"checkout": checkout, "message": None}
            return await confirm_order(session, im, checkout, order_id, now)

        if status.get("isTerminalFailure") or status.get("terminal"):
            message = f"Payment {status.get('status')}: nothing more will happen for this attempt"
            set_status(checkout, CheckoutStatus.FAILED, message)
            return {"checkout": checkout, "message": message}

        if checkout.poll_until is not None and now >= checkout.poll_until:
            # Swiggy: at the polling cap, call confirm_order once to settle it
            return await confirm_order(session, im, checkout, order_id, now)

    return {"checkout": checkout, "message": "Waiting for the payment"}


async def confirm_order(session, im, checkout, order_id, now):
    args = {"orderId": order_id, "paasId": checkout.paas_id}
    if checkout.transaction_id:
        args["transactionId"] = checkout.transaction_id
    result = await im.call("confirm_order", args)

    outcome = str((result["data"] or {}).get("result", "")).lower()
    if outcome == "success":
        set_status(checkout, CheckoutStatus.PLACED, result["message"])
        record_order(session, checkout, order_id, now)
    elif outcome == "failed":
        message = result["message"] or "Swiggy could not complete the order"
        set_status(checkout, CheckoutStatus.FAILED, message)
    elif checkout.poll_until is not None and now >= checkout.poll_until:
        message = "The payment did not settle in time. Check the order in the Swiggy app."
        set_status(checkout, CheckoutStatus.UNKNOWN, message)
    session.flush()
    return {"checkout": checkout, "message": result["message"]}


# --------------------------------------------------
# 5. SETTLE AN UNCLEAR ORDER
# --------------------------------------------------


def claimed_order_ids(session, household_id, besides):
    # Swiggy order ids that other order attempts of this household already own
    checkouts = session.scalars(
        select(SwiggyCheckout).where(
            SwiggyCheckout.household_id == household_id, SwiggyCheckout.id != besides
        )
    )
    taken = set()
    for checkout in checkouts:
        for order_id in checkout.order_ids or []:
            taken.add(order_id)
    return taken


def settle(session, household_id, checkout_id, placed, now, order_id=None):
    # The household looked at its Swiggy orders after an unclear answer, and tells us.
    # With the order's id (or one Swiggy already gave), the order goes into spending and the
    # pantry; without it, the next order-history import records it.
    checkout = household_checkout(session, household_id, checkout_id)
    if checkout.status not in (CheckoutStatus.PLACING, CheckoutStatus.UNKNOWN):
        raise ConflictError(f"This order is {checkout.status}; there is nothing to settle")

    if not placed:
        if order_id:
            raise ValueError("An order id goes only with an order that was placed")
        set_status(checkout, CheckoutStatus.FAILED, "Not placed, as seen in the Swiggy app")
        session.flush()
        return checkout

    if order_id is None and len(checkout.order_ids or []) == 1:
        order_id = checkout.order_ids[0]  # Swiggy gave it before the answer was lost
    if order_id and order_id in claimed_order_ids(session, household_id, besides=checkout.id):
        raise ConflictError(f"Swiggy order {order_id} belongs to another order attempt")

    set_status(checkout, CheckoutStatus.PLACED, "Placed, as seen in the Swiggy app")
    if order_id:
        checkout.order_ids = [order_id]
        record_order(session, checkout, order_id, checkout.placing_at or now)
    session.flush()
    return checkout


# --------------------------------------------------
# 6. DELIVERY TRACKING
# --------------------------------------------------


async def delivery_status(session, gateway, household_id, checkout_id, now):
    checkout = household_checkout(session, household_id, checkout_id)
    if not checkout.order_ids:
        raise ConflictError("This attempt has no Swiggy order to track")

    found = []
    async with instamart(session, gateway, household_id, now=now) as im:
        for order_id in checkout.order_ids:
            args = {"orderId": order_id, "addressId": checkout.address_id}
            data = (await im.call("get_delivery_status", args))["data"]

            by = data.get("deliveryBy")
            delivery_by = None
            if by:
                delivery_by = datetime.fromtimestamp(by / 1000, tz=now.tzinfo)

            found.append(
                {
                    "order_id": order_id,
                    "eta_text": data.get("etaText"),
                    "delivery_by": delivery_by,
                    "status_text": data.get("statusText"),
                    "delivered": bool(data.get("delivered")),
                    "cancelled": bool(data.get("cancelled")),
                    "live_eta_available": not data.get("disabled"),
                    "poll_interval_s": data.get("pollIntervalSec"),
                }
            )
    return found
