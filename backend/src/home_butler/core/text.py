def name_key(name: str) -> str:
    """Comparable form of an item name: "  Basmati   RICE " -> "basmati rice"."""
    key = " ".join(name.lower().split())
    if not key:
        raise ValueError("Name cannot be empty")
    return key
