"""Purchases (Swiggy orders, shop bills) and spending by week and category."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.db.models import (
    Item,
    Purchase,
    PurchaseLine,
    PurchaseSource,
    StockEvent,
    StockEventKind,
)
from home_butler.households.service import get_household
from home_butler.pantry.items import get_household_item, in_item_unit

UNCATEGORISED = "Other"
FEES_AND_DISCOUNTS = "Fees and discounts"


@dataclass(frozen=True)
class LineInput:
    description: str
    price_paise: int | None  # None when only the purchase total is known
    item_id: int | None = None
    amount: float | None = None
    unit: str | None = None
    category: str | None = None
    packs: float | None = None  # packs bought, as the source counted them


def record_purchase(
    session: Session,
    household_id: int,
    *,
    source: PurchaseSource,
    bought_on: date,
    total_paise: int,
    lines: Sequence[LineInput] = (),
    store: str | None = None,
    external_id: str | None = None,
) -> Purchase:
    """Save an order or bill. Lines for pantry items with a known amount also restock them."""
    get_household(session, household_id)
    if total_paise < 0 or any(
        line.price_paise is not None and line.price_paise < 0 for line in lines
    ):
        raise ValueError("Prices cannot be negative")
    if external_id is not None and session.scalar(
        select(Purchase.id).where(
            Purchase.household_id == household_id,
            Purchase.source == source,
            Purchase.external_id == external_id,
        )
    ):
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
        item: Item | None = None
        amount: float | None = None
        if given.item_id is not None:
            item = get_household_item(session, household_id, given.item_id)
        if given.amount is not None:
            if item is None or given.unit is None:
                raise ValueError("An amount needs both an item and a unit")
            amount = in_item_unit(item, given.amount, given.unit).amount
        line = PurchaseLine(
            item_id=item.id if item else None,
            description=given.description.strip(),
            category=given.category or (item.category if item else None),
            amount=amount,
            packs=given.packs,
            price_paise=given.price_paise,
        )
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


def get_purchase(session: Session, purchase_id: int) -> Purchase:
    purchase = session.get(Purchase, purchase_id)
    if purchase is None:
        raise NotFoundError(f"Purchase {purchase_id} not found")
    return purchase


def list_purchases(
    session: Session, household_id: int, start: date | None = None, end: date | None = None
) -> list[Purchase]:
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


def delete_purchase(session: Session, purchase_id: int) -> None:
    """Remove a wrong purchase together with the restocks it made."""
    purchase = get_purchase(session, purchase_id)
    touched = {event.item for line in purchase.lines for event in line.stock_events}
    session.delete(purchase)
    session.flush()
    for item in touched:
        session.expire(item, ["stock_events"])


@dataclass
class WeekSpend:
    week_start: date  # Monday
    total_paise: int = 0
    by_category: dict[str, int] = field(default_factory=dict)
    budget_paise: int | None = None

    @property
    def over_budget(self) -> bool:
        return self.budget_paise is not None and self.total_paise > self.budget_paise


def week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _split_by_category(purchase: Purchase) -> dict[str, int]:
    split: dict[str, int] = defaultdict(int)
    priced = [line for line in purchase.lines if line.price_paise is not None]
    for line in priced:
        assert line.price_paise is not None
        split[line.category or UNCATEGORISED] += line.price_paise
    # Delivery fees and discounts, plus lines the source gave no price for.
    rest = purchase.total_paise - sum(line.price_paise or 0 for line in priced)
    if rest:
        all_priced = purchase.lines and len(priced) == len(purchase.lines)
        split[FEES_AND_DISCOUNTS if all_priced else UNCATEGORISED] += rest
    return split


def weekly_spending(
    session: Session, household_id: int, *, today: date, weeks: int
) -> list[WeekSpend]:
    """Spending per week (Monday to Sunday), newest first, for the last `weeks` weeks."""
    household = get_household(session, household_id)
    if weeks < 1:
        raise ValueError("weeks must be at least 1")
    first = week_start(today) - timedelta(weeks=weeks - 1)
    report = {
        first + timedelta(weeks=i): WeekSpend(
            first + timedelta(weeks=i), budget_paise=household.weekly_budget_paise
        )
        for i in range(weeks)
    }
    for purchase in list_purchases(session, household_id, start=first, end=today):
        week = report[week_start(purchase.bought_on)]
        week.total_paise += purchase.total_paise
        for category, paise in _split_by_category(purchase).items():
            week.by_category[category] = week.by_category.get(category, 0) + paise
    return sorted(report.values(), key=lambda w: w.week_start, reverse=True)
