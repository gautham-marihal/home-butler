import pytest

from home_butler.pantry.units import BaseUnit, Quantity, UnitError, to_base


@pytest.mark.parametrize(
    ("amount", "unit", "expected"),
    [
        (2, "kg", Quantity(2000, BaseUnit.GRAM)),
        (500, "g", Quantity(500, BaseUnit.GRAM)),
        (1.5, "L", Quantity(1500, BaseUnit.MILLILITRE)),
        (200, " ml ", Quantity(200, BaseUnit.MILLILITRE)),
        (1, "dozen", Quantity(12, BaseUnit.PIECE)),
        (6, "pcs", Quantity(6, BaseUnit.PIECE)),
    ],
)
def test_to_base_converts(amount: float, unit: str, expected: Quantity) -> None:
    assert to_base(amount, unit) == expected


def test_unknown_unit_is_rejected() -> None:
    with pytest.raises(UnitError, match="Unknown unit"):
        to_base(1, "cup")


def test_negative_amount_is_rejected() -> None:
    with pytest.raises(UnitError, match="negative"):
        to_base(-1, "kg")


def test_quantities_add_and_subtract_in_same_unit() -> None:
    a = Quantity(1000, BaseUnit.GRAM)
    b = Quantity(250, BaseUnit.GRAM)
    assert a + b == Quantity(1250, BaseUnit.GRAM)
    assert a - b == Quantity(750, BaseUnit.GRAM)


def test_quantities_in_different_units_do_not_mix() -> None:
    with pytest.raises(UnitError):
        _ = Quantity(1, BaseUnit.GRAM) + Quantity(1, BaseUnit.MILLILITRE)
