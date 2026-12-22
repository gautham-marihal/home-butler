from datetime import UTC, date, datetime

import pytest

from home_butler.core.errors import NotFoundError, NotReadyError
from home_butler.db.models import AgeGroup, Diet, Staple
from home_butler.households import service as households
from tests.integration.helpers import TODAY, make_household

# --------------------------------------------------
# 1. HOUSEHOLD PROFILE
# --------------------------------------------------


def test_profile_and_member_details_are_saved(session):
    hid = make_household(session, people=0)
    households.add_member(session, hid, "Asha", age_group=AgeGroup.ADULT, diet=Diet.VEG)
    households.update_household(session, hid, home_meals_per_day=2, staple=Staple.ROTI)
    household = households.update_household(session, hid, meals_out_per_week=3)

    assert household.home_meals_per_day == 2
    assert household.staple == Staple.ROTI
    assert household.meals_out_per_week == 3
    assert [(m.age_group, m.diet) for m in household.members] == [(AgeGroup.ADULT, Diet.VEG)]


def test_unknown_fields_are_refused(session):
    hid = make_household(session, people=0)
    with pytest.raises(ValueError, match="Cannot change id"):
        households.update_household(session, hid, id=5)


# --------------------------------------------------
# 2. TIME ZONE
# --------------------------------------------------


def test_default_time_zone_is_india(session):
    assert households.create_household(session, "Home").timezone == "Asia/Kolkata"


def test_today_follows_the_household_not_the_server(session):
    hid = households.create_household(session, "Home").id
    late_utc_evening = datetime(2026, 12, 14, 20, 0, tzinfo=UTC)  # 01:30 next day in India
    assert households.household_today(session, hid, late_utc_evening) == TODAY


def test_unknown_zone_is_refused(session):
    with pytest.raises(ValueError, match="time zone"):
        households.create_household(session, "Home", timezone="Mars/Olympus")


# --------------------------------------------------
# 3. MEMBERS
# --------------------------------------------------


def test_members_list_update_delete(session):
    hid = make_household(session, people=2)
    first, second = households.list_members(session, hid)

    households.update_member(session, first.id, name="Asha", diet=Diet.VEGAN)
    households.delete_member(session, second.id)

    [left] = households.list_members(session, hid)
    assert (left.name, left.diet) == ("Asha", Diet.VEGAN)
    with pytest.raises(NotFoundError):
        households.get_member(session, second.id)


def test_removing_everyone_stops_planning(session):
    hid = make_household(session, people=1)
    [only] = households.list_members(session, hid)
    households.delete_member(session, only.id)
    with pytest.raises(NotReadyError):
        households.require_residents(session, hid)


# --------------------------------------------------
# 4. GUESTS AND PEOPLE AWAY
# --------------------------------------------------


def test_headcount_changes_add_list_delete(session):
    hid = make_household(session, people=1)
    change = households.add_headcount_change(
        session, hid, start=TODAY, end=date(2026, 12, 16), delta=2, note="Guests"
    )
    assert households.list_headcount_changes(session, hid) == [change]

    households.delete_headcount_change(session, change.id)

    assert households.list_headcount_changes(session, hid) == []
    with pytest.raises(NotFoundError):
        households.delete_headcount_change(session, change.id)


def test_headcount_dates_must_be_in_order(session):
    hid = make_household(session, people=1)
    with pytest.raises(ValueError):
        households.add_headcount_change(session, hid, start=TODAY, end=date(2026, 12, 1), delta=1)
