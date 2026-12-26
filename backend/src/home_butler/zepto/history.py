from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from home_butler.core.text import name_key
from home_butler.db.models import Purchase, PurchaseLine, PurchaseSource, ZeptoProduct
from home_butler.households.service import get_household
from home_butler.spending.service import record_purchase
from home_butler.swiggy.history import order_moment
from home_butler.zepto.accounts import connection

# Past Zepto orders into spending and the pantry (read-only calls).
# list_order_history gives 8 orders a page, newest first, with no dates; get_order_detail
# gives the date and the lines with Zepto's own prices (paise) and the packs delivered.
# Lines for linked products restock their items; the rest wait until a product is linked
# (by name: order lines use the same names as Zepto's past-order products).

MAX_PAGES = 10  # 80 orders back at most
MAX_DETAILS = 20  # new orders read in one run; the rest come with the next run
DELIVERED = "DELIVERED"
STORE = "Zepto"


# --------------------------------------------------
# 1. READ ZEPTO'S ANSWERS
# --------------------------------------------------


def money(value):
    # Zepto's paise, or None when it is not a whole, non-negative number
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def listed_orders(data):
    # list_order_history -> [{"id", "status"}]
    orders = []
    listed = data.get("orders") if isinstance(data, dict) else None
    for order in listed or []:
        if isinstance(order, dict) and order.get("id"):
            orders.append(
                {"id": str(order["id"]), "status": str(order.get("formattedStatus") or "")}
            )
    return orders


def order_lines(detail, find_product):
    # The delivered lines of get_order_detail: description, packs, price, and the item when
    # the product is linked. find_product(name) gives the household's ZeptoProduct or None.
    lines = []
    unlinked = set()
    for shipment in detail.get("shipments") or []:
        if not isinstance(shipment, dict):
            continue
        for product in shipment.get("products") or []:
            if not isinstance(product, dict):
                continue
            name = " ".join(str(product.get("productName") or "").split())[:200]
            packs = product.get("quantityFulfilled")
            if not name or isinstance(packs, bool) or not isinstance(packs, int) or packs < 1:
                continue  # not delivered (or unreadable): not bought
            price = money(product.get("totalFinalSellingPrice"))
            refund = money(product.get("totalRefundAmount")) or 0
            if price is not None:
                price = max(price - refund, 0)

            linked = find_product(name)
            if linked is None:
                unlinked.add(name)
            lines.append(
                {
                    "description": name,
                    "price_paise": price,
                    "item_id": linked.item_id if linked else None,
                    "amount": packs * linked.pack_amount if linked else None,
                    "unit": linked.item.unit.value if linked else None,
                    "packs": float(packs),
                }
            )
    return lines, unlinked


def line_refunds(detail):
    refunds = 0
    for shipment in detail.get("shipments") or []:
        for product in (shipment.get("products") if isinstance(shipment, dict) else None) or []:
            if isinstance(product, dict):
                refunds += money(product.get("totalRefundAmount")) or 0
    return refunds


def paid(detail):
    # What was paid: the grand total less refunds; None when unreadable. A pack not
    # delivered can be refunded on its line while the order's own refund stays 0 (seen
    # 2026-12-26), so the larger of the two counts, never both.
    total = money(detail.get("grandTotalAmount"))
    if total is None:
        return None
    refund = max(money(detail.get("totalRefundAmount")) or 0, line_refunds(detail))
    return max(total - refund, 0)


# --------------------------------------------------
# 2. IMPORT THEM INTO SPENDING
# --------------------------------------------------


def known_orders(session, household_id):
    return set(
        session.scalars(
            select(Purchase.external_id).where(
                Purchase.household_id == household_id, Purchase.source == PurchaseSource.ZEPTO
            )
        )
    )


def product_finder(session, household_id):
    products = {
        p.name_key: p
        for p in session.scalars(
            select(ZeptoProduct).where(ZeptoProduct.household_id == household_id)
        )
    }
    return lambda name: products.get(name_key(name))


async def import_orders(session, gateway, household_id, now, max_details=MAX_DETAILS):
    household = get_household(session, household_id)
    known = known_orders(session, household_id)
    find_product = product_finder(session, household_id)
    summary = {
        "imported": 0,
        "already_recorded": 0,
        "not_delivered": 0,  # cancelled or still on the way: not bought (yet)
        "refunded": 0,
        "unreadable": 0,
        "more_waiting": 0,  # new delivered orders left for the next run
        "unlinked_names": set(),
    }

    async with connection(session, gateway, household_id, now) as zepto:
        new = []
        for page in range(1, MAX_PAGES + 1):
            data = (await zepto.call("list_order_history", {"pageNumber": page}))["data"]
            orders = listed_orders(data)
            if not orders:
                break
            fresh = [o for o in orders if o["id"] not in known]
            summary["already_recorded"] += len(orders) - len(fresh)
            new += fresh
            if not fresh:
                break  # a page we have seen whole: the older ones are in too

        # Oldest first: what a run leaves waiting is then always newer than every order
        # recorded, so the next run finds it before it reaches a page seen whole.
        for order in reversed(new):
            if order["status"].upper() != DELIVERED:
                summary["not_delivered"] += 1
                continue
            if summary["imported"] + summary["refunded"] + summary["unreadable"] >= max_details:
                summary["more_waiting"] += 1
                continue
            detail = (await zepto.call("get_order_detail", {"orderId": order["id"]}))["data"]
            if not isinstance(detail, dict):
                summary["unreadable"] += 1
                continue
            moment = order_moment(detail.get("placedTime"), household.timezone)
            total = paid(detail)
            if moment is None or total is None:
                summary["unreadable"] += 1
                continue
            if total == 0:
                summary["refunded"] += 1
                continue

            lines, unlinked = order_lines(detail, find_product)
            record_purchase(
                session,
                household_id,
                source=PurchaseSource.ZEPTO,
                bought_on=moment.astimezone(ZoneInfo(household.timezone)).date(),
                total_paise=total,
                lines=lines,
                store=STORE,
                external_id=order["id"],
            )
            known.add(order["id"])
            summary["imported"] += 1
            summary["unlinked_names"] |= unlinked
    return summary


def summary_out(summary):
    # For the API, the web app and the assistant
    out = {k: v for k, v in summary.items() if k != "unlinked_names"}
    out["unlinked_names"] = sorted(summary["unlinked_names"])
    return out


def imported_count(session, household_id):
    return session.scalar(
        select(func.count(Purchase.id)).where(
            Purchase.household_id == household_id, Purchase.source == PurchaseSource.ZEPTO
        )
    )


def unlinked_names(session, household_id):
    # Zepto products bought but not linked to an item yet, most bought first
    rows = session.execute(
        select(PurchaseLine.description, func.count())
        .join(Purchase)
        .where(
            Purchase.household_id == household_id,
            Purchase.source == PurchaseSource.ZEPTO,
            PurchaseLine.item_id.is_(None),
        )
        .group_by(PurchaseLine.description)
        .order_by(func.count().desc(), PurchaseLine.description)
    )
    return [description for description, _ in rows]
