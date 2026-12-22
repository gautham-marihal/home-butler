# --------------------------------------------------
# 1. ITEM NAME KEY
# --------------------------------------------------


def name_key(name):
    # "  Basmati   RICE " -> "basmati rice"
    key = " ".join(name.lower().split())
    if not key:
        raise ValueError("Name cannot be empty")
    return key
