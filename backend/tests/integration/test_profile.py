import pytest

from home_butler.core.errors import NotFoundError, NotReadyError
from home_butler.db.models import EstimateSource, Staple
from home_butler.households import service as households
from home_butler.pantry import estimates, items
from home_butler.pantry.plan import build_plan
from home_butler.pantry.profile import (
    MY_PLATE,
    NSSO_URBAN_RICE_KG,
    NSSO_URBAN_WHEAT_KG,
    estimate_from_profile,
)
from tests.integration.helpers import READING, TODAY, make_household, pack_answer, stock

# Households, items and meal answers below are test inputs. The expected amounts are worked out
# from the published figures in pantry/profile.py, not typed in.


# --------------------------------------------------
# 1. HELPERS
# --------------------------------------------------


def home_with(session, staple, home_meals=None, meals_out=None):
    hid = make_household(session, people=2)
    households.update_household(
        session, hid, staple=staple, home_meals_per_day=home_meals, meals_out_per_week=meals_out
    )
    return hid


def add(session, hid, name, unit, per_person=True):
    return items.add_item(session, hid, name=name, unit=unit, per_person=per_person)


def pick(item, group):
    return {"item_id": item.id, "food_group": group}


def by_name(result):
    found = {}
    for row in result["estimated"]:
        found[row["item"]] = row
    return found


def skipped_names(result):
    names = []
    for row in result["skipped"]:
        names.append(row["item"])
    return names


# --------------------------------------------------
# 2. AMOUNTS FROM THE SOURCES
# --------------------------------------------------


def test_both_staples_split_cereals_the_nsso_way(session):
    hid = home_with(session, Staple.BOTH)
    rice = add(session, hid, "Rice", "kg")
    atta = add(session, hid, "Atta", "kg")
    toor = add(session, hid, "Toor dal", "kg")
    moong = add(session, hid, "Moong dal", "kg")
    milk = add(session, hid, "Milk", "l")
    ghee = add(session, hid, "Ghee", "g")

    result = estimate_from_profile(
        session,
        hid,
        [
            pick(rice, "rice"),
            pick(atta, "wheat"),
            pick(toor, "pulses"),
            pick(moong, "pulses"),
            pick(milk, "milk"),
            pick(ghee, "oil"),
        ],
        on=TODAY,
    )

    cereals = MY_PLATE["cereals"]["amount"]
    nsso_total = NSSO_URBAN_RICE_KG + NSSO_URBAN_WHEAT_KG
    assert rice.estimated_rate == pytest.approx(cereals * NSSO_URBAN_RICE_KG / nsso_total)
    assert atta.estimated_rate == pytest.approx(cereals * NSSO_URBAN_WHEAT_KG / nsso_total)
    assert rice.estimated_rate + atta.estimated_rate == pytest.approx(cereals)

    # Two dals share the day's pulses
    assert toor.estimated_rate == pytest.approx(MY_PLATE["pulses"]["amount"] / 2)
    assert moong.estimated_rate == pytest.approx(MY_PLATE["pulses"]["amount"] / 2)
    assert milk.estimated_rate == pytest.approx(MY_PLATE["milk"]["amount"])
    assert ghee.estimated_rate == pytest.approx(MY_PLATE["oil"]["amount"])

    # Every estimate says where it came from and waits for the OK
    rows = by_name(result)
    assert "ICMR-NIN My Plate" in rows["Rice"]["basis"]
    assert "NSSO HCES 2022-23" in rows["Rice"]["basis"]
    assert "shared by 2 pulses items" in rows["Toor dal"]["basis"]
    for item in (rice, atta, toor, moong, milk, ghee):
        assert item.estimate_source == EstimateSource.PROFILE
        assert item.estimate_confirmed is False
    assert result["skipped"] == []


def test_one_staple_gets_all_the_cereals(session):
    hid = home_with(session, Staple.RICE)
    rice = add(session, hid, "Rice", "kg")
    atta = add(session, hid, "Atta", "kg")

    result = estimate_from_profile(
        session, hid, [pick(rice, "rice"), pick(atta, "wheat")], on=TODAY
    )

    assert rice.estimated_rate == pytest.approx(MY_PLATE["cereals"]["amount"])
    assert atta.estimated_rate is None
    assert result["skipped"] == [{"item": "Atta", "why": "rice is the staple"}]


def test_meals_out_lower_the_amounts(session):
    hid = home_with(session, Staple.ROTI, home_meals=2, meals_out=2)
    milk = add(session, hid, "Milk", "ml")

    result = estimate_from_profile(session, hid, [pick(milk, "milk")], on=TODAY)

    # 14 meals at home and 2 out each week
    assert milk.estimated_rate == pytest.approx(MY_PLATE["milk"]["amount"] * 14 / 16)
    assert "14 of 16 meals a week at home" in by_name(result)["Milk"]["basis"]


def test_no_meals_at_home_means_no_estimate(session):
    hid = home_with(session, Staple.ROTI, home_meals=0, meals_out=0)
    milk = add(session, hid, "Milk", "ml")
    result = estimate_from_profile(session, hid, [pick(milk, "milk")], on=TODAY)
    assert milk.estimated_rate is None
    assert result["skipped"] == [{"item": "Milk", "why": "no meals at home"}]


# --------------------------------------------------
# 3. WHAT IS NOT GUESSED
# --------------------------------------------------


def test_items_without_a_figure_are_skipped(session):
    hid = home_with(session, Staple.ROTI)
    oil = add(session, hid, "Sunflower oil", "l")  # My Plate gives oil in grams
    soap = add(session, hid, "Dish soap", "ml", per_person=False)
    tea = add(session, hid, "Tea", "g")

    result = estimate_from_profile(
        session, hid, [pick(oil, "oil"), pick(soap, "milk"), pick(tea, "none")], on=TODAY
    )

    assert result["estimated"] == []
    assert sorted(skipped_names(result)) == ["Dish soap", "Sunflower oil", "Tea"]
    for item in (oil, soap, tea):
        assert item.estimated_rate is None


def test_household_answers_are_never_replaced(session):
    hid = home_with(session, Staple.RICE)
    rice = add(session, hid, "Rice", "kg")
    pack_answer(session, rice.id, 5, "kg", 20)
    their_rate = rice.estimated_rate

    result = estimate_from_profile(session, hid, [pick(rice, "rice")], on=TODAY)

    assert rice.estimated_rate == their_rate
    assert rice.estimate_source == EstimateSource.HOUSEHOLD
    assert skipped_names(result) == ["Rice"]


def test_staple_must_be_known_for_cereals(session):
    hid = home_with(session, None)
    rice = add(session, hid, "Rice", "kg")
    milk = add(session, hid, "Milk", "ml")

    with pytest.raises(NotReadyError, match="rice, roti or both"):
        estimate_from_profile(session, hid, [pick(rice, "rice")], on=TODAY)

    # Other groups do not need it
    estimate_from_profile(session, hid, [pick(milk, "milk")], on=TODAY)
    assert milk.estimated_rate == pytest.approx(MY_PLATE["milk"]["amount"])


def test_bad_picks_are_refused(session):
    hid = home_with(session, Staple.RICE)
    other = home_with(session, Staple.RICE)
    rice = add(session, hid, "Rice", "kg")
    theirs = add(session, other, "Rice", "kg")

    with pytest.raises(ValueError, match="Unknown food group"):
        estimate_from_profile(session, hid, [pick(rice, "snacks")], on=TODAY)
    with pytest.raises(NotFoundError):
        estimate_from_profile(session, hid, [pick(theirs, "rice")], on=TODAY)


# --------------------------------------------------
# 4. THE ONE-TIME OK, THEN THE PLAN USES IT
# --------------------------------------------------


def test_plan_waits_for_the_ok(session):
    hid = home_with(session, Staple.RICE)
    rice = add(session, hid, "Rice", "kg")
    stock(session, rice.id, READING, TODAY, 0)
    estimate_from_profile(session, hid, [pick(rice, "rice")], on=TODAY)

    [line] = build_plan(session, hid, TODAY)
    assert line["awaiting_confirmation"] is True
    assert line["line"] is None

    estimates.confirm_estimates(session, hid, on=TODAY)
    [line] = build_plan(session, hid, TODAY)
    assert line["awaiting_confirmation"] is False
    assert line["line"]["order_amount"] > 0
