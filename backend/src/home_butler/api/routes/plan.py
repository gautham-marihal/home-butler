from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from home_butler.api.deps import NowDep, SessionDep
from home_butler.api.schemas import PlanLineOut
from home_butler.households.service import household_today
from home_butler.pantry.plan import build_plan

router = APIRouter(tags=["plan"])


@router.get("/households/{household_id}/plan")
def get_plan(
    household_id: int,
    session: SessionDep,
    now: NowDep,
    cover_days: Annotated[
        int | None, Query(ge=1, le=60, description="Default: the household's order schedule")
    ] = None,
    today: Annotated[
        date | None, Query(description="Default: today where the household is")
    ] = None,
) -> list[PlanLineOut]:
    day = today or household_today(session, household_id, now)
    return [
        PlanLineOut(
            item_id=s.item_id,
            name=s.name,
            category=s.category,
            unit=s.unit,
            per_person=s.per_person,
            stock=s.stock,
            rate_per_day=s.rate.rate_per_person_day if s.rate else None,
            rate_source=s.rate.source if s.rate else None,
            days_left=s.days_left,
            cover_days=s.cover_days,
            need=s.line.need if s.line else None,
            order_amount=s.line.order_amount if s.line else None,
            packs=s.line.packs if s.line else None,
            awaiting_confirmation=s.awaiting_confirmation,
            estimate_basis=s.estimate_basis,
            check_due=s.check_due,
            needs_info=s.needs_info,
        )
        for s in build_plan(session, household_id, day, cover_days)
    ]
