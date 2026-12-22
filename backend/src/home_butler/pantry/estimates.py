from sqlalchemy import select

from home_butler.db.models import EstimateSource, Item
from home_butler.households.service import get_household, require_residents
from home_butler.pantry.items import get_household_item, get_item, in_item_unit
from home_butler.pantry.usage import DAYS_PER_MONTH, rate_from_pack

# Starting usage for items with no history: the household's own answers, and the
# profile estimates (pantry/profile.py) which the household confirms once.


# --------------------------------------------------
# 1. WHO SHARES AN ITEM
# --------------------------------------------------


def users_of(item, residents):
    # Everyone for food, the household as one for detergent
    if item.per_person:
        return residents
    return 1


# --------------------------------------------------
# 2. THE HOUSEHOLD'S OWN ANSWER ("5 KG LASTS US 21 DAYS")
# --------------------------------------------------


def apply_pack_answer(session, item_id, pack_amount, unit, lasts_days, on):
    # It is their own data, so no OK is needed
    item = get_item(session, item_id)
    people = require_residents(session, item.household_id)
    pack = in_item_unit(item, pack_amount, unit)

    item.estimated_rate = rate_from_pack(pack["amount"], lasts_days, users_of(item, people))
    item.estimate_source = EstimateSource.HOUSEHOLD
    item.estimate_confirmed = True

    if item.per_person:
        who = f"{people}"
    else:
        who = "the household"
    item.estimate_basis = f"{pack_amount:g} {unit} lasts {lasts_days} days for {who}"
    item.estimate_set_on = on

    # Remember the usual pack size if we did not know it
    if item.pack_size is None:
        item.pack_size = pack["amount"]

    session.flush()
    return item


# --------------------------------------------------
# 3. PROFILE-BASED ESTIMATE
# --------------------------------------------------


def set_estimate(session, item_id, monthly_amount, unit, basis, on):
    # Monthly use per person (or for the whole household when the item is not per person).
    # It waits for the household's OK.
    item = get_item(session, item_id)
    monthly = in_item_unit(item, monthly_amount, unit)

    item.estimated_rate = monthly["amount"] / DAYS_PER_MONTH
    item.estimate_source = EstimateSource.PROFILE
    item.estimate_confirmed = False
    item.estimate_basis = basis
    item.estimate_set_on = on

    session.flush()
    return item


def pending_estimates(session, household_id):
    # Estimates waiting for the household's one-time OK
    get_household(session, household_id)
    query = (
        select(Item)
        .where(
            Item.household_id == household_id,
            Item.estimated_rate.is_not(None),
            Item.estimate_confirmed.is_(False),
        )
        .order_by(Item.name_key)
    )
    return list(session.scalars(query))


# --------------------------------------------------
# 4. THE ONE-TIME OK
# --------------------------------------------------


def confirm_estimates(session, household_id, on, corrections=()):
    # corrections are dicts with item_id, pack_amount, unit and lasts_days.
    # Apply the household's own answers first, then confirm every pending estimate.
    require_residents(session, household_id)

    changed = {}
    for c in corrections:
        get_household_item(session, household_id, c["item_id"])
        item = apply_pack_answer(
            session, c["item_id"], c["pack_amount"], c["unit"], c["lasts_days"], on
        )
        changed[item.id] = item

    for item in pending_estimates(session, household_id):
        item.estimate_confirmed = True
        changed[item.id] = item

    session.flush()
    return sorted(changed.values(), key=lambda i: i.name_key)
