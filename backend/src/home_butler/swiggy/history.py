"""Past Swiggy Instamart orders into spending and the pantry.

`get_orders` covers only the last 15 days and gives item names and pack counts, not pack sizes
or item prices. Lines for linked products restock their items, which is what usage learns from;
the rest wait in `unlinked_names` until the household links them.
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from home_butler.db.models import Purchase, PurchaseSource
from home_butler.households.service import get_household
from home_butler.spending.service import LineInput, record_purchase
from home_butler.swiggy.accounts import instamart
from home_butler.swiggy.catalog import money, product_by_name
from home_butler.swiggy.gateway import SwiggyGateway
from home_butler.swiggy.tools import Instamart

PAGE_SIZE = 20
MILLISECONDS_FROM = 1e11  # epoch numbers this large are in milliseconds
MAX_PAGES = 10


@dataclass
class ImportSummary:
    imported: int = 0
    already_recorded: int = 0
    still_active: int = 0
    cancelled: int = 0
    unreadable: int = 0
    unlinked_names: set[str] = field(default_factory=set)


def order_moment(created_at: object, timezone: str) -> datetime | None:
    """When an order was made; Swiggy's `createdAt` is ISO text or epoch seconds/milliseconds.

    A time with no zone is taken as the household's local time.
    """
    text = str(created_at)
    try:
        if text.replace(".", "", 1).isdigit():
            seconds = float(text)
            if seconds > MILLISECONDS_FROM:
                seconds /= 1000
            return datetime.fromtimestamp(seconds, tz=UTC)
        moment = datetime.fromisoformat(text)
    except (ValueError, OverflowError):
        return None
    if moment.tzinfo is None:
        return moment.replace(tzinfo=ZoneInfo(timezone))
    return moment


def order_day(created_at: object, timezone: str) -> date | None:
    """The household's local date of an order."""
    moment = order_moment(created_at, timezone)
    return None if moment is None else moment.astimezone(ZoneInfo(timezone)).date()


def is_cancelled(order: dict[str, Any]) -> bool:
    statuses = (order.get(key) for key in ("status", "currentStatus", "historyStatus"))
    return any("cancel" in str(status).lower() for status in statuses if status)


def order_total(order: dict[str, Any]) -> int | None:
    bill = order.get("billDetails")
    grand = bill.get("grandTotal") if isinstance(bill, dict) else None
    return money(grand if grand is not None else order.get("totalAmount"))


async def fetch_orders(im: Instamart, max_pages: int) -> list[dict[str, Any]]:
    """Swiggy's recent orders, newest first, one page after another."""
    orders: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(max_pages):
        args: dict[str, Any] = {"count": PAGE_SIZE}
        if cursor:
            args["cursor"] = cursor
        data = (await im.call("get_orders", args)).data
        orders.extend(data.get("orders") or [])
        cursor = data.get("nextCursor")
        if not data.get("hasMore") or not cursor:
            break
    return orders


async def import_orders(
    session: Session, gateway: SwiggyGateway, household_id: int, *, now: datetime
) -> ImportSummary:
    household = get_household(session, household_id)
    known = set(
        session.scalars(
            select(Purchase.external_id).where(
                Purchase.household_id == household_id, Purchase.source == PurchaseSource.SWIGGY
            )
        )
    )
    summary = ImportSummary()
    async with instamart(session, gateway, household_id, now=now) as im:
        orders = await fetch_orders(im, MAX_PAGES)

    for order in orders:
        order_id = str(order.get("orderId") or "")
        if not order_id or order_id in known:
            summary.already_recorded += bool(order_id)
            continue
        if order.get("isActive"):
            summary.still_active += 1  # imported once delivered
            continue
        if is_cancelled(order):
            summary.cancelled += 1
            continue
        day = order_day(order.get("createdAt"), household.timezone)
        total = order_total(order)
        if day is None or total is None:
            summary.unreadable += 1
            continue
        lines = []
        for raw in order.get("items") or []:
            name = str(raw.get("name") or "").strip()
            if not name:
                continue
            quantity = raw.get("quantity")
            packs = float(quantity) if isinstance(quantity, int | float) else None
            product = product_by_name(session, household_id, name)
            if product is None:
                summary.unlinked_names.add(name)
            restock = product if product is not None and packs is not None else None
            lines.append(
                LineInput(
                    description=name,
                    price_paise=None,  # get_orders gives only the order total
                    item_id=product.item_id if product else None,
                    amount=packs * restock.pack_amount if restock and packs else None,
                    unit=restock.item.unit.value if restock else None,
                    packs=packs,
                )
            )
        record_purchase(
            session,
            household_id,
            source=PurchaseSource.SWIGGY,
            bought_on=day,
            total_paise=total,
            lines=lines,
            store=str(order.get("storeName") or "Swiggy Instamart"),
            external_id=order_id,
        )
        known.add(order_id)
        summary.imported += 1
    return summary
