from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from home_butler.core.errors import NotFoundError, NotReadyError
from home_butler.db.models import EstimateSource, Household, Item, StockEventKind
from home_butler.pantry.headcount import daily_headcounts
from home_butler.pantry.planner import days_left, plan_item
from home_butler.pantry.usage import (
    RateSource,
    choose_rate,
    learn_from_orders,
    learn_from_readings,
    person_days,
)

# One week of real history (the first-week photo check) replaces any starting estimate.
# A tuning choice, not a fact about food: change it if plans look off.
MIN_HISTORY_DAYS = 7

# Rates that come from setup rather than from watching the household's real usage
STARTING_SOURCES = {RateSource.HOUSEHOLD, RateSource.ESTIMATE}


# --------------------------------------------------
# 1. WHO USES AN ITEM EACH DAY
# --------------------------------------------------


def users_on(item, headcount_on):
    # The people at home, or the household as one (1 if anyone is home)
    if item.per_person:
        return headcount_on

    def household_on(day):
        if headcount_on(day) > 0:
            return 1
        return 0

    return household_on


# --------------------------------------------------
# 2. STOCK AT HOME TODAY
# --------------------------------------------------


def estimate_stock(events, rate, users, today):
    # Start from the latest reading (or the latest purchase if there are no readings,
    # since people re-buy when running low), add purchases after it, take off dishes
    # cooked from it and what was used since then. None if we have never heard how much
    # there is (a cooked dish alone does not say).
    ordered = sorted(events, key=lambda e: (e.day, e.id))
    readings = [e for e in ordered if e.kind is StockEventKind.READING]
    restocks = [e for e in ordered if e.kind is StockEventKind.RESTOCK]
    if readings:
        anchor = readings[-1]
    elif restocks:
        anchor = restocks[-1]
    else:
        return None

    stock = anchor.amount
    for e in ordered[ordered.index(anchor) + 1 :]:
        if e.kind is StockEventKind.RESTOCK:
            stock += e.amount
        elif e.kind is StockEventKind.COOKED:
            stock -= e.amount

    if rate is not None and today > anchor.day:
        stock -= rate * person_days(anchor.day, today, users)

    return max(0.0, stock)


# --------------------------------------------------
# 3. USAGE RATE FOR ONE ITEM
# --------------------------------------------------


def item_rate(item, users):
    readings = []
    restocks = []
    cooked = []  # dishes from the food plan: not everyday use, so not learned from
    for e in item.stock_events:
        if e.kind is StockEventKind.READING:
            readings.append({"day": e.day, "amount": e.amount})
        elif e.kind is StockEventKind.RESTOCK:
            restocks.append({"day": e.day, "amount": e.amount})
        elif e.kind is StockEventKind.COOKED:
            cooked.append({"day": e.day, "amount": e.amount})

    household_rate = None
    confirmed_estimate = None
    if item.estimate_source is EstimateSource.HOUSEHOLD:
        household_rate = item.estimated_rate
    elif item.estimate_confirmed:
        confirmed_estimate = item.estimated_rate

    return choose_rate(
        learn_from_readings(readings, restocks, users, cooked),
        learn_from_orders(restocks, users, cooked),
        household_rate,
        confirmed_estimate,
        MIN_HISTORY_DAYS,
    )


def check_due(item, rate, today):
    # A week after a starting estimate, ask for one photo unless one already came in
    if rate is None or rate["source"] not in STARTING_SOURCES or item.estimate_set_on is None:
        return False

    due_from = item.estimate_set_on + timedelta(days=MIN_HISTORY_DAYS)
    if today < due_from:
        return False

    for e in item.stock_events:
        if e.kind is StockEventKind.READING and e.day >= due_from:
            return False
    return True


# --------------------------------------------------
# 4. BUILD THE SHOPPING PLAN
# --------------------------------------------------


def build_plan(session, household_id, today, cover_days=None):
    # Status and order suggestion (a dict) for every item of the household.
    # The order must last cover_days from today; by default the household's own schedule
    # (how often it orders plus buffer days). Perishables are capped at their shelf life.
    household = session.scalar(
        select(Household)
        .where(Household.id == household_id)
        .options(
            selectinload(Household.members),
            selectinload(Household.headcount_changes),
            selectinload(Household.items).selectinload(Item.stock_events),
        )
    )
    if household is None:
        raise NotFoundError(f"Household {household_id} not found")

    residents = len(household.members)
    if residents == 0:
        raise NotReadyError("Add the people who live here before planning")

    if cover_days is None:
        if household.order_every_days is None:
            raise NotReadyError("Set how often the household orders before planning")
        cover_days = household.order_every_days + household.buffer_days

    changes = []
    for row in household.headcount_changes:
        changes.append({"start": row.start, "end": row.end, "delta": row.delta})

    def headcount_on(day):
        return daily_headcounts(day, 1, residents, changes)[0]

    statuses = []
    for item in sorted(household.items, key=lambda i: (i.category or "", i.name_key)):
        users = users_on(item, headcount_on)
        rate = item_rate(item, users)
        awaiting = rate is None and item.estimated_rate is not None and not item.estimate_confirmed

        per_day = None
        if rate is not None:
            per_day = rate["rate_per_person_day"]

        stock = estimate_stock(item.stock_events, per_day, users, today)
        # An item never seen at home but with a starting rate begins from nothing
        if stock is None and rate is not None and rate["source"] in STARTING_SOURCES:
            stock = 0.0

        # People using the item on each day this order has to cover
        window = []
        for i in range(cover_days):
            window.append(users(today + timedelta(days=i)))
        if item.shelf_life_days is not None:
            window = window[: item.shelf_life_days]

        line = None
        left = None
        if stock is not None and per_day is not None:
            line = plan_item(stock, per_day, window, item.pack_size)
            if item.per_person:
                left = days_left(stock, per_day, residents)
            else:
                left = days_left(stock, per_day, 1)

        statuses.append(
            {
                "item_id": item.id,
                "name": item.name,
                "category": item.category,
                "unit": item.unit,
                "per_person": item.per_person,
                "stock": stock,
                "rate": rate,
                "days_left": left,
                "cover_days": len(window),  # shorter when the item spoils sooner
                "line": line,
                "awaiting_confirmation": awaiting,
                "estimate_basis": item.estimate_basis,
                # Still on a starting estimate after a week: ask for a photo
                "check_due": check_due(item, rate, today),
                # Cannot plan it and there is nothing to confirm either
                "needs_info": line is None and not awaiting,
            }
        )

    return statuses
