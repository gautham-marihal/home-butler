from datetime import date

from fastapi import APIRouter, Query, Response, status

from home_butler.api.deps import NowDep, SessionDep
from home_butler.api.schemas import PurchaseIn, PurchaseLineOut, PurchaseOut, WeekSpendOut
from home_butler.core.money import to_paise, to_rupees
from home_butler.households.service import household_today
from home_butler.spending import service

router = APIRouter(tags=["spending"])


def purchase_out(p):
    lines = []
    for line in p.lines:
        price = None
        if line.price_paise is not None:
            price = to_rupees(line.price_paise)

        lines.append(
            PurchaseLineOut(
                id=line.id,
                item_id=line.item_id,
                description=line.description,
                category=line.category,
                amount=line.amount,
                price=price,
            )
        )

    return PurchaseOut(
        id=p.id,
        household_id=p.household_id,
        source=p.source,
        external_id=p.external_id,
        store=p.store,
        bought_on=p.bought_on,
        total=to_rupees(p.total_paise),
        lines=lines,
    )


# --------------------------------------------------
# 1. PURCHASES
# --------------------------------------------------


@router.post("/households/{household_id}/purchases", status_code=status.HTTP_201_CREATED)
def record_purchase(household_id: int, body: PurchaseIn, session: SessionDep) -> PurchaseOut:
    lines = []
    for line in body.lines:
        lines.append(
            {
                "description": line.description,
                "price_paise": to_paise(line.price),
                "item_id": line.item_id,
                "amount": line.amount,
                "unit": line.unit,
                "category": line.category,
            }
        )

    purchase = service.record_purchase(
        session,
        household_id,
        source=body.source,
        bought_on=body.bought_on,
        total_paise=to_paise(body.total),
        store=body.store,
        external_id=body.external_id,
        lines=lines,
    )
    return purchase_out(purchase)


@router.get("/households/{household_id}/purchases")
def list_purchases(
    household_id: int,
    session: SessionDep,
    start: date | None = None,
    end: date | None = None,
) -> list[PurchaseOut]:
    purchases = service.list_purchases(session, household_id, start, end)
    return [purchase_out(p) for p in purchases]


@router.get("/purchases/{purchase_id}")
def get_purchase(purchase_id: int, session: SessionDep) -> PurchaseOut:
    return purchase_out(service.get_purchase(session, purchase_id))


@router.delete("/purchases/{purchase_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_purchase(purchase_id: int, session: SessionDep):
    service.delete_purchase(session, purchase_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------
# 2. WEEKLY SPENDING
# --------------------------------------------------


@router.get("/households/{household_id}/spending")
def weekly_spending(
    household_id: int,
    session: SessionDep,
    now: NowDep,
    weeks: int = Query(default=4, ge=1, le=52),
) -> list[WeekSpendOut]:
    today = household_today(session, household_id, now)

    out = []
    for w in service.weekly_spending(session, household_id, today=today, weeks=weeks):
        by_category = {}
        for category, paise in sorted(w["by_category"].items()):
            by_category[category] = to_rupees(paise)

        budget = None
        if w["budget_paise"] is not None:
            budget = to_rupees(w["budget_paise"])

        out.append(
            WeekSpendOut(
                week_start=w["week_start"],
                total=to_rupees(w["total_paise"]),
                by_category=by_category,
                budget=budget,
                over_budget=w["over_budget"],
            )
        )
    return out
