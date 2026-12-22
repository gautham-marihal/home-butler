from datetime import date

import pytest

from home_butler.pantry.usage import (
    RateSource,
    choose_rate,
    learn_from_orders,
    learn_from_readings,
    person_days,
    rate_from_pack,
)


def two_people(day):
    return 2


def nobody_home(day):
    return 0


def event(day, amount):
    return {"day": day, "amount": amount}


def usage(rate, eaters, days):
    return {"rate_per_person_day": rate, "person_days": eaters, "days": days}


# --------------------------------------------------
# 1. PERSON-DAYS AND PACK ANSWERS
# --------------------------------------------------


def test_person_days_sums_headcount_and_excludes_end_day():
    assert person_days(date(2026, 12, 1), date(2026, 12, 4), two_people) == 6


def test_rate_from_pack_answer():
    # 5 kg lasts 3 weeks for 4 people
    assert rate_from_pack(5000, lasts_days=21, people=4) == pytest.approx(5000 / 84)


@pytest.mark.parametrize(("amount", "days", "people"), [(0, 7, 2), (1000, 0, 2), (1000, 7, 0)])
def test_rate_from_pack_rejects_bad_input(amount, days, people):
    with pytest.raises(ValueError):
        rate_from_pack(amount, days, people)


# --------------------------------------------------
# 2. LEARN FROM READINGS
# --------------------------------------------------


def test_readings_two_readings():
    readings = [event(date(2026, 12, 1), 5000), event(date(2026, 12, 11), 3000)]
    # 2000 used over 10 days by 2 people
    assert learn_from_readings(readings, [], two_people) == usage(100, 20, 10)


def test_readings_count_restocks_between_readings():
    readings = [event(date(2026, 12, 1), 1000), event(date(2026, 12, 6), 2000)]
    restocks = [event(date(2026, 12, 3), 2000)]
    estimate = learn_from_readings(readings, restocks, two_people)
    assert estimate is not None
    assert estimate["rate_per_person_day"] == pytest.approx(100)


def test_readings_skip_intervals_that_cannot_be_right():
    readings = [
        event(date(2026, 12, 1), 1000),
        event(date(2026, 12, 2), 5000),  # went up with no restock: bad reading
        event(date(2026, 12, 4), 4600),
    ]
    assert learn_from_readings(readings, [], two_people) == usage(100, 4, 2)


def test_readings_ignore_days_nobody_was_home():
    readings = [event(date(2026, 12, 1), 1000), event(date(2026, 12, 3), 1000)]
    assert learn_from_readings(readings, [], nobody_home) is None


def test_readings_need_two_readings():
    assert learn_from_readings([event(date(2026, 12, 1), 1)], [], two_people) is None


# --------------------------------------------------
# 3. LEARN FROM ORDERS
# --------------------------------------------------


def test_orders_everything_before_the_latest_order_was_used_up():
    restocks = [
        event(date(2026, 11, 1), 5000),
        event(date(2026, 11, 11), 5000),
        event(date(2026, 11, 21), 5000),
    ]
    # 10000 used over 20 days by 2 people
    assert learn_from_orders(restocks, two_people) == usage(250, 40, 20)


def test_orders_on_the_same_day_are_one_purchase():
    restocks = [
        event(date(2026, 11, 1), 1000),
        event(date(2026, 11, 1), 1000),
        event(date(2026, 11, 11), 1000),
    ]
    assert learn_from_orders(restocks, two_people) == usage(100, 20, 10)


def test_orders_need_two_purchase_days():
    assert learn_from_orders([event(date(2026, 11, 1), 1000)], two_people) is None


def test_orders_ignore_periods_nobody_was_home():
    restocks = [event(date(2026, 11, 1), 1000), event(date(2026, 11, 5), 1000)]
    assert learn_from_orders(restocks, nobody_home) is None


# --------------------------------------------------
# 4. CHOOSE THE RATE
# --------------------------------------------------

WEEK = 7
LONG = usage(120, 28, 14)
SHORT = usage(90, 4, 2)


def test_a_week_of_readings_wins():
    choice = choose_rate(LONG, SHORT, 80, 100, WEEK)
    assert choice == {"rate_per_person_day": 120, "source": RateSource.READINGS}


def test_orders_when_readings_are_thin():
    choice = choose_rate(SHORT, LONG, 80, 100, WEEK)
    assert choice == {"rate_per_person_day": 120, "source": RateSource.ORDERS}


def test_household_answer_beats_estimate_and_thin_history():
    choice = choose_rate(SHORT, SHORT, 80, 100, WEEK)
    assert choice == {"rate_per_person_day": 80, "source": RateSource.HOUSEHOLD}


def test_confirmed_estimate_beats_thin_history():
    choice = choose_rate(SHORT, SHORT, None, 100, WEEK)
    assert choice == {"rate_per_person_day": 100, "source": RateSource.ESTIMATE}


def test_thin_history_when_it_is_all_we_have():
    choice = choose_rate(None, SHORT, None, None, WEEK)
    assert choice == {"rate_per_person_day": 90, "source": RateSource.ORDERS}


def test_none_when_nothing_is_known():
    assert choose_rate(None, None, None, None, WEEK) is None
