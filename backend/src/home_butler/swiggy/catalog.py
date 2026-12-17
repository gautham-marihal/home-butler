"""Swiggy products: finding them, and linking them to pantry items with their pack size."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.core.money import to_paise
from home_butler.core.text import name_key
from home_butler.db.models import (
    Purchase,
    PurchaseLine,
    PurchaseSource,
    StockEvent,
    StockEventKind,
    SwiggyProduct,
)
from home_butler.pantry.items import get_item, in_item_unit
from home_butler.pantry.units import BaseUnit
from home_butler.swiggy.accounts import get_account, instamart, require_address
from home_butler.swiggy.gateway import SwiggyGateway
from home_butler.swiggy.packs import parse_pack


@dataclass(frozen=True)
class ProductChoice:
    """One variant (pack size) of a Swiggy product, as search or go-to items return it."""

    spin_id: str
    sku_id: str
    name: str
    brand: str | None
    size: str | None  # Swiggy's own text, e.g. "500 ml"
    pack_amount: float | None  # in base units, when the size text could be read
    pack_unit: BaseUnit | None
    price_paise: int | None
    mrp_paise: int | None
    in_stock: bool
    max_quantity: int | None


def money(value: Any) -> int | None:
    """Swiggy's rupee amounts (numbers or text such as "₹245.50") in paise."""
    if isinstance(value, bool) or value is None:
        return None
    text = str(value).replace("₹", "").replace(",", "").strip()
    try:
        return to_paise(Decimal(text))
    except (InvalidOperation, ValueError):
        return None


def product_choices(data: Any) -> list[ProductChoice]:
    choices: list[ProductChoice] = []
    products = data.get("products") if isinstance(data, dict) else None
    for product in products or []:
        for variant in product.get("variations") or []:
            spin_id, sku_id = variant.get("spinId"), variant.get("skuId")
            if not spin_id or not sku_id:
                continue
            size = variant.get("quantityDescription")
            pack = parse_pack(size)
            price = variant.get("price") or {}
            choices.append(
                ProductChoice(
                    spin_id=str(spin_id),
                    sku_id=str(sku_id),
                    name=variant.get("displayName") or product.get("displayName") or "",
                    brand=variant.get("brandName") or product.get("brand"),
                    size=size,
                    pack_amount=pack.amount if pack else None,
                    pack_unit=pack.unit if pack else None,
                    price_paise=money(price.get("offerPrice")),
                    mrp_paise=money(price.get("mrp")),
                    in_stock=bool(variant.get("isInStockAndAvailable")),
                    max_quantity=variant.get("maxQuantity"),
                )
            )
    return choices


async def search(
    session: Session,
    gateway: SwiggyGateway,
    item_id: int,
    *,
    query: str | None,
    now: datetime,
) -> list[ProductChoice]:
    """Swiggy products for a pantry item, at the household's delivery address."""
    item = get_item(session, item_id)
    address_id = require_address(get_account(session, item.household_id))
    async with instamart(session, gateway, item.household_id, now=now) as im:
        result = await im.call(
            "search_products", {"query": (query or item.name).strip(), "addressId": address_id}
        )
    return product_choices(result.data)


async def go_to_items(
    session: Session, gateway: SwiggyGateway, household_id: int, *, now: datetime
) -> list[ProductChoice]:
    """What the household orders often on Swiggy: one call instead of many searches."""
    address_id = require_address(get_account(session, household_id))
    async with instamart(session, gateway, household_id, now=now) as im:
        result = await im.call("your_go_to_items", {"addressId": address_id})
    return product_choices(result.data)


def get_product(session: Session, product_id: int) -> SwiggyProduct:
    product = session.get(SwiggyProduct, product_id)
    if product is None:
        raise NotFoundError(f"Swiggy product {product_id} not found")
    return product


def list_products(session: Session, item_id: int) -> list[SwiggyProduct]:
    get_item(session, item_id)
    return list(
        session.scalars(
            select(SwiggyProduct)
            .where(SwiggyProduct.item_id == item_id)
            .order_by(SwiggyProduct.preferred.desc(), SwiggyProduct.name)
        )
    )


def link_product(
    session: Session,
    item_id: int,
    *,
    name: str,
    pack_amount: float,
    pack_unit: str,
    spin_id: str | None = None,
    sku_id: str | None = None,
) -> tuple[SwiggyProduct, int]:
    """Link a Swiggy product to an item. Returns the link and how many past lines it restocked.

    A product picked from search (with spin and SKU ids) becomes the one carts use.
    """
    item = get_item(session, item_id)
    if (spin_id is None) != (sku_id is None):
        raise ValueError("Give both spin_id and sku_id, or neither")
    amount = in_item_unit(item, pack_amount, pack_unit).amount
    if amount <= 0:
        raise ValueError("Pack size must be more than zero")
    key = name_key(name)
    product = session.scalar(
        select(SwiggyProduct).where(
            SwiggyProduct.household_id == item.household_id, SwiggyProduct.name_key == key
        )
    )
    if product is not None and product.item_id != item.id:
        raise ConflictError(f"{name} is already linked to {product.item.name}; unlink it first")
    if product is None:
        product = SwiggyProduct(household_id=item.household_id, item_id=item.id, name_key=key)
        session.add(product)
    product.name = name.strip()
    product.pack_amount = amount
    if spin_id is not None:
        product.spin_id, product.sku_id = spin_id, sku_id
        for other in list_products(session, item.id):
            other.preferred = False
        product.preferred = True
    session.flush()
    return product, _restock_past_lines(session, product)


def _restock_past_lines(session: Session, product: SwiggyProduct) -> int:
    """Swiggy lines bought before the link now count for the item (usage learns from them)."""
    lines = session.scalars(
        select(PurchaseLine)
        .join(Purchase)
        .where(
            Purchase.household_id == product.household_id,
            Purchase.source == PurchaseSource.SWIGGY,
            PurchaseLine.item_id.is_(None),
            PurchaseLine.packs.is_not(None),
        )
    )
    count = 0
    for line in lines:
        if name_key(line.description) != product.name_key or line.packs is None:
            continue
        amount = line.packs * product.pack_amount
        line.item_id = product.item_id
        line.category = line.category or product.item.category
        line.amount = amount
        line.stock_events.append(
            StockEvent(
                item=product.item,
                kind=StockEventKind.RESTOCK,
                day=line.purchase.bought_on,
                amount=amount,
                source=PurchaseSource.SWIGGY.value,
            )
        )
        count += 1
    session.flush()
    return count


def unlink_product(session: Session, product_id: int) -> None:
    """Remove a link. Restocks already made from past orders stay (they did happen)."""
    session.delete(get_product(session, product_id))
    session.flush()


def preferred_products(session: Session, household_id: int) -> dict[int, SwiggyProduct]:
    """Item id -> the product its carts use."""
    products = session.scalars(
        select(SwiggyProduct).where(
            SwiggyProduct.household_id == household_id,
            SwiggyProduct.preferred.is_(True),
            SwiggyProduct.spin_id.is_not(None),
        )
    )
    return {product.item_id: product for product in products}


def product_by_name(session: Session, household_id: int, name: str) -> SwiggyProduct | None:
    return session.scalar(
        select(SwiggyProduct).where(
            SwiggyProduct.household_id == household_id,
            SwiggyProduct.name_key == name_key(name),
        )
    )


@dataclass(frozen=True)
class UnlinkedName:
    name: str
    lines: int  # how many order lines carry it
    packs: float


def unlinked_names(session: Session, household_id: int) -> list[UnlinkedName]:
    """Swiggy products bought but not linked to an item yet, most bought first."""
    rows = session.execute(
        select(PurchaseLine.description, func.count(), func.sum(PurchaseLine.packs))
        .join(Purchase)
        .where(
            Purchase.household_id == household_id,
            Purchase.source == PurchaseSource.SWIGGY,
            PurchaseLine.item_id.is_(None),
        )
        .group_by(PurchaseLine.description)
        .order_by(func.count().desc(), PurchaseLine.description)
    )
    return [UnlinkedName(name, count, float(packs or 0)) for name, count, packs in rows]
