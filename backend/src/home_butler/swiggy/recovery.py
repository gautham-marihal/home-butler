"""After Swiggy's answer to a checkout was lost: which recent orders could be that one.

Swiggy's docs say to check `get_orders` after an unclear checkout instead of sending it again.
This only reads: it lists the orders made around the time the attempt went out and says how
each compares with it. The household decides, then settles the attempt.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from home_butler.core.errors import ConflictError
from home_butler.core.text import name_key
from home_butler.db.models import CheckoutStatus, SwiggyCheckout
from home_butler.households.service import get_household
from home_butler.swiggy.accounts import instamart
from home_butler.swiggy.checkout import claimed_order_ids, household_checkout
from home_butler.swiggy.gateway import SwiggyGateway
from home_butler.swiggy.history import fetch_orders, is_cancelled, order_moment, order_total

# Either side of the moment the attempt went out; Swiggy's clock and ours may differ a little.
MATCH_WINDOW = timedelta(minutes=15)
LOOKUP_PAGES = 3  # newest first; the attempt is recent, so the first pages hold it
UNCLEAR = (CheckoutStatus.PLACING, CheckoutStatus.UNKNOWN)


@dataclass(frozen=True)
class OrderLine:
    name: str
    quantity: float | None


@dataclass(frozen=True)
class PossibleOrder:
    order_id: str
    created_at: datetime
    minutes_apart: int
    status_text: str | None  # Swiggy's own words
    cancelled: bool
    total_paise: int | None
    lines: list[OrderLine]
    same_order_id: bool  # Swiggy gave this id before the answer was lost
    same_total: bool
    same_items: bool  # the same names and pack counts as the reviewed cart

    @property
    def likely(self) -> bool:
        return self.same_order_id or (self.same_total and self.same_items)


def _quantity(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) else None


def _counts(pairs: list[tuple[str, float | None]]) -> dict[str, float | None]:
    return {name_key(name): quantity for name, quantity in pairs if name.strip()}


def compare(
    order: dict[str, Any], checkout: SwiggyCheckout, *, sent_at: datetime, timezone: str
) -> PossibleOrder | None:
    """How one of Swiggy's orders compares with the attempt; None when it is outside the window."""
    order_id = str(order.get("orderId") or "")
    created_at = order_moment(order.get("createdAt"), timezone)
    if not order_id or created_at is None or abs(created_at - sent_at) > MATCH_WINDOW:
        return None
    lines = [
        OrderLine(str(raw.get("name") or "").strip(), _quantity(raw.get("quantity")))
        for raw in order.get("items") or []
        if str(raw.get("name") or "").strip()
    ]
    reviewed = _counts(
        [(str(line.get("name") or ""), _quantity(line.get("quantity"))) for line in checkout.lines]
    )
    total = order_total(order)
    status = order.get("currentStatus") or order.get("status")
    return PossibleOrder(
        order_id=order_id,
        created_at=created_at,
        minutes_apart=round(abs(created_at - sent_at).total_seconds() / 60),
        status_text=str(status) if status else None,
        cancelled=is_cancelled(order),
        total_paise=total,
        lines=lines,
        same_order_id=order_id in (checkout.order_ids or []),
        same_total=total is not None and total == checkout.total_paise,
        same_items=bool(reviewed)
        and _counts([(line.name, line.quantity) for line in lines]) == reviewed,
    )


async def possible_orders(
    session: Session, gateway: SwiggyGateway, household_id: int, checkout_id: int, *, now: datetime
) -> list[PossibleOrder]:
    """Recent Swiggy orders that could be this unclear attempt, likely ones first."""
    checkout = household_checkout(session, household_id, checkout_id)
    if checkout.status not in UNCLEAR:
        raise ConflictError(f"This order is {checkout.status}; its outcome is already known")
    sent_at = checkout.placing_at or checkout.created_at
    timezone = get_household(session, household_id).timezone
    taken = claimed_order_ids(session, household_id, besides=checkout.id)

    async with instamart(session, gateway, household_id, now=now) as im:
        orders = await fetch_orders(im, LOOKUP_PAGES)

    found = [
        match
        for order in orders
        if str(order.get("orderId") or "") not in taken
        and (match := compare(order, checkout, sent_at=sent_at, timezone=timezone)) is not None
    ]
    return sorted(found, key=lambda m: (not m.likely, m.minutes_apart))
