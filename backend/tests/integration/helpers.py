from datetime import date

from home_butler.db.models import StockEventKind
from home_butler.households import service as households
from home_butler.pantry import estimates, items

# Test data: a fixed "today" for every test
TODAY = date(2026, 12, 15)
READING = StockEventKind.READING
RESTOCK = StockEventKind.RESTOCK


def stock(session, item_id, kind, day, amount, unit="kg"):
    items.record_stock(session, item_id, kind=kind, day=day, amount=amount, unit=unit)


def estimate(session, item_id, monthly, unit):
    estimates.set_estimate(
        session, item_id, monthly_amount=monthly, unit=unit, basis="test estimate", on=TODAY
    )


def pack_answer(session, item_id, pack_amount, unit, lasts_days):
    estimates.apply_pack_answer(session, item_id, pack_amount, unit, lasts_days, on=TODAY)


def make_household(session, people, order_every_days=7):
    household = households.create_household(session, "Test home")
    households.update_household(session, household.id, order_every_days=order_every_days)
    for i in range(people):
        households.add_member(session, household.id, f"Person {i + 1}")
    return household.id
