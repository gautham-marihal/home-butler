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
from home_butler.db.models import Item, ItemAlias, StockEvent
from home_butler.households.service import household_today, residents
from home_butler.pantry import estimates, items
from home_butler.pantry.usage import DAYS_PER_MONTH

router = APIRouter(tags=["items"])


@router.get("/households/{household_id}/items", response_model=list[ItemOut])
def list_items(household_id: int, session: SessionDep) -> list[Item]:
    return items.list_items(session, household_id)


@router.get("/households/{household_id}/items/lookup", response_model=ItemOut)
def find_item(household_id: int, session: SessionDep, name: str = Query(min_length=1)) -> Item:
    """Find an item by its name or any of its other names."""
    item = items.find_item(session, household_id, name)
    if item is None:
        raise NotFoundError(f"No item called {name!r}")
    return item


@router.post(
    "/households/{household_id}/items", status_code=status.HTTP_201_CREATED, response_model=ItemOut
)
def add_item(household_id: int, body: ItemIn, session: SessionDep) -> Item:
    return items.add_item(session, household_id, **body.model_dump())


@router.get("/items/{item_id}", response_model=ItemOut)
def get_item(item_id: int, session: SessionDep) -> Item:
    return items.get_item(session, item_id)


@router.patch("/items/{item_id}", response_model=ItemOut)
def update_item(item_id: int, body: ItemUpdate, session: SessionDep) -> Item:
    return items.update_item(session, item_id, **body.model_dump(exclude_unset=True))


@router.delete("/items/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(item_id: int, session: SessionDep) -> Response:
    items.delete_item(session, item_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/items/{item_id}/aliases", status_code=status.HTTP_201_CREATED, response_model=AliasOut
)
def add_alias(item_id: int, body: AliasIn, session: SessionDep) -> ItemAlias:
    return items.add_alias(session, item_id, body.alias)


@router.delete("/aliases/{alias_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_alias(alias_id: int, session: SessionDep) -> Response:
    items.delete_alias(session, alias_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Stock


@router.get("/items/{item_id}/stock-events", response_model=list[StockEventOut])
def list_stock_events(item_id: int, session: SessionDep) -> list[StockEvent]:
    return items.list_stock_events(session, item_id)


@router.post(
    "/items/{item_id}/stock-events",
    status_code=status.HTTP_201_CREATED,
    response_model=StockEventOut,
)
def record_stock(item_id: int, body: StockEventIn, session: SessionDep) -> StockEvent:
    return items.record_stock(session, item_id, **body.model_dump())


@router.delete("/stock-events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_stock_event(event_id: int, session: SessionDep) -> Response:
    items.delete_stock_event(session, event_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Starting estimates


@router.put("/items/{item_id}/pack-lasts", response_model=ItemOut)
def answer_pack_lasts(item_id: int, body: PackAnswerIn, session: SessionDep, now: NowDep) -> Item:
    item = items.get_item(session, item_id)
    answer = estimates.PackAnswer(item_id, body.pack_amount, body.unit, body.lasts_days)
    return estimates.apply_pack_answer(
        session, answer, on=household_today(session, item.household_id, now)
    )


@router.put("/items/{item_id}/estimate", response_model=ItemOut)
def set_estimate(item_id: int, body: EstimateIn, session: SessionDep, now: NowDep) -> Item:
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
    out: list[PendingEstimateOut] = []
    for i in estimates.pending_estimates(session, household_id):
        daily = (i.estimated_rate or 0.0) * estimates.users_of(i, people)
        out.append(
            PendingEstimateOut(
                item_id=i.id,
                name=i.name,
                unit=i.unit,
                basis=i.estimate_basis,
                household_monthly_amount=daily * DAYS_PER_MONTH,
                pack_lasts_days=i.pack_size / daily if i.pack_size and daily > 0 else None,
            )
        )
    return out


@router.post("/households/{household_id}/estimates/confirm", response_model=list[ItemOut])
def confirm_estimates(
    household_id: int, body: ConfirmEstimatesIn, session: SessionDep, now: NowDep
) -> list[Item]:
    corrections = [
        estimates.PackAnswer(c.item_id, c.pack_amount, c.unit, c.lasts_days)
        for c in body.corrections
    ]
    return estimates.confirm_estimates(
        session, household_id, corrections, on=household_today(session, household_id, now)
    )
