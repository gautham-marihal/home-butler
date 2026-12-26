import hashlib
import json
import math

from sqlalchemy import select, update

from home_butler.core.errors import ConflictError, NotFoundError, NotReadyError
from home_butler.db.models import CheckoutStatus, ZeptoOrder, ZeptoProduct
from home_butler.households.service import require_store
from home_butler.pantry.plan import build_plan
from home_butler.shopping.picks import group_name, waiting_picks
from home_butler.zepto.accounts import get_account, require_address, shop
from home_butler.zepto.catalog import paise
from home_butler.zepto.tools import ZeptoToolError

# Building the Zepto cart from the plan and the picks the household added, for review.
# update_cart with replaceCart sends the whole cart, so the full list always goes. The
# review keeps a fingerprint of the live cart (products, quantities, address); ordering
# later refuses a cart that no longer matches it.

# An order in one of these is not finished: no new cart until the household settles it
UNSETTLED = (CheckoutStatus.PLACING, CheckoutStatus.UNKNOWN)


# --------------------------------------------------
# 1. ORDER RECORDS
# --------------------------------------------------


def household_order(session, household_id, order_id):
    order = session.get(ZeptoOrder, order_id)
    if order is None or order.household_id != household_id:
        raise NotFoundError(f"Zepto order {order_id} not found")
    return order


def refuse_if_unsettled(session, household_id):
    open_one = session.scalar(
        select(ZeptoOrder).where(
            ZeptoOrder.household_id == household_id, ZeptoOrder.status.in_(UNSETTLED)
        )
    )
    if open_one is not None:
        raise ConflictError(
            f"Zepto order {open_one.id} is not settled ({open_one.status}); "
            "settle it before building a new cart"
        )


# --------------------------------------------------
# 2. WHAT TO PUT IN THE CART
# --------------------------------------------------


def preferred(session, household_id):
    # Item id -> the Zepto product its carts use
    products = session.scalars(
        select(ZeptoProduct).where(
            ZeptoProduct.household_id == household_id, ZeptoProduct.preferred.is_(True)
        )
    )
    return {product.item_id: product for product in products}


def plan_lines(session, household_id, today, cover_days):
    # What the plan says to buy, in packs of each item's linked Zepto product
    products = preferred(session, household_id)
    planned = {}
    not_linked = []  # plan items with no Zepto product
    for status in build_plan(session, household_id, today, cover_days):
        if status["line"] is None or status["line"]["shortfall"] <= 0:
            continue
        product = products.get(status["item_id"])
        if product is None:
            not_linked.append(status["name"])
            continue
        packs = math.ceil(round(status["line"]["shortfall"] / product.pack_amount, 9))
        planned[product.variant_id] = {
            "quantity": packs,
            "item_id": status["item_id"],
            "pack_amount": product.pack_amount,
            "group": None,
        }
    return planned, not_linked


def add_picks(wanted, picks):
    # The added picks join the cart; a product the plan already buys gets more packs
    for pick in picks:
        if pick.variant_id in wanted:
            wanted[pick.variant_id]["quantity"] += pick.quantity
            continue
        wanted[pick.variant_id] = {
            "quantity": pick.quantity,
            "item_id": pick.item_id,
            "pack_amount": pick.pack_amount,
            "group": group_name(pick),
        }


def given_lines(session, household_id, lines):
    # Exact lines from the agent: [{"variant_id", "quantity"}]
    linked = {p.variant_id: p for p in preferred(session, household_id).values()}
    wanted = {}
    for line in lines:
        if line["quantity"] < 1:
            raise ValueError("Quantities must be at least 1")
        variant_id = str(line["variant_id"]).strip()
        if not variant_id:
            raise ValueError("Every line needs a variant_id from Zepto")
        product = linked.get(variant_id)
        wanted[variant_id] = {
            "quantity": int(line["quantity"]),
            "item_id": product.item_id if product else None,
            "pack_amount": product.pack_amount if product else None,
            "group": None,
        }
    return wanted


# --------------------------------------------------
# 3. READ WHAT ZEPTO SAYS
# --------------------------------------------------


def product_facts(data):
    # get_product_details: the store's id, name, price and stock for one product
    if not isinstance(data, dict):
        return None
    store_product_id = data.get("storeProductId")
    if not store_product_id:
        return None
    limit = data.get("maxAllowedQuantity")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        limit = None
    return {
        "store_product_id": str(store_product_id),
        "name": str(data.get("name") or ""),
        "size": data.get("packSize") if isinstance(data.get("packSize"), str) else None,
        "price_paise": paise(data.get("sellingPrice")),
        "mrp_paise": paise(data.get("mrp")),
        "in_stock": data.get("isInStock") is True,
        "limit": limit,
    }


def cart_items(data):
    # view_cart: {"items": [{"productVariantId", "storeProductId", "quantity", ...}], ...}
    # -> {variant id: quantity}. A cart we cannot read is refused, never guessed.
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        raise ZeptoToolError("Could not read Zepto's cart")
    items = {}
    for line in data["items"]:
        if not isinstance(line, dict) or not line.get("productVariantId"):
            raise ZeptoToolError("Could not read a line of Zepto's cart")
        quantity = line.get("quantity")
        if isinstance(quantity, bool) or not isinstance(quantity, int | float):
            raise ZeptoToolError("Could not read a quantity in Zepto's cart")
        items[str(line["productVariantId"])] = int(quantity)
    return items


def fingerprint(items, address_id):
    # Products, quantities and address, as one hash
    payload = {"address": address_id, "items": sorted(items.items())}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


async def live_cart(zepto):
    return cart_items((await zepto.call("view_cart", {}))["data"])


async def check_live_cart(session, zepto, order):
    # The live cart must still be the one the household reviewed; else the order is done
    if fingerprint(await live_cart(zepto), order.address_id) != order.fingerprint:
        order.status = CheckoutStatus.SUPERSEDED
        order.message = "The cart changed after it was reviewed"
        session.commit()
        raise ConflictError("The Zepto cart changed since it was shown; review it again")


# --------------------------------------------------
# 4. BUILD THE CART AND THE REVIEW
# --------------------------------------------------


async def build_cart(session, gateway, household_id, now, today, lines=None, cover_days=None):
    # Fill the Zepto cart (from the plan and the added picks unless lines are given) and
    # return the review. Nothing is ordered.
    require_store(session, household_id, "zepto")
    account = get_account(session, household_id)
    address_id = require_address(account)
    refuse_if_unsettled(session, household_id)

    not_linked = []
    added = []  # Zepto picks the household added to the list
    if lines is None:
        added = waiting_picks(session, household_id, "zepto")
        try:
            wanted, not_linked = plan_lines(session, household_id, today, cover_days)
        except NotReadyError:
            if not added:
                raise
            wanted = {}  # no plan yet: the cart is just what they added
        add_picks(wanted, added)
    else:
        wanted = given_lines(session, household_id, lines)

    review = {
        "order_id": None,  # stays None when there was nothing to put in the cart
        "address_label": account.address_label,
        "lines": [],
        "items_paise": None,
        "warnings": [],
        "not_linked": not_linked,
    }
    if not wanted:
        return review

    warnings = []
    facts = {}
    to_send = []
    async with shop(session, gateway, household_id, now) as zepto:
        for variant_id, line in wanted.items():
            answer = await zepto.call("get_product_details", {"product_variant_id": variant_id})
            fact = product_facts(answer["data"])
            if fact is None:
                warnings.append(f"Not sold at this store now: product {variant_id}")
                continue
            if not fact["in_stock"]:
                warnings.append(f"Out of stock, left out: {fact['name']}")
                continue
            quantity = line["quantity"]
            if fact["limit"] is not None and quantity > fact["limit"]:
                warnings.append(f"{fact['name']}: {fact['limit']} instead of {quantity}")
                quantity = fact["limit"]
            facts[variant_id] = fact
            to_send.append(
                {
                    "productVariantId": variant_id,
                    "storeProductId": fact["store_product_id"],
                    "quantity": quantity,
                    "name": fact["name"],
                }
            )
        if not to_send:
            review["warnings"] = warnings
            return review

        await zepto.call(
            "update_cart",
            {"deviceId": account.device_id, "cartItems": to_send, "replaceCart": True},
        )
        live = await live_cart(zepto)

    reviewed = []
    for variant_id, quantity in live.items():
        fact = facts.get(variant_id) or {}
        planned = wanted.get(variant_id) or {}
        reviewed.append(
            {
                "variant_id": variant_id,
                "name": fact.get("name") or f"Product {variant_id}",
                "size": fact.get("size"),
                "quantity": quantity,
                "price_paise": fact.get("price_paise"),
                "mrp_paise": fact.get("mrp_paise"),
                "item_id": planned.get("item_id"),
                "pack_amount": planned.get("pack_amount"),
                "group": planned.get("group"),
            }
        )
    for sent in to_send:
        quantity = live.get(sent["productVariantId"])
        if quantity is None:
            warnings.append(f"Zepto left out: {sent['name']}")
        elif quantity != sent["quantity"]:
            warnings.append(f"{sent['name']}: {quantity} instead of {sent['quantity']}")

    if not reviewed:
        review["warnings"] = warnings + ["Zepto's cart is empty"]
        return review

    # The newest review replaces older ones that were never ordered
    session.execute(
        update(ZeptoOrder)
        .where(
            ZeptoOrder.household_id == household_id,
            ZeptoOrder.status == CheckoutStatus.REVIEWED,
        )
        .values(status=CheckoutStatus.SUPERSEDED)
    )
    prices = [line["price_paise"] for line in reviewed]
    items_paise = None
    if None not in prices:
        items_paise = sum(line["price_paise"] * line["quantity"] for line in reviewed)
    order = ZeptoOrder(
        household_id=household_id,
        status=CheckoutStatus.REVIEWED,
        address_id=address_id,
        fingerprint=fingerprint(live, address_id),
        lines=reviewed,
        items_paise=items_paise,
        created_at=now,
        updated_at=now,
    )
    session.add(order)
    session.flush()
    for pick in added:
        if pick.variant_id in live:
            # The object, not only its id: the pick's order is read in this same session
            pick.zepto_order = order  # bought once this order is placed
    session.flush()

    review["order_id"] = order.id
    review["lines"] = reviewed
    review["items_paise"] = items_paise
    review["warnings"] = warnings
    return review
