from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.core.text import name_key
from home_butler.db.models import Purchase, PurchaseLine, StockEvent, StockEventKind
from home_butler.households.service import get_household
from home_butler.pantry.items import get_household_item, in_item_unit

UNCATEGORISED = "Other"
FEES_AND_DISCOUNTS = "Fees and discounts"


# --------------------------------------------------
# 1. RECORD A PURCHASE (STORE ORDER OR SHOP BILL)
# --------------------------------------------------


def record_purchase(
    session,
    household_id,
    source,
    bought_on,
    total_paise,
    lines=(),
    store=None,
    external_id=None,
):
    # Each line is a dict: "description" and "price_paise" (None when only the total is
    # known), and optionally "item_id", "amount", "unit", "category" and "packs".
    # Lines for pantry items with a known amount also restock them.
    get_household(session, household_id)

    if total_paise < 0:
        raise ValueError("Prices cannot be negative")
    for given in lines:
        if given["price_paise"] is not None and given["price_paise"] < 0:
            raise ValueError("Prices cannot be negative")

    # The same order must not be recorded twice
    if external_id is not None:
        already = session.scalar(
            select(Purchase.id).where(
                Purchase.household_id == household_id,
                Purchase.source == source,
                Purchase.external_id == external_id,
            )
        )
        if already:
            raise ConflictError(f"{source} order {external_id} is already recorded")

    purchase = Purchase(
        household_id=household_id,
        source=source,
        external_id=external_id,
        store=store,
        bought_on=bought_on,
        total_paise=total_paise,
    )

    for given in lines:
        item = None
        amount = None

        if given.get("item_id") is not None:
            item = get_household_item(session, household_id, given["item_id"])

        if given.get("amount") is not None:
            if item is None or given.get("unit") is None:
                raise ValueError("An amount needs both an item and a unit")
            amount = in_item_unit(item, given["amount"], given["unit"])["amount"]

        category = given.get("category")
        if not category:
            category = item.category if item else None

        line = PurchaseLine(
            item_id=item.id if item else None,
            description=given["description"].strip(),
            category=category,
            amount=amount,
            packs=given.get("packs"),
            price_paise=given["price_paise"],
        )

        # Restock the pantry item
        if item is not None and amount is not None:
            line.stock_events.append(
                StockEvent(
                    item=item,
                    kind=StockEventKind.RESTOCK,
                    day=bought_on,
                    amount=amount,
                    source=source.value,
                )
            )

        purchase.lines.append(line)

    session.add(purchase)
    session.flush()
    return purchase


def restock_past_lines(session, household_id, source, key, item, pack_amount):
    # A store product just linked to an item: its lines from that store's past orders (by
    # the product's name key, with a pack count) now count for the item and restock it,
    # so usage learns from them. Returns how many lines.
    lines = session.scalars(
        select(PurchaseLine)
        .join(Purchase)
        .where(
            Purchase.household_id == household_id,
            Purchase.source == source,
            PurchaseLine.item_id.is_(None),
            PurchaseLine.packs.is_not(None),
        )
    )

    count = 0
    for line in lines:
        if name_key(line.description) != key or line.packs is None:
            continue
        amount = line.packs * pack_amount
        line.item_id = item.id
        line.category = line.category or item.category
        line.amount = amount
        line.stock_events.append(
            StockEvent(
                item=item,
                kind=StockEventKind.RESTOCK,
                day=line.purchase.bought_on,
                amount=amount,
                source=source.value,
            )
        )
        count += 1

    session.flush()
    return count


# --------------------------------------------------
# 2. READ AND DELETE PURCHASES
# --------------------------------------------------


def get_purchase(session, purchase_id):
    purchase = session.get(Purchase, purchase_id)
    if purchase is None:
        raise NotFoundError(f"Purchase {purchase_id} not found")
    return purchase


def list_purchases(session, household_id, start=None, end=None):
    get_household(session, household_id)
    query = (
        select(Purchase)
        .where(Purchase.household_id == household_id)
        .options(selectinload(Purchase.lines))
        .order_by(Purchase.bought_on.desc(), Purchase.id.desc())
    )
    if start is not None:
        query = query.where(Purchase.bought_on >= start)
    if end is not None:
        query = query.where(Purchase.bought_on <= end)
    return list(session.scalars(query))


def delete_purchase(session, purchase_id):
    # Remove a wrong purchase together with the restocks it made
    purchase = get_purchase(session, purchase_id)

    touched = set()
    for line in purchase.lines:
        for event in line.stock_events:
            touched.add(event.item)

    session.delete(purchase)
    session.flush()

    for item in touched:
        session.expire(item, ["stock_events"])


# --------------------------------------------------
# 3. SPENDING BY WEEK AND CATEGORY
# --------------------------------------------------


def week_start(day):
    # The Monday of that week
    return day - timedelta(days=day.weekday())


def split_by_category(purchase):
    split = {}
    priced_total = 0
    priced_count = 0

    for line in purchase.lines:
        if line.price_paise is None:
            continue
        category = line.category or UNCATEGORISED
        split[category] = split.get(category, 0) + line.price_paise
        priced_total += line.price_paise
        priced_count += 1

    # Delivery fees and discounts, plus lines the source gave no price for
    rest = purchase.total_paise - priced_total
    if rest:
        if purchase.lines and priced_count == len(purchase.lines):
            category = FEES_AND_DISCOUNTS
        else:
            category = UNCATEGORISED
        split[category] = split.get(category, 0) + rest

    return split


def weekly_spending(session, household_id, today, weeks):
    # Spending per week (Monday to Sunday), newest first, for the last `weeks` weeks
    household = get_household(session, household_id)
    if weeks < 1:
        raise ValueError("weeks must be at least 1")

    first = week_start(today) - timedelta(weeks=weeks - 1)

    report = {}
    for i in range(weeks):
        start = first + timedelta(weeks=i)
        report[start] = {
            "week_start": start,
            "total_paise": 0,
            "by_category": {},
            "budget_paise": household.weekly_budget_paise,
        }

    for purchase in list_purchases(session, household_id, start=first, end=today):
        week = report[week_start(purchase.bought_on)]
        week["total_paise"] += purchase.total_paise
        for category, paise in split_by_category(purchase).items():
            week["by_category"][category] = week["by_category"].get(category, 0) + paise

    for week in report.values():
        budget = week["budget_paise"]
        week["over_budget"] = budget is not None and week["total_paise"] > budget

    return sorted(report.values(), key=lambda w: w["week_start"], reverse=True)
