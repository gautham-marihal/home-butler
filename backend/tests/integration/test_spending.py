from datetime import date

import pytest

from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.db.models import PurchaseSource
from home_butler.households import service as households
from home_butler.pantry import items
from home_butler.pantry.plan import build_plan
from home_butler.pantry.usage import RateSource
from home_butler.spending import service as spending
from home_butler.spending.service import FEES_AND_DISCOUNTS, UNCATEGORISED
from tests.integration.helpers import TODAY, make_household


def line(description, price_paise, item_id=None, amount=None, unit=None, category=None):
    # One purchase line of test input
    return {
        "description": description,
        "price_paise": price_paise,
        "item_id": item_id,
        "amount": amount,
        "unit": unit,
        "category": category,
    }


def buy(session, hid, day, total, lines, external_id=None):
    purchase = spending.record_purchase(
        session,
        hid,
        source=PurchaseSource.SWIGGY,
        bought_on=day,
        total_paise=total,
        lines=lines,
        external_id=external_id,
    )
    return purchase.id


# --------------------------------------------------
# 1. PURCHASES
# --------------------------------------------------


def test_lines_for_pantry_items_restock_them(session):
    hid = make_household(session, people=2)
    atta = items.add_item(session, hid, name="Atta", unit="kg", category="Staples")
    for day in (date(2026, 11, 25), date(2026, 12, 5)):
        buy(session, hid, day, 30000, [line("Atta 5 kg", 30000, atta.id, 5, "kg")])

    [plan_line] = build_plan(session, hid, TODAY)

    assert plan_line["rate"] is not None
    assert plan_line["rate"]["source"] is RateSource.ORDERS  # learned from the orders alone
    assert plan_line["rate"]["rate_per_person_day"] == pytest.approx(250)


def test_category_comes_from_the_item(session):
    hid = make_household(session, people=1)
    atta = items.add_item(session, hid, name="Atta", unit="kg", category="Staples")
    pid = buy(session, hid, TODAY, 100, [line("Atta", 100, atta.id)])
    [saved] = spending.get_purchase(session, pid).lines
    assert saved.category == "Staples"


def test_same_swiggy_order_is_not_recorded_twice(session):
    hid = make_household(session, people=1)
    buy(session, hid, TODAY, 100, [], external_id="SW-1")
    with pytest.raises(ConflictError, match="already recorded"):
        buy(session, hid, TODAY, 100, [], external_id="SW-1")


def test_deleting_a_purchase_undoes_its_restocks(session):
    hid = make_household(session, people=1)
    rice = items.add_item(session, hid, name="Rice", unit="kg")
    pid = buy(session, hid, TODAY, 500, [line("Rice", 500, rice.id, 5, "kg")])
    assert len(items.list_stock_events(session, rice.id)) == 1

    spending.delete_purchase(session, pid)

    assert items.list_stock_events(session, rice.id) == []
    assert rice.stock_events == []
    with pytest.raises(NotFoundError):
        spending.get_purchase(session, pid)


def test_restock_from_a_purchase_is_undone_through_the_purchase(session):
    hid = make_household(session, people=1)
    rice = items.add_item(session, hid, name="Rice", unit="kg")
    buy(session, hid, TODAY, 500, [line("Rice", 500, rice.id, 5, "kg")])
    [event] = items.list_stock_events(session, rice.id)
    with pytest.raises(ConflictError, match="delete the purchase"):
        items.delete_stock_event(session, event.id)


def test_deleting_an_item_keeps_the_money_spent(session):
    hid = make_household(session, people=1)
    rice = items.add_item(session, hid, name="Rice", unit="kg")
    pid = buy(session, hid, TODAY, 500, [line("Rice", 500, rice.id, 5, "kg")])

    items.delete_item(session, rice.id)
    session.expire_all()

    [saved] = spending.get_purchase(session, pid).lines
    assert (saved.item_id, saved.price_paise) == (None, 500)


@pytest.mark.parametrize(
    ("lines", "message"),
    [
        ([line("Rice", -1)], "negative"),
        ([line("Rice", 100, amount=1)], "item and a unit"),
    ],
)
def test_bad_lines_are_refused(session, lines, message):
    hid = make_household(session, people=1)
    with pytest.raises(ValueError, match=message):
        buy(session, hid, TODAY, 100, lines)


# --------------------------------------------------
# 2. WEEKLY SPENDING
# --------------------------------------------------


def test_weeks_categories_fees_and_budget(session):
    hid = make_household(session, people=1)
    households.update_household(session, hid, weekly_budget_paise=100000)
    atta = items.add_item(session, hid, name="Atta", unit="kg", category="Staples")
    # Week of Mon Dec 14
    buy(
        session,
        hid,
        date(2026, 12, 14),
        85000,
        [line("Atta", 30000, atta.id), line("Chips", 5000, category="Snacks")],
    )
    buy(session, hid, TODAY, 70000, [line("Paneer", 70000, category="Dairy")])
    # Week of Mon Dec 7, no line detail
    buy(session, hid, date(2026, 12, 9), 20000, [])

    this_week, last_week = spending.weekly_spending(session, hid, today=TODAY, weeks=2)

    assert this_week["week_start"] == date(2026, 12, 14)
    assert this_week["total_paise"] == 155000
    assert this_week["by_category"] == {
        "Staples": 30000,
        "Snacks": 5000,
        "Dairy": 70000,
        FEES_AND_DISCOUNTS: 50000,  # 85000 paid vs 35000 in lines
    }
    assert this_week["over_budget"]
    assert last_week["by_category"] == {UNCATEGORISED: 20000}
    assert not last_week["over_budget"]


def test_empty_weeks_are_listed(session):
    hid = make_household(session, people=1)
    weeks = spending.weekly_spending(session, hid, today=TODAY, weeks=3)
    assert [w["total_paise"] for w in weeks] == [0, 0, 0]
    assert weeks[-1]["week_start"] == date(2026, 11, 30)


def test_needs_at_least_one_week(session):
    hid = make_household(session, people=1)
    with pytest.raises(ValueError):
        spending.weekly_spending(session, hid, today=TODAY, weeks=0)
