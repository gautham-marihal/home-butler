from datetime import date

import pytest

from home_butler.pantry.usage import (
    RateChoice,
    RateSource,
    Restock,
    StockReading,
    UsageEstimate,
    choose_rate,
    learn_from_orders,
    learn_from_readings,
    person_days,
    rate_from_pack,
)


def two_people(_: date) -> int:
    return 2


def test_person_days_sums_headcount_and_excludes_end_day() -> None:
    assert person_days(date(2026, 12, 1), date(2026, 12, 4), two_people) == 6


def test_rate_from_pack_answer() -> None:
    # 5 kg lasts 3 weeks for 4 people
    assert rate_from_pack(5000, lasts_days=21, people=4) == pytest.approx(5000 / 84)


@pytest.mark.parametrize(("amount", "days", "people"), [(0, 7, 2), (1000, 0, 2), (1000, 7, 0)])
def test_rate_from_pack_rejects_bad_input(amount: float, days: int, people: int) -> None:
    with pytest.raises(ValueError):
        rate_from_pack(amount, days, people)


class TestLearnFromReadings:
    def test_two_readings(self) -> None:
        readings = [StockReading(date(2026, 12, 1), 5000), StockReading(date(2026, 12, 11), 3000)]
        # 2000 used over 10 days by 2 people
        assert learn_from_readings(readings, [], two_people) == UsageEstimate(100, 20, 10)

    def test_counts_restocks_between_readings(self) -> None:
        readings = [StockReading(date(2026, 12, 1), 1000), StockReading(date(2026, 12, 6), 2000)]
        restocks = [Restock(date(2026, 12, 3), 2000)]
        estimate = learn_from_readings(readings, restocks, two_people)
        assert estimate is not None
        assert estimate.rate_per_person_day == pytest.approx(100)

    def test_skips_intervals_that_cannot_be_right(self) -> None:
        readings = [
            StockReading(date(2026, 12, 1), 1000),
            StockReading(date(2026, 12, 2), 5000),  # went up with no restock: bad reading
            StockReading(date(2026, 12, 4), 4600),
        ]
        assert learn_from_readings(readings, [], two_people) == UsageEstimate(100, 4, 2)

    def test_ignores_days_nobody_was_home(self) -> None:
        readings = [StockReading(date(2026, 12, 1), 1000), StockReading(date(2026, 12, 3), 1000)]
        assert learn_from_readings(readings, [], lambda _: 0) is None

    def test_needs_two_readings(self) -> None:
        assert learn_from_readings([StockReading(date(2026, 12, 1), 1)], [], two_people) is None


class TestLearnFromOrders:
    def test_everything_before_the_latest_order_was_used_up(self) -> None:
        restocks = [
            Restock(date(2026, 11, 1), 5000),
            Restock(date(2026, 11, 11), 5000),
            Restock(date(2026, 11, 21), 5000),
        ]
        # 10000 used over 20 days by 2 people
        assert learn_from_orders(restocks, two_people) == UsageEstimate(250, 40, 20)

    def test_same_day_orders_are_one_purchase(self) -> None:
        restocks = [
            Restock(date(2026, 11, 1), 1000),
            Restock(date(2026, 11, 1), 1000),
            Restock(date(2026, 11, 11), 1000),
        ]
        assert learn_from_orders(restocks, two_people) == UsageEstimate(100, 20, 10)

    def test_needs_two_purchase_days(self) -> None:
        assert learn_from_orders([Restock(date(2026, 11, 1), 1000)], two_people) is None

    def test_ignores_periods_nobody_was_home(self) -> None:
        restocks = [Restock(date(2026, 11, 1), 1000), Restock(date(2026, 11, 5), 1000)]
        assert learn_from_orders(restocks, lambda _: 0) is None


class TestChooseRate:
    WEEK = 7
    LONG = UsageEstimate(120, 28, 14)
    SHORT = UsageEstimate(90, 4, 2)

    def test_a_week_of_readings_wins(self) -> None:
        choice = choose_rate(self.LONG, self.SHORT, 80, 100, self.WEEK)
        assert choice == RateChoice(120, RateSource.READINGS)

    def test_orders_when_readings_are_thin(self) -> None:
        choice = choose_rate(self.SHORT, self.LONG, 80, 100, self.WEEK)
        assert choice == RateChoice(120, RateSource.ORDERS)

    def test_household_answer_beats_estimate_and_thin_history(self) -> None:
        choice = choose_rate(self.SHORT, self.SHORT, 80, 100, self.WEEK)
        assert choice == RateChoice(80, RateSource.HOUSEHOLD)

    def test_confirmed_estimate_beats_thin_history(self) -> None:
        choice = choose_rate(self.SHORT, self.SHORT, None, 100, self.WEEK)
        assert choice == RateChoice(100, RateSource.ESTIMATE)

    def test_thin_history_when_it_is_all_we_have(self) -> None:
        choice = choose_rate(None, self.SHORT, None, None, self.WEEK)
        assert choice == RateChoice(90, RateSource.ORDERS)

    def test_none_when_nothing_is_known(self) -> None:
        assert choose_rate(None, None, None, None, self.WEEK) is None
