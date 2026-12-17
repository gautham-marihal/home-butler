"""Pack sizes from Swiggy's `quantityDescription` text, e.g. "500 ml" or "2 x 200 g"."""

import re

from home_butler.pantry.units import Quantity, UnitError, to_base

_NUMBER = r"(\d+(?:\.\d+)?)"
_MULTI = re.compile(rf"(\d+)\s*[x\u00d7]\s*{_NUMBER}\s*([a-zA-Z]+)")  # "2 x 200 g"
_SINGLE = re.compile(rf"{_NUMBER}\s*([a-zA-Z]+)")


def parse_pack(text: str | None) -> Quantity | None:
    """The amount in one pack, in base units; None when the text has no size we know.

    The household is asked for the size instead of us guessing it.
    """
    if not text:
        return None
    for match in _MULTI.finditer(text):
        try:
            return to_base(int(match[1]) * float(match[2]), match[3])
        except UnitError:
            continue
    for match in _SINGLE.finditer(text):
        try:
            return to_base(float(match[1]), match[2])
        except UnitError:
            continue
    return None
