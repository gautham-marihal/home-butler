import re

from home_butler.pantry.units import UnitError, to_base

# --------------------------------------------------
# 1. PACK SIZE FROM A STORE'S TEXT
# --------------------------------------------------
# Swiggy's quantityDescription or Zepto's packSize, e.g. "500 ml" or "2 x 200 g"

NUMBER = r"(\d+(?:\.\d+)?)"
MULTI_PACK = re.compile(rf"(\d+)\s*[x\u00d7]\s*{NUMBER}\s*([a-zA-Z]+)")  # "2 x 200 g"
SINGLE_PACK = re.compile(rf"{NUMBER}\s*([a-zA-Z]+)")


def parse_pack(text):
    # The amount and unit in one pack, in base units. None when the text has no size we
    # know: then the household is asked for the size instead of us guessing it.
    if not text:
        return None

    for match in MULTI_PACK.finditer(text):
        try:
            return to_base(int(match[1]) * float(match[2]), match[3])
        except UnitError:
            continue

    for match in SINGLE_PACK.finditer(text):
        try:
            return to_base(float(match[1]), match[2])
        except UnitError:
            continue

    return None
