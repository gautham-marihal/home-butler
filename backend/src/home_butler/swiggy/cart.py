"""Building the Swiggy cart from the plan and showing it for review.

`update_cart` replaces the whole cart, so the full list is always sent. The review keeps a
fingerprint of what the household saw (items, quantities, total, address); checkout later
refuses a live cart that no longer matches it.
"""

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.db.models import CheckoutStatus, SwiggyCheckout
from home_butler.pantry.plan import build_plan
from home_butler.swiggy.accounts import get_account, instamart, require_address
from home_butler.swiggy.catalog import money, preferred_products
from home_butler.swiggy.gateway import SwiggyGateway
from home_butler.swiggy.tools import SwiggyToolError

# A checkout in one of these is not finished: no new cart until the household settles it.
UNSETTLED = (CheckoutStatus.PLACING, CheckoutStatus.UNKNOWN, CheckoutStatus.AWAITING_PAYMENT)


@dataclass(frozen=True)
class CartLineIn:
    spin_id: str
    sku_id: str
    quantity: int


@dataclass(frozen=True)
class PlannedLine:
    item_id: int
    item_name: str
    product_name: str
    packs: int
    pack_amount: float


@dataclass
class CartReview:
    checkout_id: int | None  # None when there was nothing to put in the cart
    address_label: str | None
    lines: list[dict[str, Any]]
    bill: list[dict[str, str]]
    to_pay: str | None  # Swiggy's text, shown as given
    total_paise: int | None
    warnings: list[str] = field(default_factory=list)
    not_linked: list[str] = field(default_factory=list)  # plan items with no Swiggy product


def get_checkout(session: Session, checkout_id: int) -> SwiggyCheckout:
    checkout = session.get(SwiggyCheckout, checkout_id)
    if checkout is None:
        raise NotFoundError(f"Swiggy checkout {checkout_id} not found")
    return checkout


def refuse_if_unsettled(session: Session, household_id: int) -> None:
    open_one = session.scalar(
        select(SwiggyCheckout).where(
            SwiggyCheckout.household_id == household_id, SwiggyCheckout.status.in_(UNSETTLED)
        )
    )
    if open_one is not None:
        raise ConflictError(
            f"Order attempt {open_one.id} is not settled ({open_one.status}); "
            "settle it before building a new cart"
        )


def plan_lines(
    session: Session, household_id: int, *, today: date, cover_days: int | None
) -> tuple[list[PlannedLine], list[str]]:
    """What the plan says to buy, in packs of each item's preferred Swiggy product.

    Starts from the exact shortfall, not the plan's amount rounded to the item's own packs,
    so the amount is rounded once, to the pack Swiggy sells.
    """
    products = preferred_products(session, household_id)
    planned: list[PlannedLine] = []
    not_linked: list[str] = []
    for status in build_plan(session, household_id, today, cover_days):
        if status.line is None or status.line.shortfall <= 0:
            continue
        product = products.get(status.item_id)
        if product is None:
            not_linked.append(status.name)
            continue
        packs = math.ceil(round(status.line.shortfall / product.pack_amount, 9))
        planned.append(
            PlannedLine(status.item_id, status.name, product.name, packs, product.pack_amount)
        )
    return planned, not_linked


def fingerprint(cart: dict[str, Any], address_id: str) -> str:
    items = sorted(
        (str(line.get("spinId")), int(line.get("quantity") or 0))
        for line in cart.get("items") or []
    )
    to_pay = (cart.get("billBreakdown") or {}).get("toPay") or {}
    payload = {"address": address_id, "items": items, "to_pay": to_pay.get("value")}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def cart_warnings(cart: dict[str, Any], update_answer: dict[str, Any] | None = None) -> list[str]:
    """Everything Swiggy flagged; the docs ask to check these before checkout."""
    warnings: list[str] = []
    if cart.get("addressWarning"):
        warnings.append(str(cart["addressWarning"]))
    cart_warning = cart.get("cartWarning")
    if isinstance(cart_warning, dict) and cart_warning.get("message"):
        warnings.append(str(cart_warning["message"]))
    for line in cart.get("unserviceableItems") or []:
        warnings.append(f"Not deliverable here: {line.get('itemName')}")
    for line in (update_answer or {}).get("removedOutOfStockItems") or []:
        warnings.append(f"Out of stock, removed: {line.get('itemName')}")
    for line in (update_answer or {}).get("reducedQuantityItems") or []:
        reason = f" ({line['reason']})" if line.get("reason") else ""
        warnings.append(
            f"{line.get('itemName')}: {line.get('cappedQuantity')} instead of "
            f"{line.get('requestedQuantity')}{reason}"
        )
    return warnings


def review_lines(
    cart: dict[str, Any], by_spin: dict[str, PlannedLine | dict[str, Any]]
) -> list[dict[str, Any]]:
    lines = []
    for line in cart.get("items") or []:
        spin_id = str(line.get("spinId"))
        planned = by_spin.get(spin_id)
        item_id = planned.item_id if isinstance(planned, PlannedLine) else None
        pack_amount = planned.pack_amount if isinstance(planned, PlannedLine) else None
        lines.append(
            {
                "spin_id": spin_id,
                "sku_id": str(line.get("skuId")),
                "name": line.get("itemName"),
                "variant": line.get("itemVariant"),
                "quantity": int(line.get("quantity") or 0),
                "in_stock": bool(line.get("isInStockAndAvailable", True)),
                "mrp_paise": money(line.get("mrp")),
                "price_paise": money(line.get("discountedFinalPrice")),
                "item_id": item_id,
                "pack_amount": pack_amount,
            }
        )
    return lines


async def build_cart(
    session: Session,
    gateway: SwiggyGateway,
    household_id: int,
    *,
    now: datetime,
    today: date,
    lines: list[CartLineIn] | None = None,
    cover_days: int | None = None,
) -> CartReview:
    """Fill the Swiggy cart (from the plan unless `lines` are given) and return the review."""
    account = get_account(session, household_id)
    address_id = require_address(account)
    refuse_if_unsettled(session, household_id)

    not_linked: list[str] = []
    by_spin: dict[str, PlannedLine | dict[str, Any]] = {}
    if lines is None:
        planned, not_linked = plan_lines(session, household_id, today=today, cover_days=cover_days)
        products = preferred_products(session, household_id)
        items = []
        for line in planned:
            product = products[line.item_id]
            assert product.spin_id is not None and product.sku_id is not None
            items.append(
                {"spinId": product.spin_id, "skuId": product.sku_id, "quantity": line.packs}
            )
            by_spin[product.spin_id] = line
    else:
        if any(line.quantity < 1 for line in lines):
            raise ValueError("Quantities must be at least 1")
        items = [
            {"spinId": line.spin_id, "skuId": line.sku_id, "quantity": line.quantity}
            for line in lines
        ]
        products = preferred_products(session, household_id)
        for product in products.values():
            if product.spin_id is not None:
                by_spin[product.spin_id] = PlannedLine(
                    product.item_id, product.item.name, product.name, 0, product.pack_amount
                )

    if not items:
        return CartReview(None, account.address_label, [], [], None, None, [], not_linked)

    async with instamart(session, gateway, household_id, now=now) as im:
        answer = await im.call("update_cart", {"selectedAddressId": address_id, "items": items})
        cart = (await im.call("get_cart", {})).data

    if cart.get("cartAbsent"):
        raise SwiggyToolError(cart.get("cartAbsentReason") or "Swiggy has no cart to show")
    bill = cart.get("billBreakdown") or {}
    to_pay = (bill.get("toPay") or {}).get("value")
    total = money(to_pay)
    if total is None:
        raise SwiggyToolError("Could not read the amount to pay from Swiggy's cart")

    session.execute(
        update(SwiggyCheckout)
        .where(
            SwiggyCheckout.household_id == household_id,
            SwiggyCheckout.status == CheckoutStatus.REVIEWED,
        )
        .values(status=CheckoutStatus.SUPERSEDED)
    )
    reviewed = review_lines(cart, by_spin)
    checkout = SwiggyCheckout(
        household_id=household_id,
        status=CheckoutStatus.REVIEWED,
        address_id=address_id,
        fingerprint=fingerprint(cart, address_id),
        total_paise=total,
        lines=reviewed,
        created_at=now,
        updated_at=now,
    )
    session.add(checkout)
    session.flush()
    return CartReview(
        checkout_id=checkout.id,
        address_label=account.address_label,
        lines=reviewed,
        bill=[
            {"label": str(row.get("label")), "value": str(row.get("value"))}
            for row in bill.get("lineItems") or []
        ],
        to_pay=str(to_pay),
        total_paise=total,
        warnings=cart_warnings(cart, answer.data if isinstance(answer.data, dict) else None),
        not_linked=not_linked,
    )
