from dataclasses import dataclass
from enum import StrEnum


class BaseUnit(StrEnum):
    """Every amount is stored in one of these, so maths never mixes kg with g."""

    GRAM = "g"
    MILLILITRE = "ml"
    PIECE = "pc"


class UnitError(ValueError):
    pass


_ALIASES: dict[str, tuple[BaseUnit, float]] = {
    "g": (BaseUnit.GRAM, 1),
    "gm": (BaseUnit.GRAM, 1),
    "gram": (BaseUnit.GRAM, 1),
    "grams": (BaseUnit.GRAM, 1),
    "kg": (BaseUnit.GRAM, 1000),
    "kgs": (BaseUnit.GRAM, 1000),
    "kilo": (BaseUnit.GRAM, 1000),
    "kilogram": (BaseUnit.GRAM, 1000),
    "kilograms": (BaseUnit.GRAM, 1000),
    "ml": (BaseUnit.MILLILITRE, 1),
    "millilitre": (BaseUnit.MILLILITRE, 1),
    "milliliter": (BaseUnit.MILLILITRE, 1),
    "l": (BaseUnit.MILLILITRE, 1000),
    "ltr": (BaseUnit.MILLILITRE, 1000),
    "litre": (BaseUnit.MILLILITRE, 1000),
    "liter": (BaseUnit.MILLILITRE, 1000),
    "litres": (BaseUnit.MILLILITRE, 1000),
    "liters": (BaseUnit.MILLILITRE, 1000),
    "pc": (BaseUnit.PIECE, 1),
    "pcs": (BaseUnit.PIECE, 1),
    "piece": (BaseUnit.PIECE, 1),
    "pieces": (BaseUnit.PIECE, 1),
    "dozen": (BaseUnit.PIECE, 12),
}


@dataclass(frozen=True)
class Quantity:
    amount: float
    unit: BaseUnit

    def __add__(self, other: "Quantity") -> "Quantity":
        self._check_same_unit(other)
        return Quantity(self.amount + other.amount, self.unit)

    def __sub__(self, other: "Quantity") -> "Quantity":
        self._check_same_unit(other)
        return Quantity(self.amount - other.amount, self.unit)

    def _check_same_unit(self, other: "Quantity") -> None:
        if self.unit != other.unit:
            raise UnitError(f"Cannot combine {self.unit} with {other.unit}")


def to_base(amount: float, unit: str) -> Quantity:
    """Convert e.g. (2, "kg") to Quantity(2000, GRAM)."""
    if amount < 0:
        raise UnitError("Amount cannot be negative")
    key = unit.strip().lower()
    if key not in _ALIASES:
        raise UnitError(f"Unknown unit: {unit!r}")
    base, factor = _ALIASES[key]
    return Quantity(amount * factor, base)
