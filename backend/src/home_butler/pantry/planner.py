import math
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class PlanLine:
    stock: float
    need: float
    shortfall: float
    packs: int | None
    order_amount: float


def days_left(stock: float, rate_per_person_day: float, people: int) -> float | None:
    """Days until the item runs out; None when nobody is using it."""
    daily = rate_per_person_day * people
    if daily <= 0:
        return None
    return max(0.0, stock) / daily


def plan_item(
    stock: float,
    rate_per_person_day: float,
    headcounts: Sequence[int],
    pack_size: float | None = None,
) -> PlanLine:
    """How much to buy so the item lasts through the days in `headcounts`.

    `headcounts` covers every day until the order after next arrives, so the
    caller decides the window (next order date plus any buffer days).
    """
    if pack_size is not None and pack_size <= 0:
        raise ValueError("pack_size must be positive")
    need = rate_per_person_day * sum(headcounts)
    shortfall = max(0.0, need - max(0.0, stock))
    if pack_size is None:
        return PlanLine(stock, need, shortfall, None, shortfall)
    packs = math.ceil(round(shortfall / pack_size, 9))
    return PlanLine(stock, need, shortfall, packs, packs * pack_size)
