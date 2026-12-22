from datetime import timedelta

# --------------------------------------------------
# 1. PEOPLE AT HOME EACH DAY
# --------------------------------------------------


def daily_headcounts(start, days, residents, changes=()):
    # changes are dicts with "start", "end" (both included) and "delta":
    # guests (+) or people away (-)
    counts = []

    for offset in range(days):
        day = start + timedelta(days=offset)

        delta = 0
        for change in changes:
            if change["start"] <= day <= change["end"]:
                delta += change["delta"]

        counts.append(max(0, residents + delta))

    return counts
