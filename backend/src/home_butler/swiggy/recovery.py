from datetime import timedelta

from home_butler.core.errors import ConflictError
from home_butler.core.text import name_key
from home_butler.db.models import CheckoutStatus
from home_butler.households.service import get_household
from home_butler.swiggy.accounts import instamart
from home_butler.swiggy.checkout import claimed_order_ids, household_checkout
from home_butler.swiggy.history import fetch_orders, is_cancelled, order_moment, order_total

# After Swiggy's answer to a checkout was lost: which recent orders could be that one.
# Swiggy's docs say to check get_orders after an unclear checkout instead of sending it again.
# This only reads. The household decides, then settles the attempt.

# Either side of the moment the attempt went out; Swiggy's clock and ours may differ a little
MATCH_WINDOW = timedelta(minutes=15)
LOOKUP_PAGES = 3  # newest first; the attempt is recent, so the first pages hold it
UNCLEAR = (CheckoutStatus.PLACING, CheckoutStatus.UNKNOWN)


# --------------------------------------------------
# 1. COMPARE ONE ORDER WITH THE ATTEMPT
# --------------------------------------------------


def as_quantity(value):
    return float(value) if isinstance(value, int | float) else None


def counts(lines):
    # Name -> pack count, with names compared the forgiving way
    found = {}
    for line in lines:
        if line["name"].strip():
            found[name_key(line["name"])] = line["quantity"]
    return found


def compare(order, checkout, sent_at, timezone):
    # How one of Swiggy's orders compares with the attempt; None when it is outside the window
    order_id = str(order.get("orderId") or "")
    created_at = order_moment(order.get("createdAt"), timezone)
    if not order_id or created_at is None or abs(created_at - sent_at) > MATCH_WINDOW:
        return None

    lines = []
    for raw in order.get("items") or []:
        name = str(raw.get("name") or "").strip()
        if name:
            lines.append({"name": name, "quantity": as_quantity(raw.get("quantity"))})

    reviewed_lines = []
    for line in checkout.lines:
        reviewed_lines.append(
            {"name": str(line.get("name") or ""), "quantity": as_quantity(line.get("quantity"))}
        )
    reviewed = counts(reviewed_lines)

    total = order_total(order)
    status = order.get("currentStatus") or order.get("status")

    same_order_id = order_id in (checkout.order_ids or [])  # Swiggy gave it before the loss
    same_total = total is not None and total == checkout.total_paise
    same_items = bool(reviewed) and counts(lines) == reviewed  # same names and pack counts

    return {
        "order_id": order_id,
        "created_at": created_at,
        "minutes_apart": round(abs(created_at - sent_at).total_seconds() / 60),
        "status_text": str(status) if status else None,  # Swiggy's own words
        "cancelled": is_cancelled(order),
        "total_paise": total,
        "lines": lines,
        "same_order_id": same_order_id,
        "same_total": same_total,
        "same_items": same_items,
        "likely": same_order_id or (same_total and same_items),
    }


# --------------------------------------------------
# 2. LIST THE POSSIBLE ORDERS
# --------------------------------------------------


async def possible_orders(session, gateway, household_id, checkout_id, now):
    # Recent Swiggy orders that could be this unclear attempt, likely ones first
    checkout = household_checkout(session, household_id, checkout_id)
    if checkout.status not in UNCLEAR:
        raise ConflictError(f"This order is {checkout.status}; its outcome is already known")
    sent_at = checkout.placing_at or checkout.created_at
    timezone = get_household(session, household_id).timezone
    taken = claimed_order_ids(session, household_id, besides=checkout.id)

    async with instamart(session, gateway, household_id, now=now) as im:
        orders = await fetch_orders(im, LOOKUP_PAGES)

    found = []
    for order in orders:
        if str(order.get("orderId") or "") in taken:
            continue
        match = compare(order, checkout, sent_at=sent_at, timezone=timezone)
        if match is not None:
            found.append(match)

    found.sort(key=lambda m: (not m["likely"], m["minutes_apart"]))
    return found
