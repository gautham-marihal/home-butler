from decimal import ROUND_HALF_UP, Decimal

# --------------------------------------------------
# 1. RUPEES <-> PAISE
# --------------------------------------------------

# Money is stored as whole paise so totals never drift


def to_paise(rupees):
    return int((rupees * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def to_rupees(paise):
    return (Decimal(paise) / 100).quantize(Decimal("0.01"))
