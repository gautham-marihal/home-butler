from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from sqlalchemy import func, select

from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.core.money import to_paise
from home_butler.core.text import name_key
from home_butler.db.models import (
    Purchase,
    PurchaseLine,
    PurchaseSource,
    SwiggyProduct,
)
from home_butler.pantry.items import get_item, in_item_unit
from home_butler.pantry.packs import parse_pack
from home_butler.spending.service import restock_past_lines as restock_lines
from home_butler.swiggy.accounts import get_account, instamart, require_address

SWIGGY_IMAGES = "https://media-assets.swiggy.com/swiggy/image/upload/"
CARD_IMAGE = "fl_lossy,f_auto,q_auto,w_400/"  # 400 px wide: sharp on a phone's card

# --------------------------------------------------
# 1. READ SWIGGY'S PRODUCTS
# --------------------------------------------------


def money(value):
    # Swiggy's rupee amounts (numbers or text such as "₹245.50") in paise
    if isinstance(value, bool) or value is None:
        return None
    text = str(value).replace("₹", "").replace(",", "").strip()
    try:
        return to_paise(Decimal(text))
    except (InvalidOperation, ValueError):
        return None


def small_image(url):
    # A product photo sized for a card. Swiggy's image server makes smaller copies when the
    # size goes after "upload/" (a 780 KB photo comes back as about 35 KB). Only https from
    # Swiggy's own servers, so no other site learns who looks at the page.
    if not isinstance(url, str) or not url.startswith("https://") or len(url) > 400:
        return None
    host = urlsplit(url).hostname or ""
    if host != "swiggy.com" and not host.endswith(".swiggy.com"):
        return None
    if url.startswith(SWIGGY_IMAGES) and not url.startswith(SWIGGY_IMAGES + "fl_"):
        return SWIGGY_IMAGES + CARD_IMAGE + url.removeprefix(SWIGGY_IMAGES)
    return url


def product_choices(data):
    # One dict per variant (pack size) of each product that search or go-to items return
    choices = []
    products = None
    if isinstance(data, dict):
        products = data.get("products")

    for product in products or []:
        for variant in product.get("variations") or []:
            spin_id = variant.get("spinId")
            sku_id = variant.get("skuId")
            if not spin_id or not sku_id:
                continue

            size = variant.get("quantityDescription")  # Swiggy's own text, e.g. "500 ml"
            pack = parse_pack(size)
            price = variant.get("price") or {}
            choices.append(
                {
                    "spin_id": str(spin_id),
                    "sku_id": str(sku_id),
                    "name": variant.get("displayName") or product.get("displayName") or "",
                    "brand": variant.get("brandName") or product.get("brand"),
                    "size": size,
                    "pack_amount": pack["amount"] if pack else None,
                    "pack_unit": pack["unit"] if pack else None,
                    "price_paise": money(price.get("offerPrice")),
                    "mrp_paise": money(price.get("mrp")),
                    "in_stock": bool(variant.get("isInStockAndAvailable")),
                    "max_quantity": variant.get("maxQuantity"),
                    "image_url": small_image(variant.get("imageUrl")),
                }
            )
    return choices


# --------------------------------------------------
# 2. SEARCH AND GO-TO ITEMS
# --------------------------------------------------


async def search(session, gateway, item_id, query, now):
    # Swiggy products for a pantry item, at the household's delivery address
    item = get_item(session, item_id)
    address_id = require_address(get_account(session, item.household_id))
    text = (query or item.name).strip()
    async with instamart(session, gateway, item.household_id, now=now) as im:
        result = await im.call("search_products", {"query": text, "addressId": address_id})
    return product_choices(result["data"])


async def find_choices(session, gateway, household_id, queries, now):
    # Products for several things (Swiggy searches one at a time); one list per query
    address_id = require_address(get_account(session, household_id))
    found = []
    async with instamart(session, gateway, household_id, now=now) as im:
        for query in queries:
            result = await im.call("search_products", {"query": query, "addressId": address_id})
            found.append(product_choices(result["data"]))
    return found


async def go_to_items(session, gateway, household_id, now):
    # What the household orders often on Swiggy: one call instead of many searches
    address_id = require_address(get_account(session, household_id))
    async with instamart(session, gateway, household_id, now=now) as im:
        result = await im.call("your_go_to_items", {"addressId": address_id})
    return product_choices(result["data"])


# --------------------------------------------------
# 3. LINK SWIGGY PRODUCTS TO PANTRY ITEMS
# --------------------------------------------------


def list_products(session, item_id):
    get_item(session, item_id)
    return list(
        session.scalars(
            select(SwiggyProduct)
            .where(SwiggyProduct.item_id == item_id)
            .order_by(SwiggyProduct.preferred.desc(), SwiggyProduct.name)
        )
    )


def link_product(session, item_id, name, pack_amount, pack_unit, spin_id=None, sku_id=None):
    # Returns the link and how many past order lines it restocked.
    # A product picked from search (with spin and SKU ids) becomes the one carts use.
    item = get_item(session, item_id)
    if (spin_id is None) != (sku_id is None):
        raise ValueError("Give both spin_id and sku_id, or neither")

    amount = in_item_unit(item, pack_amount, pack_unit)["amount"]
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
        product.spin_id = spin_id
        product.sku_id = sku_id
        for other in list_products(session, item.id):
            other.preferred = False
        product.preferred = True
    session.flush()

    return product, restock_past_lines(session, product)


def restock_past_lines(session, product):
    # Swiggy lines bought before the link now count for the item (usage learns from them)
    return restock_lines(
        session,
        product.household_id,
        PurchaseSource.SWIGGY,
        product.name_key,
        product.item,
        product.pack_amount,
    )


def unlink_product(session, product_id):
    # Restocks already made from past orders stay (they did happen)
    product = session.get(SwiggyProduct, product_id)
    if product is None:
        raise NotFoundError(f"Swiggy product {product_id} not found")
    session.delete(product)
    session.flush()


# --------------------------------------------------
# 4. FIND LINKED PRODUCTS
# --------------------------------------------------


def preferred_products(session, household_id):
    # Item id -> the product its carts use
    products = session.scalars(
        select(SwiggyProduct).where(
            SwiggyProduct.household_id == household_id,
            SwiggyProduct.preferred.is_(True),
            SwiggyProduct.spin_id.is_not(None),
        )
    )
    by_item = {}
    for product in products:
        by_item[product.item_id] = product
    return by_item


def preferred_ids(session, household_id):
    # Item id -> the spin id its boards and carts use
    by_item = {}
    for item_id, product in preferred_products(session, household_id).items():
        by_item[item_id] = product.spin_id
    return by_item


def product_by_name(session, household_id, name):
    return session.scalar(
        select(SwiggyProduct).where(
            SwiggyProduct.household_id == household_id,
            SwiggyProduct.name_key == name_key(name),
        )
    )


def unlinked_names(session, household_id):
    # Swiggy products bought but not linked to an item yet, most bought first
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
    found = []
    for name, count, packs in rows:
        found.append({"name": name, "lines": count, "packs": float(packs or 0)})
    return found
