from home_butler.core.errors import NotReadyError
from home_butler.db.models import EstimateSource, Staple
from home_butler.households.service import get_household, require_residents
from home_butler.pantry.estimates import set_estimate
from home_butler.pantry.items import get_household_item
from home_butler.pantry.usage import DAYS_PER_MONTH

# First-time estimates from the household profile, for items with no history yet.
# The numbers come from two published sources (below), never from the model: the model only
# says which food group an item belongs to. Every estimate waits for the household's one-time
# OK, and a week of real use replaces it.
#
# Each person counts as one adult portion (the household's choice, 2026-12-22): the sources
# below give adult amounts, and the household corrects any item when it confirms.


# --------------------------------------------------
# 1. THE PUBLISHED FIGURES
# --------------------------------------------------

# ICMR-NIN "My Plate for the Day" (2000 Kcal), raw weight per person per day.
# Source: R. Hemalatha, "Promotion of 'My Plate for the Day' and physical activity among the
# population to prevent all forms of malnutrition and NCDs in the country", policy brief,
# ICMR-National Institute of Nutrition, Hyderabad, 2023, page 2 (table "My Plate for the Day").
MY_PLATE_SOURCE = "ICMR-NIN My Plate for the Day (2023)"
MY_PLATE = {
    "cereals": {"amount": 250, "unit": "g", "label": "cereals"},
    "pulses": {"amount": 85, "unit": "g", "label": "pulses"},  # eggs/fish/meat can replace a part
    "milk": {"amount": 300, "unit": "ml", "label": "milk/curd"},
    "oil": {"amount": 27, "unit": "g", "label": "fats & oils"},
}

# NSSO Household Consumption Expenditure Survey 2022-23, urban India, average per person per
# month (kg). Used only to split cereals between rice and wheat when the household eats both.
# Source: NSS Report No. 591, Statement 5U, page S29 (All-India, urban: rice 4.281, wheat 3.583).
NSSO_SOURCE = "NSSO HCES 2022-23 urban rice:wheat"
NSSO_URBAN_RICE_KG = 4.281
NSSO_URBAN_WHEAT_KG = 3.583

# The food groups the model may pick for an item ("none" = no estimate from the profile)
FOOD_GROUPS = ["rice", "wheat", "pulses", "milk", "oil", "none"]


# --------------------------------------------------
# 2. HOW MUCH OF THE DAY'S FOOD IS EATEN AT HOME
# --------------------------------------------------


def share_at_home(household):
    # From the household's own answers: meals cooked at home a day and meals out a week.
    # Without those answers the whole day's amount is used.
    home_per_day = household.home_meals_per_day
    out_per_week = household.meals_out_per_week or 0
    if home_per_day is None:
        return 1.0, "all meals at home"
    home_per_week = home_per_day * 7
    if home_per_week + out_per_week == 0:
        return 0.0, "no meals at home"
    share = home_per_week / (home_per_week + out_per_week)
    if out_per_week == 0:
        return share, "all meals at home"
    return share, f"{home_per_week} of {home_per_week + out_per_week} meals a week at home"


# --------------------------------------------------
# 3. ONE FOOD GROUP'S DAILY AMOUNT PER PERSON
# --------------------------------------------------


def cereal_share(staple, group):
    # Which part of the day's cereals is rice and which is wheat (atta, roti)
    if staple is None:
        raise NotReadyError("Ask whether the household eats rice, roti or both first")
    if staple == Staple.RICE:
        if group == "rice":
            return 1.0, "rice is the staple"
        return 0.0, "rice is the staple"
    if staple == Staple.ROTI:
        if group == "wheat":
            return 1.0, "roti is the staple"
        return 0.0, "roti is the staple"
    # Both: split the way urban India does, per NSSO
    total = NSSO_URBAN_RICE_KG + NSSO_URBAN_WHEAT_KG
    if group == "rice":
        return NSSO_URBAN_RICE_KG / total, NSSO_SOURCE
    return NSSO_URBAN_WHEAT_KG / total, NSSO_SOURCE


def daily_amount(household, group):
    # The group's amount per person per day, before splitting between items, with its reasons
    if group in ("rice", "wheat"):
        plate = MY_PLATE["cereals"]
        part, why = cereal_share(household.staple, group)
        return plate["amount"] * part, plate, why
    plate = MY_PLATE[group]
    return plate["amount"], plate, None


# --------------------------------------------------
# 4. ESTIMATE THE ITEMS
# --------------------------------------------------


def estimate_from_profile(session, household_id, picks, on):
    # picks: a list of {"item_id", "food_group"}. Items in the same group share its amount
    # equally (two dals split the pulses). Returns what was set and what was skipped, with why.
    household = get_household(session, household_id)
    require_residents(session, household_id)
    at_home, at_home_why = share_at_home(household)

    # Group the picked items, checking each one belongs to this household
    groups = {}
    skipped = []
    for pick in picks:
        group = pick["food_group"]
        if group not in FOOD_GROUPS:
            raise ValueError(f"Unknown food group {group!r}")
        item = get_household_item(session, household_id, pick["item_id"])

        # Never replace the household's own answer or an estimate they already confirmed
        if item.estimate_source == EstimateSource.HOUSEHOLD or item.estimate_confirmed:
            skipped.append({"item": item.name, "why": "already has the household's own figure"})
            continue
        if group == "none":
            skipped.append({"item": item.name, "why": "no published figure for this item"})
            continue
        if not item.per_person:
            skipped.append({"item": item.name, "why": "used by the household as one"})
            continue
        groups.setdefault(group, []).append(item)

    estimated = []
    for group, group_items in groups.items():
        amount, plate, why = daily_amount(household, group)
        for item in group_items:
            # My Plate gives the unit; an item measured another way (oil in ml) is not guessed
            if item.unit != plate["unit"]:
                skipped.append(
                    {
                        "item": item.name,
                        "why": f"the figure is in {plate['unit']} but {item.name} is in "
                        f"{item.unit}: ask how long a pack lasts",
                    }
                )
                continue
            if amount == 0:
                skipped.append({"item": item.name, "why": why})
                continue
            if at_home == 0:
                skipped.append({"item": item.name, "why": at_home_why})
                continue

            per_day = amount * at_home / len(group_items)

            # What the household sees when asked to confirm
            basis = (
                f"{MY_PLATE_SOURCE}: {plate['amount']:g} {plate['unit']} {plate['label']} "
                f"a day per person"
            )
            if why and group in ("rice", "wheat"):
                basis += f"; {why}"
            if len(group_items) > 1:
                basis += f"; shared by {len(group_items)} {group} items"
            basis += f"; {at_home_why}"

            set_estimate(session, item.id, per_day * DAYS_PER_MONTH, item.unit, basis[:300], on)
            estimated.append(
                {
                    "item": item.name,
                    "per_person_per_day": round(per_day, 1),
                    "unit": item.unit,
                    "basis": basis[:300],
                }
            )

    return {"estimated": estimated, "skipped": skipped}
