from fastapi import APIRouter, Response, status

from home_butler.api.deps import SessionDep
from home_butler.api.schemas import (
    HeadcountChangeIn,
    HeadcountChangeOut,
    HouseholdIn,
    HouseholdOut,
    HouseholdUpdate,
    MemberIn,
    MemberOut,
    MemberUpdate,
)
from home_butler.core.money import to_paise, to_rupees
from home_butler.households import service

router = APIRouter(tags=["households"])


def household_out(h):
    budget = None
    if h.weekly_budget_paise is not None:
        budget = to_rupees(h.weekly_budget_paise)

    return HouseholdOut(
        id=h.id,
        name=h.name,
        timezone=h.timezone,
        order_every_days=h.order_every_days,
        buffer_days=h.buffer_days,
        weekly_budget=budget,
        home_meals_per_day=h.home_meals_per_day,
        staple=h.staple,
        meals_out_per_week=h.meals_out_per_week,
        phone=h.phone,
    )


# --------------------------------------------------
# 1. HOUSEHOLDS
# --------------------------------------------------


@router.post("/households", status_code=status.HTTP_201_CREATED)
def create_household(body: HouseholdIn, session: SessionDep) -> HouseholdOut:
    return household_out(service.create_household(session, body.name, body.timezone))


@router.get("/households/{household_id}")
def get_household(household_id: int, session: SessionDep) -> HouseholdOut:
    return household_out(service.get_household(session, household_id))


@router.patch("/households/{household_id}")
def update_household(household_id: int, body: HouseholdUpdate, session: SessionDep) -> HouseholdOut:
    changes = body.model_dump(exclude_unset=True)

    # The API takes rupees, the database keeps paise
    if "weekly_budget" in changes:
        budget = changes.pop("weekly_budget")
        changes["weekly_budget_paise"] = to_paise(budget) if budget is not None else None

    return household_out(service.update_household(session, household_id, **changes))


# --------------------------------------------------
# 2. MEMBERS
# --------------------------------------------------


@router.get("/households/{household_id}/members", response_model=list[MemberOut])
def list_members(household_id: int, session: SessionDep):
    return service.list_members(session, household_id)


@router.post(
    "/households/{household_id}/members",
    status_code=status.HTTP_201_CREATED,
    response_model=MemberOut,
)
def add_member(household_id: int, body: MemberIn, session: SessionDep):
    return service.add_member(
        session,
        household_id,
        body.name,
        telegram_user_id=body.telegram_user_id,
        age_group=body.age_group,
        diet=body.diet,
    )


@router.patch("/members/{member_id}", response_model=MemberOut)
def update_member(member_id: int, body: MemberUpdate, session: SessionDep):
    return service.update_member(session, member_id, **body.model_dump(exclude_unset=True))


@router.delete("/members/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_member(member_id: int, session: SessionDep):
    service.delete_member(session, member_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------
# 3. GUESTS AND PEOPLE AWAY
# --------------------------------------------------


@router.get("/households/{household_id}/headcount-changes", response_model=list[HeadcountChangeOut])
def list_headcount_changes(household_id: int, session: SessionDep):
    return service.list_headcount_changes(session, household_id)


@router.post(
    "/households/{household_id}/headcount-changes",
    status_code=status.HTTP_201_CREATED,
    response_model=HeadcountChangeOut,
)
def add_headcount_change(household_id: int, body: HeadcountChangeIn, session: SessionDep):
    return service.add_headcount_change(
        session, household_id, start=body.start, end=body.end, delta=body.delta, note=body.note
    )


@router.delete("/headcount-changes/{change_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_headcount_change(change_id: int, session: SessionDep):
    service.delete_headcount_change(session, change_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
