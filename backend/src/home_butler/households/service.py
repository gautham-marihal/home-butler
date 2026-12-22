from sqlalchemy import func, select

from home_butler.core.clock import check_timezone, local_date
from home_butler.core.errors import NotFoundError, NotReadyError
from home_butler.db.models import HeadcountChangeRow, Household, Member

# Fields the update functions are allowed to change
HOUSEHOLD_FIELDS = {
    "name",
    "timezone",
    "order_every_days",
    "buffer_days",
    "weekly_budget_paise",
    "home_meals_per_day",
    "staple",
    "meals_out_per_week",
}
MEMBER_FIELDS = {"name", "telegram_user_id", "age_group", "diet"}


def check_fields(changes, allowed):
    unknown = set(changes) - allowed
    if unknown:
        raise ValueError(f"Cannot change {', '.join(sorted(unknown))}")


# --------------------------------------------------
# 1. HOUSEHOLDS
# --------------------------------------------------


def get_household(session, household_id):
    household = session.get(Household, household_id)
    if household is None:
        raise NotFoundError(f"Household {household_id} not found")
    return household


def household_today(session, household_id, now):
    return local_date(now, get_household(session, household_id).timezone)


def create_household(session, name, timezone=None):
    household = Household(name=name.strip())
    if timezone is not None:
        household.timezone = check_timezone(timezone)
    session.add(household)
    session.flush()
    return household


def update_household(session, household_id, **changes):
    # Change only the fields given (settings, budget and profile answers)
    check_fields(changes, HOUSEHOLD_FIELDS)
    household = get_household(session, household_id)

    if "timezone" in changes:
        changes["timezone"] = check_timezone(str(changes["timezone"]))

    for field, value in changes.items():
        setattr(household, field, value)

    session.flush()
    return household


def residents(session, household_id):
    count = session.scalar(
        select(func.count()).select_from(Member).where(Member.household_id == household_id)
    )
    return count or 0


def require_residents(session, household_id):
    people = residents(session, household_id)
    if people == 0:
        raise NotReadyError("Add the people who live here first")
    return people


# --------------------------------------------------
# 2. MEMBERS (THE PEOPLE WHO LIVE THERE)
# --------------------------------------------------


def get_member(session, member_id):
    member = session.get(Member, member_id)
    if member is None:
        raise NotFoundError(f"Member {member_id} not found")
    return member


def list_members(session, household_id):
    get_household(session, household_id)
    query = select(Member).where(Member.household_id == household_id).order_by(Member.id)
    return list(session.scalars(query))


def add_member(session, household_id, name, telegram_user_id=None, age_group=None, diet=None):
    get_household(session, household_id)
    member = Member(
        household_id=household_id,
        name=name.strip(),
        telegram_user_id=telegram_user_id,
        age_group=age_group,
        diet=diet,
    )
    session.add(member)
    session.flush()
    return member


def update_member(session, member_id, **changes):
    check_fields(changes, MEMBER_FIELDS)
    member = get_member(session, member_id)
    for field, value in changes.items():
        setattr(member, field, value)
    session.flush()
    return member


def delete_member(session, member_id):
    session.delete(get_member(session, member_id))
    session.flush()


# --------------------------------------------------
# 3. GUESTS AND PEOPLE AWAY
# --------------------------------------------------


def list_headcount_changes(session, household_id):
    get_household(session, household_id)
    query = (
        select(HeadcountChangeRow)
        .where(HeadcountChangeRow.household_id == household_id)
        .order_by(HeadcountChangeRow.start)
    )
    return list(session.scalars(query))


def add_headcount_change(session, household_id, start, end, delta, note=None):
    get_household(session, household_id)
    if end < start:
        raise ValueError("end must be on or after start")

    row = HeadcountChangeRow(
        household_id=household_id, start=start, end=end, delta=delta, note=note
    )
    session.add(row)
    session.flush()
    return row


def delete_headcount_change(session, change_id):
    row = session.get(HeadcountChangeRow, change_id)
    if row is None:
        raise NotFoundError(f"Headcount change {change_id} not found")
    session.delete(row)
    session.flush()
