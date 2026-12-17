from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class HeadcountChange:
    """Guests (+) or people away (-) for an inclusive date range."""

    start: date
    end: date
    delta: int


def daily_headcounts(
    start: date, days: int, residents: int, changes: Sequence[HeadcountChange] = ()
) -> list[int]:
    """People eating at home on each day from `start`, for `days` days."""
    counts: list[int] = []
    for offset in range(days):
        day = start + timedelta(days=offset)
        delta = sum(c.delta for c in changes if c.start <= day <= c.end)
        counts.append(max(0, residents + delta))
    return counts
