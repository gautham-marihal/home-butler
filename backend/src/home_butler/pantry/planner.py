import math

# --------------------------------------------------
# 1. DAYS LEFT
# --------------------------------------------------


def days_left(stock, rate_per_person_day, people):
    # None when nobody is using the item
    daily = rate_per_person_day * people
    if daily <= 0:
        return None
    return max(0.0, stock) / daily


# --------------------------------------------------
# 2. HOW MUCH TO BUY FOR ONE ITEM
# --------------------------------------------------


def plan_item(stock, rate_per_person_day, headcounts, pack_size=None):
    # headcounts has one number per day until the order after next arrives
    if pack_size is not None and pack_size <= 0:
        raise ValueError("pack_size must be positive")

    need = rate_per_person_day * sum(headcounts)
    shortfall = max(0.0, need - max(0.0, stock))

    line = {
        "stock": stock,
        "need": need,
        "shortfall": shortfall,
        "packs": None,
        "order_amount": shortfall,
    }

    # Round up to whole packs (round() first so 2.0000000001 packs stays 2)
    if pack_size is not None:
        packs = math.ceil(round(shortfall / pack_size, 9))
        line["packs"] = packs
        line["order_amount"] = packs * pack_size

    return line
