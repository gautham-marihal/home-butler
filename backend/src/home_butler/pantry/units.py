from enum import StrEnum

# --------------------------------------------------
# 1. BASE UNITS
# --------------------------------------------------


class BaseUnit(StrEnum):
    # Every amount is stored in one of these, so maths never mixes kg with g
    GRAM = "g"
    MILLILITRE = "ml"
    PIECE = "pc"


class UnitError(ValueError):
    pass


# Unit names people type -> (base unit, how many base units in one)
UNITS = {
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


# --------------------------------------------------
# 2. CONVERT TO THE BASE UNIT
# --------------------------------------------------


def to_base(amount, unit):
    # (2, "kg") -> {"amount": 2000, "unit": BaseUnit.GRAM}
    if amount < 0:
        raise UnitError("Amount cannot be negative")

    key = unit.strip().lower()
    if key not in UNITS:
        raise UnitError(f"Unknown unit: {unit!r}")

    base, factor = UNITS[key]
    return {"amount": amount * factor, "unit": base}


# --------------------------------------------------
# 3. AMOUNTS AS PEOPLE READ THEM
# --------------------------------------------------


def amount_text(amount, unit):
    # 2500 g -> "2.5 kg", 750 ml -> "750 ml", 6 pc -> "6 pc"
    if unit == "g" and amount >= 1000:
        return f"{amount / 1000:g} kg"
    if unit == "ml" and amount >= 1000:
        return f"{amount / 1000:g} l"
    return f"{round(amount, 1):g} {unit}"
