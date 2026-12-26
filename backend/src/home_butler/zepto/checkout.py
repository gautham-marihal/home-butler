import logging
import re

from sqlalchemy import select, update
from sqlalchemy.orm import aliased

from home_butler.core.errors import ConflictError
from home_butler.db.models import CheckoutStatus, ZeptoOrder
from home_butler.households.service import require_store
from home_butler.zepto.accounts import shop
from home_butler.zepto.cart import UNSETTLED, check_live_cart, household_order
from home_butler.zepto.tools import ZeptoAuthError, ZeptoForbiddenError, ZeptoToolError

# Ordering a reviewed Zepto cart, cash on delivery only (Zepto's rules and ours):
# - get_payment_methods before ordering; the household chooses, every time
# - create_order with confirmOrder false is a preview; the order goes out only with
#   confirmOrder true, after the household's own Confirm, sent exactly once (never retried)
# - a drop zone only when the preview asks for one, chosen by the household from Zepto's list
# - an unclear answer is checked against the order history, never sent again
# - tracking, cancelling and support stay in the Zepto app
#
# Zepto's answers to get_payment_methods and create_order have not been seen yet (nothing
# was ordered while building this). They are read loosely, Zepto's own words are kept and
# shown, and anything unclear counts as not placed only when Zepto said so.

log = logging.getLogger("home_butler.zepto")

COD = "cod"  # our id for cash on delivery
COD_LABEL = "Cash on Delivery"  # Zepto asks for its exact payment method names
COD_WORDS = re.compile(r"\bcod\b|cash\s*on\s*delivery", re.IGNORECASE)
NOT_OFFERED = re.compile(r"not available|unavailable|disabled|not allowed", re.IGNORECASE)
# get_payment_methods in words: "Available Payment Methods" ... "Unavailable methods:" ...
UNAVAILABLE_PART = re.compile(r"^\W*unavailable\b", re.IGNORECASE)
AVAILABLE_PART = re.compile(r"^\W*available\b", re.IGNORECASE)
PREVIEW_FEES = (("deliveryFee", "delivery"), ("packagingFee", "packaging"), ("taxes", "taxes"))
# The preview's fees as bill rows, under the names of Zepto's own fields
BILL_FEES = (("deliveryFee", "Delivery fee"), ("packagingFee", "Packaging fee"), ("taxes", "Taxes"))
FEE_TITLE = 40  # characters of a fee's own title
TRACK = "Track it in the Zepto app."
UNCLEAR_MESSAGE = (
    "Zepto did not confirm whether the order went through. Check your orders in the Zepto "
    "app before ordering again. Nothing will be sent again."
)
AI_NOTE = "Pantrio is AI and can make mistakes. Check the cart before you confirm."
MESSAGE_LENGTH = 500


# --------------------------------------------------
# 1. READ ZEPTO'S ANSWERS
# --------------------------------------------------


def dicts_in(value):
    # Every dict inside an answer, at any depth
    if isinstance(value, dict):
        yield value
        for inner in value.values():
            yield from dicts_in(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from dicts_in(inner)


def turned_off(method):
    # A payment method marked as not usable (available: false, disabled: true, ...)
    for key, value in method.items():
        if not isinstance(value, bool):
            continue
        name = key.lower()
        if value is False and ("avail" in name or "enabled" in name or "active" in name):
            return True
        if value is True and ("disabled" in name or "unavailable" in name):
            return True
    return False


def cod_offered(result):
    # Whether Zepto offers cash on delivery for the cart now
    methods = []
    for found in dicts_in(result["data"]):
        if any(isinstance(v, str) and COD_WORDS.search(v) for v in found.values()):
            methods.append(found)
    if methods:
        return any(not turned_off(method) for method in methods)
    # In words (as Zepto answers now): a COD line outside the "Unavailable methods" part
    unavailable = False
    for line in (result["message"] or "").splitlines():
        if UNAVAILABLE_PART.search(line):
            unavailable = True
        elif AVAILABLE_PART.search(line):
            unavailable = False
        elif COD_WORDS.search(line) and not unavailable and not NOT_OFFERED.search(line):
            return True
    return False


def words_of(result):
    # Zepto's own short words in an answer: a message or summary in the data, else the first
    # line of its text. Not the whole text: Zepto's texts can carry the full address.
    data = result["data"]
    if isinstance(data, dict):
        for key in ("message", "summary"):
            if isinstance(data.get(key), str) and data[key].strip():
                return data[key].strip()
    for line in (result["message"] or "").splitlines():
        line = line.replace("*", "").strip()
        if line:
            return line
    return None


def rupees_text(paise):
    return f"Rs {paise / 100:.2f}"


def money(data, key):
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def preview_text(result):
    # Zepto's preview in one line from its numbers (paise): "To pay Rs 81.00: items Rs 22.00,
    # discount -Rs 2.00, delivery Rs 35.00, ...". Never its address. None if not readable.
    data = result["data"]
    if not isinstance(data, dict):
        return words_of(result)
    to_pay = money(data, "toPayAmount")
    if to_pay is None:
        return words_of(result)
    parts = []
    if money(data, "subTotal") is not None:
        parts.append(f"items {rupees_text(data['subTotal'])}")
    if money(data, "discount"):
        parts.append(f"discount -{rupees_text(data['discount'])}")
    for key, name in PREVIEW_FEES:
        if money(data, key) is not None:
            parts.append(f"{name} {rupees_text(data[key])}")
    for fee in data.get("otherFees") or []:
        if isinstance(fee, dict) and money(fee, "amount") is not None:
            title = " ".join(str(fee.get("title") or "other fee").split())[:40]
            parts.append(f"{title.lower()} {rupees_text(fee['amount'])}")
    text = f"To pay {rupees_text(to_pay)}"
    return f"{text}: {', '.join(parts)}" if parts else text


def bill_row(label, paise, kind):
    return {"label": label, "paise": paise, "kind": kind}


def preview_bill(result):
    # The preview's numbers as a bill for the order preview page:
    # {"rows": [{"label", "paise", "kind": items|discount|fee}], "to_pay_paise"}, or None
    # when Zepto sent no amount to pay. A fee of 0 is kept only for delivery ("Free").
    data = result["data"]
    if not isinstance(data, dict) or money(data, "toPayAmount") is None:
        return None
    rows = []
    if money(data, "subTotal") is not None:
        rows.append(bill_row("Items", data["subTotal"], "items"))
    if money(data, "discount"):
        rows.append(bill_row("Discount", data["discount"], "discount"))
    for key, label in BILL_FEES:
        amount = money(data, key)
        if amount or (amount == 0 and key == "deliveryFee"):
            rows.append(bill_row(label, amount, "fee"))
    for fee in data.get("otherFees") or []:
        if isinstance(fee, dict) and money(fee, "amount"):
            title = " ".join(str(fee.get("title") or "Other fee").split())[:FEE_TITLE]
            rows.append(bill_row(title, fee["amount"], "fee"))
    return {"rows": rows, "to_pay_paise": data["toPayAmount"]}


def not_deliverable(result):
    data = result["data"]
    return isinstance(data, dict) and data.get("deliverable") is False


def drop_zone_slots(result):
    # Zepto's drop-zone choices when the preview asks for one, else None
    data = result["data"]
    if not isinstance(data, dict) or data.get("dropZoneRequired") is not True:
        return None
    config = data.get("dropZoneConfig")
    slots = []
    for slot in (config.get("slots") if isinstance(config, dict) else None) or []:
        if isinstance(slot, str) and slot.strip():
            slots.append(slot)
        elif isinstance(slot, dict) and isinstance(slot.get("value"), str):
            slots.append(slot["value"])
    if not slots:
        raise ZeptoToolError("Zepto asks where to drop the order, but sent no choices")
    return slots


def history_orders(data):
    # list_order_history: {"orders": [{"id", "code", ...}], "count"} -> [{"id", "code"}]
    orders = []
    listed = data.get("orders") if isinstance(data, dict) else None
    for order in listed or []:
        if isinstance(order, dict) and order.get("id"):
            orders.append({"id": str(order["id"]), "code": str(order.get("code") or "")})
    return orders


# --------------------------------------------------
# 2. PAYMENT, PREVIEW AND DROP ZONE
# --------------------------------------------------


async def require_cod(zepto):
    result = await zepto.call("get_payment_methods", {})
    if not cod_offered(result):
        raise ConflictError("Zepto does not offer cash on delivery for this cart now")


async def payment_choices(session, gateway, household_id, now):
    # What Pantrio can pay with on Zepto now: cash on delivery, when Zepto offers it
    async with shop(session, gateway, household_id, now) as zepto:
        result = await zepto.call("get_payment_methods", {})
    choices = []
    if cod_offered(result):
        choices.append({"id": COD, "label": COD_LABEL})
    return {"choices": choices, "zepto_said": words_of(result)}


async def preview(zepto, order):
    # create_order with confirmOrder false: Zepto's preview, nothing is ordered.
    # Sent once like every create_order call.
    result = await zepto.call_once(
        "create_order", {"confirmOrder": False, "userAddressId": order.address_id}
    )
    slots = drop_zone_slots(result)
    if slots is None and not_deliverable(result):
        raise ConflictError("Zepto cannot deliver this order to the address now")
    return {"words": preview_text(result), "bill": preview_bill(result), "slots": slots}


def reviewed_order(session, household_id, order_id):
    order = household_order(session, household_id, order_id)
    if order.status != CheckoutStatus.REVIEWED:
        raise ConflictError(f"This cart is {order.status}; build and review a new one")
    return order


async def prepare(session, gateway, household_id, order_id, now):
    # Before a proposal: the cart is unchanged, cash on delivery is offered, and Zepto's
    # preview. Returns the order; its drop_zone_slots say if a drop zone is needed first.
    order = reviewed_order(session, household_id, order_id)
    async with shop(session, gateway, household_id, now) as zepto:
        await check_live_cart(session, zepto, order)
        await require_cod(zepto)
        answer = await preview(zepto, order)
    order.preview = answer["words"]
    order.bill = answer["bill"]
    order.drop_zone_slots = answer["slots"]
    session.flush()
    return order


async def choose_drop_zone(session, gateway, household_id, order_id, slot, now):
    # The household's choice, exactly as Zepto offered it; never one we made up
    order = reviewed_order(session, household_id, order_id)
    if slot not in (order.drop_zone_slots or []):
        raise ValueError("Choose one of the drop zones Zepto offered for this order")
    async with shop(session, gateway, household_id, now) as zepto:
        await zepto.call_once(
            "update_drop_zone", {"addressId": order.address_id, "dropZoneSlot": slot}
        )
    order.drop_zone_slots = None
    session.flush()
    return order


def summary_text(order, address):
    lines = []
    for line in order.lines:
        text = f"{line['quantity']} x {line['name']}"
        if line.get("size"):
            text += f" ({line['size']})"
        lines.append(text)
    if order.items_paise is not None:
        lines.append(f"Items: Rs {order.items_paise / 100:.2f} (Zepto's prices, before fees)")
    if order.preview:
        # One line: the review sheet shows "Label: value" lines as details
        lines.append(f"Zepto preview: {' '.join(order.preview.split())}")
    lines.append(f"Deliver to: {address or 'the chosen Zepto address'}")
    lines.append(f"Pay with: {COD_LABEL}")
    lines.append(AI_NOTE)
    return "\n".join(lines)


# --------------------------------------------------
# 3. PLACE THE ORDER (ONLY AFTER THE HOUSEHOLD'S CONFIRM)
# --------------------------------------------------


def set_status(order, status, message):
    order.status = status
    order.message = (message or "")[:MESSAGE_LENGTH] or None


def claim(session, order, now):
    # Mark the order as being placed in one step, before anything goes to Zepto: of two
    # requests at once only one can move it, and none while another order is not settled
    other = aliased(ZeptoOrder)
    other_unsettled = (
        select(other.id)
        .where(other.household_id == order.household_id, other.status.in_(UNSETTLED))
        .exists()
    )
    claimed = session.scalar(
        update(ZeptoOrder)
        .where(
            ZeptoOrder.id == order.id,
            ZeptoOrder.status == CheckoutStatus.REVIEWED,
            ~other_unsettled,
        )
        .values(status=CheckoutStatus.PLACING, placing_at=now)
        .returning(ZeptoOrder.id)
        .execution_options(synchronize_session=False)
    )
    session.commit()
    session.refresh(order)
    if claimed is None:
        raise ConflictError("This cart is already being ordered, or another order is not settled")


def release(session, order):
    # Nothing went out to Zepto: the reviewed cart can be ordered again
    if order.status == CheckoutStatus.PLACING:
        order.status = CheckoutStatus.REVIEWED
        order.placing_at = None
        session.commit()


async def place_order(session, gateway, household_id, order_id, confirmed, now):
    # Returns {"checkout": order, "message"}; the name matches Swiggy's outcome
    if not confirmed:
        raise ValueError("Placing an order needs the household's explicit confirmation")
    order = reviewed_order(session, household_id, order_id)
    require_store(session, household_id, "zepto")
    claim(session, order, now)

    sent = False
    try:
        async with shop(session, gateway, household_id, now) as zepto:
            await check_live_cart(session, zepto, order)
            await require_cod(zepto)
            answer = await preview(zepto, order)
            if answer["slots"]:
                order.drop_zone_slots = answer["slots"]
                session.commit()
                raise ConflictError("Zepto asks where to drop the order: choose a drop zone first")
            known = await zepto.call("list_order_history", {})
            order.known_orders = [o["id"] for o in history_orders(known["data"])]
            session.commit()  # from here on, the order may have been sent
            sent = True
            return await send_order(session, zepto, order)
    except BaseException:
        if not sent:
            release(session, order)
        raise


async def send_order(session, zepto, order):
    # Sent exactly once (call_once): a second create_order could order twice
    try:
        result = await zepto.call_once(
            "create_order", {"confirmOrder": True, "userAddressId": order.address_id}
        )
    except ZeptoToolError as exc:
        # Zepto answered no: nothing was placed
        set_status(order, CheckoutStatus.FAILED, f"{exc}. Nothing was ordered.")
        session.commit()
        return {"checkout": order, "message": order.message}
    except (ZeptoAuthError, ZeptoForbiddenError) as exc:
        # Refused before it was processed
        set_status(order, CheckoutStatus.FAILED, f"{exc}. Nothing was ordered.")
        session.commit()
        return {"checkout": order, "message": order.message}
    except Exception:
        # No usable answer: the order may or may not have gone through
        log.exception("Zepto order %s: no usable answer", order.id)
        set_status(order, CheckoutStatus.UNKNOWN, UNCLEAR_MESSAGE)
        session.commit()
        await look_in_history(session, zepto, order)
        return {"checkout": order, "message": order.message}

    try:
        if drop_zone_slots(result):
            set_status(
                order,
                CheckoutStatus.FAILED,
                "Zepto asks where to drop the order first. Nothing was ordered.",
            )
        else:
            words = words_of(result)
            said = words or "Zepto placed the order."
            set_status(order, CheckoutStatus.PLACED, f"{said} {TRACK}")
    except Exception:
        # Zepto answered in a shape we cannot read: it may have been placed
        log.exception("Zepto order %s: answer could not be read", order.id)
        set_status(order, CheckoutStatus.UNKNOWN, UNCLEAR_MESSAGE)
    session.commit()
    await look_in_history(session, zepto, order)
    return {"checkout": order, "message": order.message}


# --------------------------------------------------
# 4. ORDER HISTORY AFTER PLACING
# --------------------------------------------------


async def look_in_history(session, zepto, order):
    # A new order in Zepto's history since just before placing: its code is kept, and an
    # unclear attempt becomes placed. Best effort: a failed look changes nothing.
    try:
        result = await zepto.call("list_order_history", {})
    except Exception:
        log.warning("Zepto order %s: order history could not be read", order.id)
        return
    known = set(order.known_orders or [])
    new = [o for o in history_orders(result["data"]) if o["id"] not in known]
    if len(new) != 1:
        return  # none yet, or more than one: the household tells us
    order.order_ref = (new[0]["code"] or new[0]["id"])[:100]
    if order.status == CheckoutStatus.UNKNOWN:
        set_status(
            order, CheckoutStatus.PLACED, f"Zepto's order history shows the new order. {TRACK}"
        )
    session.commit()


async def recheck(session, gateway, household_id, order_id, now):
    # An unclear order, looked for again in Zepto's history
    order = household_order(session, household_id, order_id)
    if order.status == CheckoutStatus.UNKNOWN:
        async with shop(session, gateway, household_id, now) as zepto:
            await look_in_history(session, zepto, order)
    return order


def settle(session, household_id, order_id, placed):
    # The household looked in the Zepto app and says whether an unclear order went through
    order = household_order(session, household_id, order_id)
    if order.status != CheckoutStatus.UNKNOWN:
        raise ConflictError(f"This order is {order.status}, not unclear")
    if placed:
        set_status(order, CheckoutStatus.PLACED, f"The household saw it in the Zepto app. {TRACK}")
    else:
        saw_none = "The household saw no such order in the Zepto app."
        set_status(order, CheckoutStatus.FAILED, saw_none)
    session.flush()
    return order
