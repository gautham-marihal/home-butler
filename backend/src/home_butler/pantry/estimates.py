"""Starting usage for items with no history: the household's own answers and Claude's
profile-based estimates, which the household confirms once."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from home_butler.db.models import EstimateSource, Item
from home_butler.households.service import get_household, require_residents
from home_butler.pantry.items import get_household_item, get_item, in_item_unit
from home_butler.pantry.usage import DAYS_PER_MONTH, rate_from_pack


@dataclass(frozen=True)
class PackAnswer:
    """The household's own "a pack of this size lasts us N days"."""

    item_id: int
    pack_amount: float
    unit: str
    lasts_days: int


def users_of(item: Item, residents: int) -> int:
    """How many share the rate: everyone for food, one household for detergent."""
    return residents if item.per_person else 1


def apply_pack_answer(session: Session, answer: PackAnswer, *, on: date) -> Item:
    """Turn "5 kg lasts us 21 days" into a starting rate. It is their own data: no OK needed."""
    item = get_item(session, answer.item_id)
    people = require_residents(session, item.household_id)
    users = users_of(item, people)
    pack = in_item_unit(item, answer.pack_amount, answer.unit)
    item.estimated_rate = rate_from_pack(pack.amount, answer.lasts_days, users)
    item.estimate_source = EstimateSource.HOUSEHOLD
    item.estimate_confirmed = True
    who = f"{people}" if item.per_person else "the household"
    item.estimate_basis = (
        f"{answer.pack_amount:g} {answer.unit} lasts {answer.lasts_days} days for {who}"
    )
    item.estimate_set_on = on
    if item.pack_size is None:
        item.pack_size = pack.amount
    session.flush()
    return item


def set_estimate(
    session: Session,
    item_id: int,
    *,
    monthly_amount: float,
    unit: str,
    basis: str,
    on: date,
) -> Item:
    """Store Claude's profile-based estimate: monthly use per person, or for the whole
    household when the item is not per person. It waits for the household's OK."""
    item = get_item(session, item_id)
    monthly = in_item_unit(item, monthly_amount, unit)
    item.estimated_rate = monthly.amount / DAYS_PER_MONTH
    item.estimate_source = EstimateSource.PROFILE
    item.estimate_confirmed = False
    item.estimate_basis = basis
    item.estimate_set_on = on
    session.flush()
    return item


def pending_estimates(session: Session, household_id: int) -> list[Item]:
    """Estimates waiting for the household's one-time OK."""
    get_household(session, household_id)
    return list(
        session.scalars(
            select(Item)
            .where(
                Item.household_id == household_id,
                Item.estimated_rate.is_not(None),
                Item.estimate_confirmed.is_(False),
            )
            .order_by(Item.name_key)
        )
    )


def confirm_estimates(
    session: Session,
    household_id: int,
    corrections: Sequence[PackAnswer] = (),
    *,
    on: date,
) -> list[Item]:
    """The one-time OK: apply the household's own answers, then confirm every pending estimate."""
    require_residents(session, household_id)
    corrected: list[Item] = []
    for c in corrections:
        get_household_item(session, household_id, c.item_id)
        corrected.append(apply_pack_answer(session, c, on=on))
    confirmed = pending_estimates(session, household_id)
    for item in confirmed:
        item.estimate_confirmed = True
    session.flush()
    return sorted({i.id: i for i in corrected + confirmed}.values(), key=lambda i: i.name_key)
