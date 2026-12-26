import re

from sqlalchemy import func, select

from home_butler.core.clock import check_timezone, local_date
from home_butler.core.errors import ConflictError, NotFoundError, NotReadyError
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
    "phone",
}
MEMBER_FIELDS = {"name", "telegram_user_id", "age_group", "diet"}

# The stores Pantrio can order from, and their names for people
STORES = {"swiggy": "Swiggy", "zepto": "Zepto"}


class OtherStoreError(ConflictError):
    # The household orders from another store than the one this needs
    pass


class NoPhoneError(ConflictError):
    # An order needs the phone number shown on its preview, and none is saved yet
    pass


# An Indian mobile number: 10 digits starting with 6, 7, 8 or 9 (country code optional)
MOBILE = re.compile(r"[6-9]\d{9}")
PHONE_RULE = "Use a 10-digit mobile number starting with 6, 7, 8 or 9"
NO_PHONE = "Save a phone number for the delivery first"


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


def set_store(session, household_id, store):
    # Which store orders go to
    if store not in STORES:
        raise ValueError(f"Unknown store {store!r}; use one of {', '.join(STORES)}")
    household = get_household(session, household_id)
    household.store = store
    session.flush()
    return household


def clean_phone(text):
    # "+91 98450-12345", "098450 12345" or "9845012345" -> "9845012345"
    digits = re.sub(r"[\s()-]", "", str(text or ""))
    if digits.startswith("+91"):
        digits = digits[3:]
    elif digits.startswith("91") and len(digits) == 12:
        digits = digits[2:]
    elif digits.startswith("0") and len(digits) == 11:
        digits = digits[1:]
    if not MOBILE.fullmatch(digits):
        raise ValueError(PHONE_RULE)
    return digits


def phone_label(phone):
    # "9845012345" -> "+91 98450 12345"
    return f"+91 {phone[:5]} {phone[5:]}" if phone else None


def set_phone(session, household_id, text):
    household = get_household(session, household_id)
    household.phone = clean_phone(text)
    session.flush()
    return household


def require_phone(session, household_id):
    household = get_household(session, household_id)
    if not household.phone:
        raise NoPhoneError(NO_PHONE)
    return household.phone


def require_store(session, household_id, store):
    # Refuse store work (a cart, an order) for a store the household does not order from
    chosen = get_household(session, household_id).store
    if chosen != store:
        raise OtherStoreError(
            f"Your household orders from {STORES[chosen]} now, so nothing goes to "
            f"{STORES[store]}. Switch to {STORES[store]} in the store menu to use it."
        )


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
    if changes.get("phone") is not None:
        changes["phone"] = clean_phone(changes["phone"])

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
