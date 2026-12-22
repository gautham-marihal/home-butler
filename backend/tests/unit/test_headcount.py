from datetime import date

from home_butler.pantry.headcount import daily_headcounts

MON = date(2026, 12, 14)


def test_residents_every_day_without_changes():
    assert daily_headcounts(MON, 3, residents=4) == [4, 4, 4]


def test_guests_and_people_away_apply_to_their_dates_only():
    changes = [
        {"start": date(2026, 12, 15), "end": date(2026, 12, 15), "delta": +2},
        {"start": date(2026, 12, 16), "end": date(2026, 12, 17), "delta": -1},
    ]
    assert daily_headcounts(MON, 5, residents=3, changes=changes) == [3, 5, 2, 2, 3]


def test_headcount_never_goes_below_zero():
    changes = [{"start": MON, "end": MON, "delta": -5}]
    assert daily_headcounts(MON, 1, residents=2, changes=changes) == [0]
