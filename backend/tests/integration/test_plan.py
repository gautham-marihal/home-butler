from datetime import date

import pytest

from home_butler.core.errors import NotFoundError, NotReadyError
from home_butler.households import service as households
from home_butler.pantry import estimates, items
from home_butler.pantry.plan import build_plan
from home_butler.pantry.usage import DAYS_PER_MONTH, RateSource
from tests.integration.helpers import (
    READING,
    RESTOCK,
    TODAY,
    estimate,
    make_household,
    pack_answer,
    stock,
)

# --------------------------------------------------
# 1. LEARNING FROM ORDERS
# --------------------------------------------------


def test_plans_from_past_orders_with_no_questions(session):
    hid = make_household(session, people=2)
    atta = items.add_item(session, hid, name="Atta", unit="kg", pack_size=5)
    # 5 kg every 10 days for 2 people = 250 g per person per day
    for day in (date(2026, 11, 15), date(2026, 11, 25), date(2026, 12, 5)):
        stock(session, atta.id, RESTOCK, day, 5)

    [line] = build_plan(session, hid, TODAY)

    assert line["rate"] is not None
    assert line["rate"]["source"] is RateSource.ORDERS
    assert line["rate"]["rate_per_person_day"] == pytest.approx(250)
    # last order (5 kg) on Dec 5, then 10 days x 2 people x 250 g eaten
    assert line["stock"] == pytest.approx(0)
    assert line["line"] is not None
    assert line["line"]["packs"] == 1  # 7 days x 2 x 250 g = 3.5 kg
    assert not line["needs_info"]


# --------------------------------------------------
# 2. STOCK TODAY
# --------------------------------------------------


def test_old_reading_is_reduced_by_what_was_eaten_since(session):
    hid = make_household(session, people=2)
    rice = items.add_item(session, hid, name="Rice", unit="kg")
    stock(session, rice.id, READING, date(2026, 12, 1), 6)
    stock(session, rice.id, READING, date(2026, 12, 11), 4)  # 100 g per person per day
    stock(session, rice.id, RESTOCK, date(2026, 12, 12), 1)

    [line] = build_plan(session, hid, TODAY)

    # 4 kg + 1 kg - 4 days x 2 x 100 g
    assert line["stock"] == pytest.approx(4200)
    assert line["days_left"] == pytest.approx(21)


def test_stock_never_goes_negative(session):
    hid = make_household(session, people=2)
    rice = items.add_item(session, hid, name="Rice", unit="kg")
    stock(session, rice.id, READING, date(2026, 11, 1), 2)
    stock(session, rice.id, READING, date(2026, 11, 11), 1)

    [line] = build_plan(session, hid, TODAY)

    assert line["stock"] == 0


# --------------------------------------------------
# 3. HOW MANY DAYS THE ORDER COVERS
# --------------------------------------------------


def test_cover_uses_the_household_schedule_plus_buffer(session):
    hid = make_household(session, people=1, order_every_days=7)
    households.update_household(session, hid, buffer_days=2)
    salt = items.add_item(session, hid, name="Salt", unit="kg")
    pack_answer(session, salt.id, 1, "kg", 50)

    [line] = build_plan(session, hid, TODAY)

    assert line["cover_days"] == 9


def test_cover_needs_a_schedule_when_none_is_given(session):
    hid = make_household(session, people=1, order_every_days=None)
    with pytest.raises(NotReadyError, match="how often"):
        build_plan(session, hid, TODAY)
    assert build_plan(session, hid, TODAY, cover_days=5) == []


def test_perishables_are_capped_at_their_shelf_life(session):
    hid = make_household(session, people=2, order_every_days=14)
    milk = items.add_item(session, hid, name="Milk", unit="l", shelf_life_days=3)
    pack_answer(session, milk.id, 1, "l", 2)

    [line] = build_plan(session, hid, TODAY)

    assert line["cover_days"] == 3
    assert line["line"] is not None
    assert line["line"]["need"] == pytest.approx(1500)  # 3 days, not 14, at 1 l per 2 days


# --------------------------------------------------
# 4. HOUSEHOLD-LEVEL ITEMS (DETERGENT, DISH SOAP)
# --------------------------------------------------


def test_household_rate_does_not_scale_with_people(session):
    hid = make_household(session, people=4)
    soap = items.add_item(session, hid, name="Dish soap", unit="ml", per_person=False)
    pack_answer(session, soap.id, 500, "ml", 25)
    households.add_headcount_change(session, hid, start=TODAY, end=TODAY, delta=+3)

    [line] = build_plan(session, hid, TODAY)

    assert line["rate"] is not None
    assert line["rate"]["rate_per_person_day"] == pytest.approx(20)  # per household
    assert line["line"] is not None
    assert line["line"]["need"] == pytest.approx(140)  # 7 days x 20 ml, guests or not
    assert line["days_left"] == 0


def test_nobody_home_uses_nothing(session):
    hid = make_household(session, people=1)
    soap = items.add_item(session, hid, name="Detergent", unit="kg", per_person=False)
    pack_answer(session, soap.id, 1, "kg", 10)
    households.add_headcount_change(
        session, hid, start=TODAY, end=date(2026, 12, 21), delta=-1, note="Away"
    )

    [line] = build_plan(session, hid, TODAY)

    assert line["line"] is not None
    assert line["line"]["need"] == 0


# --------------------------------------------------
# 5. FIRST-WEEK PHOTO CHECK
# --------------------------------------------------


def setup_rice(session):
    hid = make_household(session, people=2)
    rice = items.add_item(session, hid, name="Rice", unit="kg")
    pack_answer(session, rice.id, 5, "kg", 25)
    stock(session, rice.id, READING, TODAY, 5)  # setup snapshot
    return hid, rice.id


def test_check_not_due_in_the_first_week(session):
    hid, _ = setup_rice(session)
    [line] = build_plan(session, hid, date(2026, 12, 21))
    assert not line["check_due"]


def test_check_due_after_a_week_on_the_estimate(session):
    hid, _ = setup_rice(session)
    [line] = build_plan(session, hid, date(2026, 12, 22))
    assert line["check_due"]


def test_the_photo_replaces_the_estimate_and_clears_the_check(session):
    hid, rice_id = setup_rice(session)
    # They actually ate 120 g each a day, not the 100 g their answer implied
    stock(session, rice_id, READING, date(2026, 12, 22), 5 - 0.12 * 2 * 7)

    [line] = build_plan(session, hid, date(2026, 12, 22))

    assert line["rate"] is not None
    assert line["rate"]["source"] is RateSource.READINGS
    assert line["rate"]["rate_per_person_day"] == pytest.approx(120)
    assert not line["check_due"]


# --------------------------------------------------
# 6. THE PLAN IN GENERAL
# --------------------------------------------------


def test_plan_counts_guests(session):
    hid = make_household(session, people=2)
    atta = items.add_item(session, hid, name="Atta", unit="kg")
    estimate(session, atta.id, DAYS_PER_MONTH * 0.1, "kg")
    estimates.confirm_estimates(session, hid, on=TODAY)
    households.add_headcount_change(session, hid, start=TODAY, end=TODAY, delta=+2)

    [line] = build_plan(session, hid, TODAY, cover_days=2)

    assert line["line"] is not None
    assert line["line"]["need"] == pytest.approx(100 * (4 + 2))


def test_items_we_know_nothing_about_need_info(session):
    hid = make_household(session, people=3)
    items.add_item(session, hid, name="Ghee", unit="l")

    [line] = build_plan(session, hid, TODAY)

    assert line["needs_info"]
    assert line["line"] is None


def test_plan_needs_people(session):
    hid = make_household(session, people=0)
    with pytest.raises(NotReadyError):
        build_plan(session, hid, TODAY)


def test_plan_for_missing_household(session):
    with pytest.raises(NotFoundError):
        build_plan(session, 999, TODAY)
