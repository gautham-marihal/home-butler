import re
from urllib.parse import urlsplit

from sqlalchemy import select

from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.core.text import name_key
from home_butler.db.models import PurchaseSource, ZeptoProduct
from home_butler.pantry.items import get_item, in_item_unit
from home_butler.pantry.packs import parse_pack
from home_butler.spending.service import restock_past_lines
from home_butler.zepto.accounts import connection, shop

# Zepto's products: search, the household's usual products, and links to pantry items.
# Zepto's rules (its tool descriptions): look at the past-order products first, once per
# conversation, and search with their exact names where one fits; several things go in one
# search_multiple_products call; raw user text is never sent to search as it is.

ZEPTO_IMAGES = "cdn.zeptonow.com"
# Zepto's image server resizes by the "tr:" part of the path. Its own size is about 170 KB
# a photo; this one (400 px wide) is about 17 KB, still sharp on a phone's card.
CARD_SIZE = "tr:w-400,ar-2400-2400,pr-true,f-auto,q-80"
RESIZE = re.compile(r"/tr:[^/]+/")
MAX_QUERIES = 12  # things in one board's search
# search_multiple_products answers at most 5 queries and drops the rest without saying so
# (seen 2026-12-26: 9 queries, 5 sections; its description names no limit)
BATCH = 5
MAX_USUAL = 50  # past-order products given to the agent

# --------------------------------------------------
# 1. READ ZEPTO'S PRODUCTS
# --------------------------------------------------


def paise(value):
    # Zepto's amounts are whole paise already (price 8800 is "₹88")
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        return None
    return int(round(value))


def card_image(url):
    # A product photo sized for a card. Only https from Zepto's image server, so no other
    # site learns who looks at the page.
    if not isinstance(url, str) or not url.startswith("https://") or len(url) > 500:
        return None
    if urlsplit(url).hostname != ZEPTO_IMAGES:
        return None
    return RESIZE.sub(f"/{CARD_SIZE}/", url, count=1)


def choice_from(product):
    # One product of a search, or None without an id
    variant_id = product.get("productVariantId") or product.get("id")
    if not variant_id:
        return None
    size = product.get("packSize")  # Zepto's own text, e.g. "500 ml" or "10 x 10 g"
    if not isinstance(size, str):
        size = None
    pack = parse_pack(size)
    available = product.get("availableQuantity")
    if isinstance(available, bool) or not isinstance(available, int):
        available = 0
    return {
        "variant_id": str(variant_id),
        "name": str(product.get("name") or ""),
        "brand": None,  # search gives no brand (product details do)
        "size": size,
        "pack_amount": pack["amount"] if pack else None,
        "pack_unit": pack["unit"] if pack else None,
        "price_paise": paise(product.get("price")),
        "mrp_paise": paise(product.get("mrp")),
        "in_stock": available > 0,
        "max_quantity": available,
        "is_ad": product.get("isAd") is True,
        "image_url": card_image(product.get("imageUrl")),
    }


def product_choices(data):
    # search_products: {"products": [...], "query", "totalCount"}
    choices = []
    products = data.get("products") if isinstance(data, dict) else None
    for product in products or []:
        if isinstance(product, dict):
            choice = choice_from(product)
            if choice is not None:
                choices.append(choice)
    return choices


def section_choices(data, queries):
    # search_multiple_products: {"sections": [{"query", "products"}], ...}, one section per
    # query. Matched by the query text, else by position. Returns one list per query, or
    # None for a query Zepto did not answer (not the same as nothing found).
    sections = data.get("sections") if isinstance(data, dict) else None
    sections = [s for s in sections or [] if isinstance(s, dict)]
    by_query = {}
    for section in sections:
        query = " ".join(str(section.get("query") or "").split())
        if query:
            by_query.setdefault(name_key(query), section)

    found = []
    for i, query in enumerate(queries):
        section = by_query.get(name_key(query))
        if section is None and i < len(sections) and not sections[i].get("query"):
            section = sections[i]
        found.append(product_choices(section) if section is not None else None)
    return found


# --------------------------------------------------
# 2. THE HOUSEHOLD'S USUAL PRODUCTS (PAST ORDERS)
# --------------------------------------------------
# get_past_order_items answers in words only:
#   Found 2 unique products from past orders:
#
#   1. Some Milk 500 ml (ordered in 3 orders)
#   2. Some Bread (ordered in 1 order)
#   ---
#   ...
#   Product Variant IDs:
#   [1] pvid: <uuid>
#   [2] pvid: <uuid>

PAST_LINE = re.compile(r"^\s*(\d+)\.\s+(.+?)\s+\(ordered in (\d+) orders?\)\s*$")
PVID_LINE = re.compile(r"^\s*\[(\d+)\]\s*pvid:\s*(\S+)\s*$")


def past_products(text):
    # [{"name", "orders", "variant_id"}], most ordered first, as Zepto lists them
    names = {}
    ids = {}
    for line in (text or "").splitlines():
        found = PAST_LINE.match(line)
        if found:
            names[int(found[1])] = (found[2].strip(), int(found[3]))
            continue
        found = PVID_LINE.match(line)
        if found:
            ids[int(found[1])] = found[2]

    products = []
    for number in sorted(names):
        name, orders = names[number]
        products.append({"name": name, "orders": orders, "variant_id": ids.get(number)})
    return products


async def usual_products(session, gateway, household_id, now):
    # What the household ordered on Zepto before, most often first
    async with connection(session, gateway, household_id, now) as zepto:
        result = await zepto.call("get_past_order_items", {})
    return past_products(result["message"])[:MAX_USUAL]


# --------------------------------------------------
# 3. SEARCH
# --------------------------------------------------


async def search(session, gateway, household_id, query, now):
    # Zepto products for one thing, at the household's store
    text = " ".join(str(query or "").split())
    if not text:
        raise ValueError("Give the product to search for")
    async with shop(session, gateway, household_id, now) as zepto:
        result = await zepto.call("search_products", {"query": text})
    return product_choices(result["data"])


async def find_choices(session, gateway, household_id, queries, now):
    # Products for several things, BATCH at a time; one list of choices per query. A query
    # Zepto leaves out of its answer is searched on its own.
    if not queries or len(queries) > MAX_QUERIES:
        raise ValueError(f"Search for 1 to {MAX_QUERIES} things at a time")
    found = []
    async with shop(session, gateway, household_id, now) as zepto:
        for start in range(0, len(queries), BATCH):
            part = list(queries[start : start + BATCH])
            result = await zepto.call("search_multiple_products", {"queries": part})
            for query, choices in zip(part, section_choices(result["data"], part), strict=True):
                if choices is None:
                    single = await zepto.call("search_products", {"query": query})
                    choices = product_choices(single["data"])
                found.append(choices)
    return found


# --------------------------------------------------
# 4. LINK ZEPTO PRODUCTS TO PANTRY ITEMS
# --------------------------------------------------


def list_products(session, item_id):
    get_item(session, item_id)
    return list(
        session.scalars(
            select(ZeptoProduct)
            .where(ZeptoProduct.item_id == item_id)
            .order_by(ZeptoProduct.preferred.desc(), ZeptoProduct.name)
        )
    )


def link_product(session, item_id, name, variant_id, pack_amount, pack_unit):
    # The product (from search or past orders) becomes the one boards and carts use.
    # Returns the link and how many past Zepto order lines it restocked.
    item = get_item(session, item_id)
    variant_id = str(variant_id or "").strip()
    if not variant_id:
        raise ValueError("Give the product's variant_id from Zepto")
    amount = in_item_unit(item, pack_amount, pack_unit)["amount"]
    if amount <= 0:
        raise ValueError("Pack size must be more than zero")

    key = name_key(name)
    product = session.scalar(
        select(ZeptoProduct).where(
            ZeptoProduct.household_id == item.household_id, ZeptoProduct.name_key == key
        )
    )
    if product is not None and product.item_id != item.id:
        raise ConflictError(f"{name} is already linked to {product.item.name}; unlink it first")
    if product is None:
        product = ZeptoProduct(household_id=item.household_id, item_id=item.id, name_key=key)
        session.add(product)

    product.name = name.strip()
    product.variant_id = variant_id
    product.pack_amount = amount
    for other in list_products(session, item.id):
        other.preferred = False
    product.preferred = True
    session.flush()
    restocked = restock_past_lines(
        session, item.household_id, PurchaseSource.ZEPTO, key, item, product.pack_amount
    )
    return product, restocked


def unlink_product(session, product_id):
    product = session.get(ZeptoProduct, product_id)
    if product is None:
        raise NotFoundError(f"Zepto product {product_id} not found")
    session.delete(product)
    session.flush()


def preferred_ids(session, household_id):
    # Item id -> the variant id its boards and carts use
    products = session.scalars(
        select(ZeptoProduct).where(
            ZeptoProduct.household_id == household_id, ZeptoProduct.preferred.is_(True)
        )
    )
    by_item = {}
    for product in products:
        by_item[product.item_id] = product.variant_id
    return by_item
