import hashlib
import json
import math

from sqlalchemy import select, update

from home_butler.core.errors import ConflictError, NotFoundError, NotReadyError
from home_butler.db.models import CheckoutStatus, SwiggyCheckout
from home_butler.households.service import require_store
from home_butler.pantry.plan import build_plan
from home_butler.shopping.picks import group_name, waiting_picks
from home_butler.swiggy.accounts import get_account, instamart, require_address
from home_butler.swiggy.catalog import money, preferred_products
from home_butler.swiggy.tools import SwiggyToolError

# Building the Swiggy cart from the plan and showing it for review.
# update_cart replaces the whole cart, so the full list is always sent. The review keeps a
# fingerprint of what the household saw (items, quantities, total, address); checkout later
# refuses a live cart that no longer matches it.

# A checkout in one of these is not finished: no new cart until the household settles it
UNSETTLED = (CheckoutStatus.PLACING, CheckoutStatus.UNKNOWN, CheckoutStatus.AWAITING_PAYMENT)


# --------------------------------------------------
# 1. CHECKOUT RECORDS
# --------------------------------------------------


def get_checkout(session, checkout_id):
    checkout = session.get(SwiggyCheckout, checkout_id)
    if checkout is None:
        raise NotFoundError(f"Swiggy checkout {checkout_id} not found")
    return checkout


def refuse_if_unsettled(session, household_id):
    open_one = session.scalar(
        select(SwiggyCheckout).where(
            SwiggyCheckout.household_id == household_id, SwiggyCheckout.status.in_(UNSETTLED)
        )
    )
    if open_one is not None:
        raise ConflictError(
            f"Order attempt {open_one.id} is not settled ({open_one.status}); "
            "settle it before building a new cart"
        )


# --------------------------------------------------
# 2. WHAT THE PLAN SAYS TO BUY
# --------------------------------------------------


def plan_lines(session, household_id, today, cover_days):
    # What the plan says to buy, in packs of each item's preferred Swiggy product.
    # Starts from the exact shortfall, not the plan's amount rounded to the item's own packs,
    # so the amount is rounded once, to the pack Swiggy sells.
    products = preferred_products(session, household_id)
    planned = []
    not_linked = []  # plan items with no Swiggy product

    for status in build_plan(session, household_id, today, cover_days):
        if status["line"] is None or status["line"]["shortfall"] <= 0:
            continue
        product = products.get(status["item_id"])
        if product is None:
            not_linked.append(status["name"])
            continue

        packs = math.ceil(round(status["line"]["shortfall"] / product.pack_amount, 9))
        planned.append(
            {
                "spin_id": product.spin_id,
                "sku_id": product.sku_id,
                "quantity": packs,
                "item_id": status["item_id"],
                "pack_amount": product.pack_amount,
            }
        )
    return planned, not_linked


def add_picks_to_items(added, items, by_spin):
    # The added picks join the cart; a product the plan already buys gets more packs
    for pick in added:
        if pick.spin_id in by_spin:
            for item in items:
                if item["spinId"] == pick.spin_id:
                    item["quantity"] += pick.quantity
            continue
        items.append({"spinId": pick.spin_id, "skuId": pick.sku_id, "quantity": pick.quantity})
        by_spin[pick.spin_id] = {
            "item_id": pick.item_id,
            "pack_amount": pick.pack_amount,
            "group": group_name(pick),
        }


# --------------------------------------------------
# 3. READ THE CART SWIGGY SHOWS
# --------------------------------------------------


def fingerprint(cart, address_id):
    # Items, quantities, amount to pay and address, as one hash
    items = []
    for line in cart.get("items") or []:
        items.append((str(line.get("spinId")), int(line.get("quantity") or 0)))
    items.sort()

    to_pay = (cart.get("billBreakdown") or {}).get("toPay") or {}
    payload = {"address": address_id, "items": items, "to_pay": to_pay.get("value")}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def cart_warnings(cart, update_answer=None):
    # Everything Swiggy flagged; the docs ask to check these before checkout
    if update_answer is None:
        update_answer = {}
    warnings = []

    if cart.get("addressWarning"):
        warnings.append(str(cart["addressWarning"]))

    cart_warning = cart.get("cartWarning")
    if isinstance(cart_warning, dict) and cart_warning.get("message"):
        warnings.append(str(cart_warning["message"]))

    for line in cart.get("unserviceableItems") or []:
        warnings.append(f"Not deliverable here: {line.get('itemName')}")

    for line in update_answer.get("removedOutOfStockItems") or []:
        warnings.append(f"Out of stock, removed: {line.get('itemName')}")

    for line in update_answer.get("reducedQuantityItems") or []:
        reason = f" ({line['reason']})" if line.get("reason") else ""
        warnings.append(
            f"{line.get('itemName')}: {line.get('cappedQuantity')} instead of "
            f"{line.get('requestedQuantity')}{reason}"
        )
    return warnings


def review_lines(cart, by_spin):
    # The cart's lines, linked to pantry items through by_spin (spin id -> planned line)
    lines = []
    for line in cart.get("items") or []:
        spin_id = str(line.get("spinId"))
        planned = by_spin.get(spin_id)
        lines.append(
            {
                "spin_id": spin_id,
                "sku_id": str(line.get("skuId")),
                "name": line.get("itemName"),
                "variant": line.get("itemVariant"),
                "quantity": int(line.get("quantity") or 0),
                "in_stock": bool(line.get("isInStockAndAvailable", True)),
                "mrp_paise": money(line.get("mrp")),
                "price_paise": money(line.get("discountedFinalPrice")),
                "item_id": planned["item_id"] if planned else None,
                "pack_amount": planned["pack_amount"] if planned else None,
                "group": planned.get("group") if planned else None,
            }
        )
    return lines


# --------------------------------------------------
# 4. BUILD THE CART AND THE REVIEW
# --------------------------------------------------


async def build_cart(session, gateway, household_id, now, today, lines=None, cover_days=None):
    # Fill the Swiggy cart (from the plan unless lines are given) and return the review.
    # Each given line is a dict with "spin_id", "sku_id" and "quantity".
    require_store(session, household_id, "swiggy")
    account = get_account(session, household_id)
    address_id = require_address(account)
    refuse_if_unsettled(session, household_id)

    not_linked = []
    by_spin = {}
    items = []
    added = []  # Swiggy picks the household added to the list
    if lines is None:
        added = waiting_picks(session, household_id, "swiggy")
        try:
            planned, not_linked = plan_lines(session, household_id, today, cover_days)
        except NotReadyError:
            if not added:
                raise
            planned = []  # no plan yet: the cart is just what they added
        for line in planned:
            items.append(
                {"spinId": line["spin_id"], "skuId": line["sku_id"], "quantity": line["quantity"]}
            )
            by_spin[line["spin_id"]] = line
        add_picks_to_items(added, items, by_spin)
    else:
        for line in lines:
            if line["quantity"] < 1:
                raise ValueError("Quantities must be at least 1")
        for line in lines:
            items.append(
                {"spinId": line["spin_id"], "skuId": line["sku_id"], "quantity": line["quantity"]}
            )
        for product in preferred_products(session, household_id).values():
            by_spin[product.spin_id] = {
                "item_id": product.item_id,
                "pack_amount": product.pack_amount,
            }

    review = {
        "checkout_id": None,  # stays None when there was nothing to put in the cart
        "address_label": account.address_label,
        "lines": [],
        "bill": [],
        "to_pay": None,  # Swiggy's text, shown as given
        "total_paise": None,
        "warnings": [],
        "not_linked": not_linked,
    }
    if not items:
        return review

    # Send the cart to Swiggy and read it back
    async with instamart(session, gateway, household_id, now=now) as im:
        answer = await im.call("update_cart", {"selectedAddressId": address_id, "items": items})
        cart = (await im.call("get_cart", {}))["data"]

    if cart.get("cartAbsent"):
        raise SwiggyToolError(cart.get("cartAbsentReason") or "Swiggy has no cart to show")
    bill = cart.get("billBreakdown") or {}
    to_pay = (bill.get("toPay") or {}).get("value")
    total = money(to_pay)
    if total is None:
        raise SwiggyToolError("Could not read the amount to pay from Swiggy's cart")

    # The newest review replaces older ones that were never ordered
    session.execute(
        update(SwiggyCheckout)
        .where(
            SwiggyCheckout.household_id == household_id,
            SwiggyCheckout.status == CheckoutStatus.REVIEWED,
        )
        .values(status=CheckoutStatus.SUPERSEDED)
    )
    reviewed = review_lines(cart, by_spin)
    bill_rows = []
    for row in bill.get("lineItems") or []:
        bill_rows.append({"label": str(row.get("label")), "value": str(row.get("value"))})
    checkout = SwiggyCheckout(
        household_id=household_id,
        status=CheckoutStatus.REVIEWED,
        address_id=address_id,
        fingerprint=fingerprint(cart, address_id),
        total_paise=total,
        lines=reviewed,
        bill=bill_rows,
        created_at=now,
        updated_at=now,
    )
    session.add(checkout)
    session.flush()
    for pick in added:
        # The object, not only its id: the pick's order is read in this same session
        pick.checkout = checkout  # bought once this cart's order is placed
    session.flush()

    update_answer = answer["data"] if isinstance(answer["data"], dict) else None

    review["checkout_id"] = checkout.id
    review["lines"] = reviewed
    review["bill"] = bill_rows
    review["to_pay"] = str(to_pay)
    review["total_paise"] = total
    review["warnings"] = cart_warnings(cart, update_answer)
    return review
