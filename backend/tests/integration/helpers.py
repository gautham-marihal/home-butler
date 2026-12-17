from datetime import date

from sqlalchemy.orm import Session

from home_butler.db.models import StockEventKind
from home_butler.households import service as households
from home_butler.pantry import estimates, items

TODAY = date(2026, 12, 15)
READING = StockEventKind.READING
RESTOCK = StockEventKind.RESTOCK


def stock(
    session: Session,
    item_id: int,
    kind: StockEventKind,
    day: date,
    amount: float,
    *,
    unit: str = "kg",
) -> None:
    items.record_stock(session, item_id, kind=kind, day=day, amount=amount, unit=unit)


def estimate(session: Session, item_id: int, monthly: float, unit: str) -> None:
    estimates.set_estimate(
        session, item_id, monthly_amount=monthly, unit=unit, basis="test estimate", on=TODAY
    )


def make_household(session: Session, people: int, *, order_every_days: int | None = 7) -> int:
    household = households.create_household(session, "Test home")
    households.update_household(session, household.id, order_every_days=order_every_days)
    for i in range(people):
        households.add_member(session, household.id, f"Person {i + 1}")
    return household.id
