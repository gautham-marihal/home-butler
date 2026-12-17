"""Households, their settings and profile, the people who live there, guests and absences."""

from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from home_butler.core.clock import check_timezone, local_date
from home_butler.core.errors import NotFoundError, NotReadyError
from home_butler.db.models import AgeGroup, Diet, HeadcountChangeRow, Household, Member

HOUSEHOLD_FIELDS = frozenset(
    {
        "name",
        "timezone",
        "order_every_days",
        "buffer_days",
        "weekly_budget_paise",
        "home_meals_per_day",
        "staple",
        "meals_out_per_week",
    }
)
MEMBER_FIELDS = frozenset({"name", "telegram_user_id", "age_group", "diet"})


def _check_fields(changes: dict[str, object], allowed: frozenset[str]) -> None:
    unknown = set(changes) - allowed
    if unknown:
        raise ValueError(f"Cannot change {', '.join(sorted(unknown))}")


def get_household(session: Session, household_id: int) -> Household:
    household = session.get(Household, household_id)
    if household is None:
        raise NotFoundError(f"Household {household_id} not found")
    return household


def household_today(session: Session, household_id: int, now: datetime) -> date:
    return local_date(now, get_household(session, household_id).timezone)


def create_household(session: Session, name: str, timezone: str | None = None) -> Household:
    household = Household(name=name.strip())
    if timezone is not None:
        household.timezone = check_timezone(timezone)
    session.add(household)
    session.flush()
    return household


def update_household(session: Session, household_id: int, **changes: object) -> Household:
    """Change only the fields given (settings, budget and profile answers)."""
    _check_fields(changes, HOUSEHOLD_FIELDS)
    household = get_household(session, household_id)
    if "timezone" in changes:
        changes["timezone"] = check_timezone(str(changes["timezone"]))
    for field, value in changes.items():
        setattr(household, field, value)
    session.flush()
    return household


def residents(session: Session, household_id: int) -> int:
    count = session.scalar(
        select(func.count()).select_from(Member).where(Member.household_id == household_id)
    )
    return count or 0


def require_residents(session: Session, household_id: int) -> int:
    people = residents(session, household_id)
    if people == 0:
        raise NotReadyError("Add the people who live here first")
    return people


# Members


def get_member(session: Session, member_id: int) -> Member:
    member = session.get(Member, member_id)
    if member is None:
        raise NotFoundError(f"Member {member_id} not found")
    return member


def list_members(session: Session, household_id: int) -> list[Member]:
    get_household(session, household_id)
    return list(
        session.scalars(
            select(Member).where(Member.household_id == household_id).order_by(Member.id)
        )
    )


def add_member(
    session: Session,
    household_id: int,
    name: str,
    *,
    telegram_user_id: int | None = None,
    age_group: AgeGroup | None = None,
    diet: Diet | None = None,
) -> Member:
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


def update_member(session: Session, member_id: int, **changes: object) -> Member:
    _check_fields(changes, MEMBER_FIELDS)
    member = get_member(session, member_id)
    for field, value in changes.items():
        setattr(member, field, value)
    session.flush()
    return member


def delete_member(session: Session, member_id: int) -> None:
    session.delete(get_member(session, member_id))
    session.flush()


# Guests and people away


def list_headcount_changes(session: Session, household_id: int) -> list[HeadcountChangeRow]:
    get_household(session, household_id)
    return list(
        session.scalars(
            select(HeadcountChangeRow)
            .where(HeadcountChangeRow.household_id == household_id)
            .order_by(HeadcountChangeRow.start)
        )
    )


def add_headcount_change(
    session: Session,
    household_id: int,
    *,
    start: date,
    end: date,
    delta: int,
    note: str | None = None,
) -> HeadcountChangeRow:
    get_household(session, household_id)
    if end < start:
        raise ValueError("end must be on or after start")
    row = HeadcountChangeRow(
        household_id=household_id, start=start, end=end, delta=delta, note=note
    )
    session.add(row)
    session.flush()
    return row


def delete_headcount_change(session: Session, change_id: int) -> None:
    row = session.get(HeadcountChangeRow, change_id)
    if row is None:
        raise NotFoundError(f"Headcount change {change_id} not found")
    session.delete(row)
    session.flush()
