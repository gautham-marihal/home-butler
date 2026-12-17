from decimal import ROUND_HALF_UP, Decimal

_PAISE = Decimal(100)


def to_paise(rupees: Decimal) -> int:
    """Money is stored as whole paise so totals never drift."""
    return int((rupees * _PAISE).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def to_rupees(paise: int) -> Decimal:
    return (Decimal(paise) / _PAISE).quantize(Decimal("0.01"))
