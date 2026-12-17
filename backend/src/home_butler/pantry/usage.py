from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from itertools import pairwise

# Average calendar month, so "X a month" maps to a daily rate.
DAYS_PER_MONTH = 365.25 / 12

HeadcountOn = Callable[[date], int]


class RateSource(StrEnum):
    """Where an item's usage rate came from, best first."""

    READINGS = "readings"  # stock went down between photos, bills or messages
    ORDERS = "orders"  # repeat purchases (Swiggy orders, bills)
    HOUSEHOLD = "household"  # the household's own "a pack lasts us N days"
    ESTIMATE = "estimate"  # Claude's profile-based estimate, confirmed by the household


@dataclass(frozen=True)
class StockReading:
    """How much of an item was at home on a day (from a photo, bill, message or 'ran out')."""

    day: date
    amount: float


@dataclass(frozen=True)
class Restock:
    day: date
    amount: float


@dataclass(frozen=True)
class UsageEstimate:
    rate_per_person_day: float
    person_days: float
    days: int  # calendar days of history behind the rate


@dataclass(frozen=True)
class RateChoice:
    rate_per_person_day: float
    source: RateSource


def person_days(start: date, end: date, headcount_on: HeadcountOn) -> int:
    """People eating at home summed over the days from `start` up to, not including, `end`."""
    return sum(headcount_on(start + timedelta(days=i)) for i in range((end - start).days))


def rate_from_pack(pack_amount: float, lasts_days: int, people: int) -> float:
    """Per-person daily rate from 'a pack of this size lasts us N days'."""
    if people <= 0 or lasts_days <= 0:
        raise ValueError("people and lasts_days must be positive")
    if pack_amount <= 0:
        raise ValueError("pack_amount must be positive")
    return pack_amount / (lasts_days * people)


def learn_from_readings(
    readings: Sequence[StockReading],
    restocks: Sequence[Restock],
    headcount_on: HeadcountOn,
) -> UsageEstimate | None:
    """Usage learned from how stock went down between readings.

    Between two readings, used = earlier amount + restocked in between - later amount.
    Intervals where that comes out negative mean a reading was wrong, so they are skipped.
    """
    ordered = sorted(readings, key=lambda r: r.day)
    used_total = 0.0
    eaters_total = 0
    days_total = 0
    for earlier, later in pairwise(ordered):
        if later.day <= earlier.day:
            continue
        added = sum(r.amount for r in restocks if earlier.day < r.day <= later.day)
        used = earlier.amount + added - later.amount
        eaters = person_days(earlier.day, later.day, headcount_on)
        if used < 0 or eaters == 0:
            continue
        used_total += used
        eaters_total += eaters
        days_total += (later.day - earlier.day).days
    if eaters_total == 0:
        return None
    return UsageEstimate(used_total / eaters_total, eaters_total, days_total)


def learn_from_orders(
    restocks: Sequence[Restock], headcount_on: HeadcountOn
) -> UsageEstimate | None:
    """Usage learned from repeat purchases alone, with no readings needed.

    A household re-buys an item when it is running low, so everything bought before the
    latest purchase was used up between the first and the latest purchase.
    """
    by_day: dict[date, float] = {}
    for r in restocks:
        by_day[r.day] = by_day.get(r.day, 0.0) + r.amount
    days = sorted(by_day)
    if len(days) < 2:  # noqa: PLR2004  (a rate needs a start and an end)
        return None
    used = sum(by_day[d] for d in days[:-1])
    eaters = person_days(days[0], days[-1], headcount_on)
    if eaters == 0:
        return None
    return UsageEstimate(used / eaters, eaters, (days[-1] - days[0]).days)


def choose_rate(
    from_readings: UsageEstimate | None,
    from_orders: UsageEstimate | None,
    household_rate: float | None,
    confirmed_estimate: float | None,
    min_history_days: int,
) -> RateChoice | None:
    """Best available rate, or None when we know nothing yet.

    Order: real history covering at least `min_history_days`, then the household's own
    answer, then the confirmed estimate, then whatever thin history there is.
    """
    learned = [(from_readings, RateSource.READINGS), (from_orders, RateSource.ORDERS)]
    for usage, source in learned:
        if usage is not None and usage.days >= min_history_days:
            return RateChoice(usage.rate_per_person_day, source)
    if household_rate is not None:
        return RateChoice(household_rate, RateSource.HOUSEHOLD)
    if confirmed_estimate is not None:
        return RateChoice(confirmed_estimate, RateSource.ESTIMATE)
    for usage, source in learned:
        if usage is not None:
            return RateChoice(usage.rate_per_person_day, source)
    return None
