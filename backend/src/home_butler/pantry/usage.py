from datetime import timedelta
from enum import StrEnum

# Average calendar month, so "X a month" maps to a daily rate
DAYS_PER_MONTH = 365.25 / 12


class RateSource(StrEnum):
    # Where an item's usage rate came from, best first
    READINGS = "readings"  # stock went down between photos, bills or messages
    ORDERS = "orders"  # repeat purchases (Swiggy orders, bills)
    HOUSEHOLD = "household"  # the household's own "a pack lasts us N days"
    ESTIMATE = "estimate"  # profile-based estimate (published figures), confirmed by the household


# --------------------------------------------------
# 1. PERSON-DAYS
# --------------------------------------------------


def person_days(start, end, headcount_on):
    # People eating at home, added up from start up to (not including) end
    total = 0
    for i in range((end - start).days):
        total += headcount_on(start + timedelta(days=i))
    return total


# --------------------------------------------------
# 2. RATE FROM "A PACK LASTS US N DAYS"
# --------------------------------------------------


def rate_from_pack(pack_amount, lasts_days, people):
    if people <= 0 or lasts_days <= 0:
        raise ValueError("people and lasts_days must be positive")
    if pack_amount <= 0:
        raise ValueError("pack_amount must be positive")
    return pack_amount / (lasts_days * people)


# --------------------------------------------------
# 3. LEARN FROM STOCK READINGS
# --------------------------------------------------


def between(events, start, end):
    # The amounts of events after start, up to and including end
    return sum(e["amount"] for e in events if start < e["day"] <= end)


def learn_from_readings(readings, restocks, headcount_on, cooked=()):
    # readings, restocks and cooked are dicts with "day" and "amount".
    # Between two readings: used = earlier amount + restocked in between - later amount,
    # less what went into dishes from the food plan (a party is not everyday use).
    # A negative result means a reading was wrong, so that interval is skipped.
    ordered = sorted(readings, key=lambda r: r["day"])

    used_total = 0.0
    eaters_total = 0
    days_total = 0

    for i in range(1, len(ordered)):
        earlier = ordered[i - 1]
        later = ordered[i]
        if later["day"] <= earlier["day"]:
            continue

        added = between(restocks, earlier["day"], later["day"])
        for_dishes = between(cooked, earlier["day"], later["day"])
        used = earlier["amount"] + added - later["amount"] - for_dishes
        eaters = person_days(earlier["day"], later["day"], headcount_on)
        if used < 0 or eaters == 0:
            continue

        used_total += used
        eaters_total += eaters
        days_total += (later["day"] - earlier["day"]).days

    if eaters_total == 0:
        return None

    return {
        "rate_per_person_day": used_total / eaters_total,
        "person_days": eaters_total,
        "days": days_total,  # calendar days of history behind the rate
    }


# --------------------------------------------------
# 4. LEARN FROM REPEAT ORDERS
# --------------------------------------------------


def learn_from_orders(restocks, headcount_on, cooked=()):
    # People re-buy when running low, so everything bought before the latest
    # purchase was used up between the first and the latest purchase, some of it in
    # dishes from the food plan, which is not everyday use.
    by_day = {}
    for r in restocks:
        by_day[r["day"]] = by_day.get(r["day"], 0.0) + r["amount"]

    days = sorted(by_day)
    if len(days) < 2:
        return None

    used = 0.0
    for day in days[:-1]:
        used += by_day[day]
    used = max(used - between(cooked, days[0], days[-1]), 0.0)

    eaters = person_days(days[0], days[-1], headcount_on)
    if eaters == 0:
        return None

    return {
        "rate_per_person_day": used / eaters,
        "person_days": eaters,
        "days": (days[-1] - days[0]).days,
    }


# --------------------------------------------------
# 5. PICK THE BEST RATE
# --------------------------------------------------


def choose_rate(from_readings, from_orders, household_rate, confirmed_estimate, min_history_days):
    # Order: real history of at least min_history_days, then the household's own answer,
    # then the confirmed estimate, then whatever thin history there is. None if nothing.
    learned = [(from_readings, RateSource.READINGS), (from_orders, RateSource.ORDERS)]

    for usage, source in learned:
        if usage is not None and usage["days"] >= min_history_days:
            return {"rate_per_person_day": usage["rate_per_person_day"], "source": source}

    if household_rate is not None:
        return {"rate_per_person_day": household_rate, "source": RateSource.HOUSEHOLD}

    if confirmed_estimate is not None:
        return {"rate_per_person_day": confirmed_estimate, "source": RateSource.ESTIMATE}

    for usage, source in learned:
        if usage is not None:
            return {"rate_per_person_day": usage["rate_per_person_day"], "source": source}

    return None
