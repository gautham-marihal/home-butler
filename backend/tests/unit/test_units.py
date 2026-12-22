import pytest

from home_butler.pantry.units import BaseUnit, UnitError, to_base


@pytest.mark.parametrize(
    ("amount", "unit", "expected_amount", "expected_unit"),
    [
        (2, "kg", 2000, BaseUnit.GRAM),
        (500, "g", 500, BaseUnit.GRAM),
        (1.5, "L", 1500, BaseUnit.MILLILITRE),
        (200, " ml ", 200, BaseUnit.MILLILITRE),
        (1, "dozen", 12, BaseUnit.PIECE),
        (6, "pcs", 6, BaseUnit.PIECE),
    ],
)
def test_to_base_converts(amount, unit, expected_amount, expected_unit):
    assert to_base(amount, unit) == {"amount": expected_amount, "unit": expected_unit}


def test_unknown_unit_is_rejected():
    with pytest.raises(UnitError, match="Unknown unit"):
        to_base(1, "cup")


def test_negative_amount_is_rejected():
    with pytest.raises(UnitError, match="negative"):
        to_base(-1, "kg")
