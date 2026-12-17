"""The shopping plan: stock today, usage, days left and what to order for every item."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from home_butler.core.errors import NotFoundError, NotReadyError
from home_butler.db.models import EstimateSource, Household, Item, StockEvent, StockEventKind
from home_butler.pantry.headcount import HeadcountChange, daily_headcounts
from home_butler.pantry.planner import PlanLine, days_left, plan_item
from home_butler.pantry.units import BaseUnit
from home_butler.pantry.usage import (
    HeadcountOn,
    RateChoice,
    RateSource,
    Restock,
    StockReading,
    choose_rate,
    learn_from_orders,
    learn_from_readings,
    person_days,
)

# One week of real history (the first-week photo check) replaces any starting estimate.
# A tuning choice, not a fact about food: change it if plans look off.
MIN_HISTORY_DAYS = 7

# Rates that come from setup rather than from watching the household's real usage.
STARTING_SOURCES = frozenset({RateSource.HOUSEHOLD, RateSource.ESTIMATE})


@dataclass(frozen=True)
class ItemStatus:
    item_id: int
    name: str
    category: str | None
    unit: BaseUnit
    per_person: bool
    stock: float | None
    rate: RateChoice | None
    days_left: float | None
    cover_days: int  # days this order covers for the item (shorter when it spoils sooner)
    line: PlanLine | None
    awaiting_confirmation: bool
    estimate_basis: str | None
    check_due: bool  # still running on a starting estimate after a week: ask for a photo

    @property
    def needs_info(self) -> bool:
        """True when we cannot plan this item and have nothing to ask the household to confirm."""
        return self.line is None and not self.awaiting_confirmation


def users_on(item: Item, headcount_on: HeadcountOn) -> HeadcountOn:
    """Who a rate is shared by each day: the people at home, or the household as one."""
    if item.per_person:
        return headcount_on
    return lambda day: 1 if headcount_on(day) > 0 else 0


def estimate_stock(
    events: Sequence[StockEvent],
    rate: float | None,
    users: HeadcountOn,
    today: date,
) -> float | None:
    """What is probably at home today.

    Starts from the latest reading (or, with no readings, the latest purchase, since people
    re-buy when running low), adds purchases after it, and takes off what has been used
    since then. None if we have never heard about the item.
    """
    ordered = sorted(events, key=lambda e: (e.day, e.id))
    readings = [e for e in ordered if e.kind is StockEventKind.READING]
    anchor = readings[-1] if readings else (ordered[-1] if ordered else None)
    if anchor is None:
        return None
    after = ordered[ordered.index(anchor) + 1 :]
    stock = anchor.amount + sum(e.amount for e in after if e.kind is StockEventKind.RESTOCK)
    if rate is not None and today > anchor.day:
        stock -= rate * person_days(anchor.day, today, users)
    return max(0.0, stock)


def item_rate(item: Item, users: HeadcountOn, min_history_days: int) -> RateChoice | None:
    events = item.stock_events
    readings = [StockReading(e.day, e.amount) for e in events if e.kind is StockEventKind.READING]
    restocks = [Restock(e.day, e.amount) for e in events if e.kind is StockEventKind.RESTOCK]
    own = item.estimate_source is EstimateSource.HOUSEHOLD
    return choose_rate(
        learn_from_readings(readings, restocks, users),
        learn_from_orders(restocks, users),
        item.estimated_rate if own else None,
        item.estimated_rate if not own and item.estimate_confirmed else None,
        min_history_days,
    )


def check_due(item: Item, rate: RateChoice | None, today: date, min_history_days: int) -> bool:
    """A week after a starting estimate, ask for one photo unless one already came in."""
    if rate is None or rate.source not in STARTING_SOURCES or item.estimate_set_on is None:
        return False
    due_from = item.estimate_set_on + timedelta(days=min_history_days)
    if today < due_from:
        return False
    return not any(
        e.kind is StockEventKind.READING and e.day >= due_from for e in item.stock_events
    )


def _cover_days(household: Household, cover_days: int | None) -> int:
    if cover_days is not None:
        return cover_days
    if household.order_every_days is None:
        raise NotReadyError("Set how often the household orders before planning")
    return household.order_every_days + household.buffer_days


def build_plan(
    session: Session,
    household_id: int,
    today: date,
    cover_days: int | None = None,
    min_history_days: int = MIN_HISTORY_DAYS,
) -> list[ItemStatus]:
    """Status and order suggestion for every item of a household.

    The order must last `cover_days` from today; by default the household's own schedule
    (how often it orders plus buffer days). Perishables are capped at their shelf life.
    """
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
    cover = _cover_days(household, cover_days)

    changes = [HeadcountChange(r.start, r.end, r.delta) for r in household.headcount_changes]

    def headcount_on(day: date) -> int:
        return daily_headcounts(day, 1, residents, changes)[0]

    statuses: list[ItemStatus] = []
    for item in sorted(household.items, key=lambda i: ((i.category or ""), i.name_key)):
        users = users_on(item, headcount_on)
        rate = item_rate(item, users, min_history_days)
        awaiting = rate is None and item.estimated_rate is not None and not item.estimate_confirmed
        per_day = rate.rate_per_person_day if rate else None
        stock = estimate_stock(item.stock_events, per_day, users, today)
        # An item never seen at home but with a starting rate begins from nothing.
        if stock is None and rate is not None and rate.source in STARTING_SOURCES:
            stock = 0.0

        item_window = [users(today + timedelta(days=i)) for i in range(cover)]
        if item.shelf_life_days is not None:
            item_window = item_window[: item.shelf_life_days]

        line: PlanLine | None = None
        left: float | None = None
        if stock is not None and per_day is not None:
            line = plan_item(stock, per_day, item_window, item.pack_size)
            left = days_left(stock, per_day, residents if item.per_person else 1)
        statuses.append(
            ItemStatus(
                item_id=item.id,
                name=item.name,
                category=item.category,
                unit=item.unit,
                per_person=item.per_person,
                stock=stock,
                rate=rate,
                days_left=left,
                cover_days=len(item_window),
                line=line,
                awaiting_confirmation=awaiting,
                estimate_basis=item.estimate_basis,
                check_due=check_due(item, rate, today, min_history_days),
            )
        )
    return statuses
