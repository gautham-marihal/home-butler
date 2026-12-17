from datetime import date

from home_butler.pantry.headcount import HeadcountChange, daily_headcounts

MON = date(2026, 12, 14)


def test_residents_every_day_without_changes() -> None:
    assert daily_headcounts(MON, 3, residents=4) == [4, 4, 4]


def test_guests_and_people_away_apply_to_their_dates_only() -> None:
    changes = [
        HeadcountChange(date(2026, 12, 15), date(2026, 12, 15), +2),
        HeadcountChange(date(2026, 12, 16), date(2026, 12, 17), -1),
    ]
    assert daily_headcounts(MON, 5, residents=3, changes=changes) == [3, 5, 2, 2, 3]


def test_headcount_never_goes_below_zero() -> None:
    changes = [HeadcountChange(MON, MON, -5)]
    assert daily_headcounts(MON, 1, residents=2, changes=changes) == [0]
