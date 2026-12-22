from fastapi import APIRouter, Query, Response, status

from home_butler.api.deps import NowDep, SessionDep
from home_butler.api.schemas import (
    AliasIn,
    AliasOut,
    ConfirmEstimatesIn,
    EstimateIn,
    ItemIn,
    ItemOut,
    ItemUpdate,
    PackAnswerIn,
    PendingEstimateOut,
    StockEventIn,
    StockEventOut,
)
from home_butler.core.errors import NotFoundError
from home_butler.households.service import household_today, residents
from home_butler.pantry import estimates, items
from home_butler.pantry.usage import DAYS_PER_MONTH

router = APIRouter(tags=["items"])


# --------------------------------------------------
# 1. ITEMS
# --------------------------------------------------


@router.get("/households/{household_id}/items", response_model=list[ItemOut])
def list_items(household_id: int, session: SessionDep):
    return items.list_items(session, household_id)


@router.get("/households/{household_id}/items/lookup", response_model=ItemOut)
def find_item(household_id: int, session: SessionDep, name: str = Query(min_length=1)):
    # Find an item by its name or any of its other names
    item = items.find_item(session, household_id, name)
    if item is None:
        raise NotFoundError(f"No item called {name!r}")
    return item


@router.post(
    "/households/{household_id}/items", status_code=status.HTTP_201_CREATED, response_model=ItemOut
)
def add_item(household_id: int, body: ItemIn, session: SessionDep):
    return items.add_item(session, household_id, **body.model_dump())


@router.get("/items/{item_id}", response_model=ItemOut)
def get_item(item_id: int, session: SessionDep):
    return items.get_item(session, item_id)


@router.patch("/items/{item_id}", response_model=ItemOut)
def update_item(item_id: int, body: ItemUpdate, session: SessionDep):
    return items.update_item(session, item_id, **body.model_dump(exclude_unset=True))


@router.delete("/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(item_id: int, session: SessionDep):
    items.delete_item(session, item_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/items/{item_id}/aliases", status_code=status.HTTP_201_CREATED, response_model=AliasOut
)
def add_alias(item_id: int, body: AliasIn, session: SessionDep):
    return items.add_alias(session, item_id, body.alias)


@router.delete("/aliases/{alias_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_alias(alias_id: int, session: SessionDep):
    items.delete_alias(session, alias_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------
# 2. STOCK READINGS AND RESTOCKS
# --------------------------------------------------


@router.get("/items/{item_id}/stock-events", response_model=list[StockEventOut])
def list_stock_events(item_id: int, session: SessionDep):
    return items.list_stock_events(session, item_id)


@router.post(
    "/items/{item_id}/stock-events",
    status_code=status.HTTP_201_CREATED,
    response_model=StockEventOut,
)
def record_stock(item_id: int, body: StockEventIn, session: SessionDep):
    return items.record_stock(session, item_id, **body.model_dump())


@router.delete("/stock-events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_stock_event(event_id: int, session: SessionDep):
    items.delete_stock_event(session, event_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --------------------------------------------------
# 3. STARTING ESTIMATES
# --------------------------------------------------


@router.put("/items/{item_id}/pack-lasts", response_model=ItemOut)
def answer_pack_lasts(item_id: int, body: PackAnswerIn, session: SessionDep, now: NowDep):
    item = items.get_item(session, item_id)
    today = household_today(session, item.household_id, now)
    return estimates.apply_pack_answer(
        session, item_id, body.pack_amount, body.unit, body.lasts_days, on=today
    )


@router.put("/items/{item_id}/estimate", response_model=ItemOut)
def set_estimate(item_id: int, body: EstimateIn, session: SessionDep, now: NowDep):
    item = items.get_item(session, item_id)
    return estimates.set_estimate(
        session,
        item_id,
        monthly_amount=body.monthly_amount,
        unit=body.unit,
        basis=body.basis,
        on=household_today(session, item.household_id, now),
    )


@router.get("/households/{household_id}/estimates/pending")
def pending_estimates(household_id: int, session: SessionDep) -> list[PendingEstimateOut]:
    people = residents(session, household_id)

    out = []
    for item in estimates.pending_estimates(session, household_id):
        daily = (item.estimated_rate or 0.0) * estimates.users_of(item, people)

        pack_lasts_days = None
        if item.pack_size and daily > 0:
            pack_lasts_days = item.pack_size / daily

        out.append(
            PendingEstimateOut(
                item_id=item.id,
                name=item.name,
                unit=item.unit,
                basis=item.estimate_basis,
                household_monthly_amount=daily * DAYS_PER_MONTH,
                pack_lasts_days=pack_lasts_days,
            )
        )
    return out


@router.post("/households/{household_id}/estimates/confirm", response_model=list[ItemOut])
def confirm_estimates(
    household_id: int, body: ConfirmEstimatesIn, session: SessionDep, now: NowDep
):
    corrections = []
    for c in body.corrections:
        corrections.append(
            {
                "item_id": c.item_id,
                "pack_amount": c.pack_amount,
                "unit": c.unit,
                "lasts_days": c.lasts_days,
            }
        )

    today = household_today(session, household_id, now)
    return estimates.confirm_estimates(session, household_id, on=today, corrections=corrections)
