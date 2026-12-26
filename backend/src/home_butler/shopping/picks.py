import re

from sqlalchemy import delete, or_, select, update

from home_butler.core.errors import ConflictError, NotFoundError, NotReadyError
from home_butler.core.text import name_key
from home_butler.db.models import (
    AgentConfirmation,
    CheckoutStatus,
    ConfirmationStatus,
    Pick,
    PickState,
    SwiggyCheckout,
    ZeptoOrder,
)
from home_butler.households.service import STORES, get_household, require_store
from home_butler.pantry.items import find_item, in_item_unit
from home_butler.pantry.plan import build_plan
from home_butler.pantry.units import amount_text
from home_butler.swiggy import catalog as swiggy_catalog
from home_butler.zepto import catalog as zepto_catalog

# Store products for what the household asks about ("what do I need for white sauce
# pasta?"): one pick per thing needed, from the store the household orders from (Swiggy or
# Zepto), shown on the board as cards with photos. Things the pantry already has are
# marked, not added. A tap on Add puts a pick on the list; the next cart of that store
# includes it, and once that order is placed it counts as bought.
#
# A pick is "suggested" until added, "added" until its order is placed, then "ordered".

MAX_WANTED = 12  # things on one board
MAX_PACKS = 20  # packs of one product on the list: a guard against slips; stores add limits

# Each store's search for several things, its preferred product per item, and the key of
# its product id in a choice
STORE_SEARCH = {
    "swiggy": (swiggy_catalog.find_choices, swiggy_catalog.preferred_ids, "spin_id"),
    "zepto": (zepto_catalog.find_choices, zepto_catalog.preferred_ids, "variant_id"),
}
# An order in these states may still bring the pick: it cannot be taken off the list
UNDER_WAY = (CheckoutStatus.PLACING, CheckoutStatus.AWAITING_PAYMENT, CheckoutStatus.UNKNOWN)
TITLE_LENGTH = 120


# --------------------------------------------------
# 1. WHAT THE PANTRY ALREADY HAS
# --------------------------------------------------


def pantry_states(session, household_id, today):
    # Item id -> (state, note) for items at home or already on this week's list
    try:
        statuses = build_plan(session, household_id, today)
    except NotReadyError:
        return {}  # no plan yet: nothing is known to be at home

    states = {}
    for s in statuses:
        line = s["line"]
        if line is not None and line["order_amount"] > 0:
            states[s["item_id"]] = (PickState.ON_LIST, "On this week's list")
        elif s["stock"] is not None and s["stock"] > 0:
            states[s["item_id"]] = (
                PickState.AT_HOME,
                f"About {amount_text(s['stock'], s['unit'])} at home",
            )
    return states


# --------------------------------------------------
# 2. FIND ONE PRODUCT FOR EACH THING
# --------------------------------------------------


def words_of(text):
    # Lower-case words and numbers, so "Wall's" and "Wall s" read the same
    return re.findall(r"[a-z0-9]+", str(text or "").lower())


def name_match(query, name):
    # How well a product name fits the search words, to choose over the store's order only
    # when sure: the whole name first, then having every word, then (for two words or more,
    # with every word) the fewest other words, so "Truffle Stick" wins over "Truffle Stick
    # Combo". A name with only some of the words does not move ahead: "Cornetto ice cream"
    # must not pick another brand's "Ice Cream Cone" over the store's Cornetto. One word keeps
    # the store's order: "milk" must not pick the shortest name with milk in it.
    asked = words_of(query)
    named = words_of(name)
    has_all = bool(asked) and set(asked) <= set(named)
    extra = len(set(named) - set(asked)) if has_all and len(asked) >= 2 else 0
    return (named == asked, has_all, -extra)


def words_matched(query, name):
    # How many of the search words a product name has
    return len(set(words_of(query)) & set(words_of(name)))


def best_choice(choices, id_key, preferred_id=None, query=None):
    # The product the household already buys for the item; else, of the products in stock
    # that are not ads (then any in stock, then all), the one whose name fits the search
    # words best. Ties keep the store's own order (max keeps the first).
    if preferred_id:
        for choice in choices:
            if choice[id_key] == preferred_id:
                return choice
    tiers = (
        [c for c in choices if c["in_stock"] and not c.get("is_ad")],
        [c for c in choices if c["in_stock"]],
        choices,
    )
    for tier in tiers:
        if tier:
            return max(tier, key=lambda c: name_match(query, c["name"]))
    return None


def pack_in_item_unit(item, choice):
    # The pack size in the pantry item's unit, so a placed order restocks it; else None
    if item is None or choice["pack_amount"] is None:
        return None
    try:
        return in_item_unit(item, choice["pack_amount"], choice["pack_unit"])["amount"]
    except ValueError:
        return None  # e.g. a pack in pieces for an item measured in grams


def wanted_list(wanted):
    # The things asked for, each once, in the order given
    seen = set()
    things = []
    for want in wanted:
        name = " ".join(str(want["name"]).split())[:TITLE_LENGTH]
        if not name or name_key(name) in seen:
            continue
        seen.add(name_key(name))
        query = " ".join(str(want.get("query") or "").split()) or name
        packs = want.get("packs")
        if packs is None:
            packs = 1
        if packs < 1:
            raise ValueError("Packs must be at least 1")
        things.append({"name": name, "query": query, "packs": int(packs)})

    if not things:
        raise ValueError("Name at least one thing to find")
    if len(things) > MAX_WANTED:
        raise ValueError(f"At most {MAX_WANTED} things at a time")
    return things


def new_pick(household_id, store, title, thing, item, state, note, choice, now):
    pick = Pick(
        household_id=household_id,
        store=store,
        title=title,
        wanted=thing["name"],
        state=state,
        note=note,
        item_id=item.id if item else None,
        quantity=thing["packs"],
        shown=True,
        created_at=now,
    )
    if choice is None:
        if state == PickState.TO_BUY:
            pick.state = PickState.NOT_FOUND
            pick.note = f"Not found on {STORES[store]}"
        return pick

    if store == "swiggy":
        pick.spin_id = choice["spin_id"]
        pick.sku_id = choice["sku_id"]
    else:
        pick.variant_id = choice["variant_id"]
    pick.name = (choice["name"] or thing["name"])[:200]
    pick.brand = (choice["brand"] or "")[:120] or None
    pick.size = (choice["size"] or "")[:60] or None
    pick.pack_amount = pack_in_item_unit(item, choice)
    pick.price_paise = choice["price_paise"]
    pick.mrp_paise = choice["mrp_paise"]
    pick.image_url = choice["image_url"]
    pick.in_stock = choice["in_stock"]
    return pick


async def find_picks(session, gateways, household_id, title, wanted, now, today):
    # Search the household's store for each thing and make the result its board.
    # gateways: {"swiggy", "zepto"}. Returns the new picks. Nothing changes if a search fails.
    title = " ".join(str(title).split())[:TITLE_LENGTH]
    if not title:
        raise ValueError("Give the board a title, e.g. the dish")
    things = wanted_list(wanted)

    store = get_household(session, household_id).store
    find_choices, preferred_ids, id_key = STORE_SEARCH[store]
    queries = [thing["query"] for thing in things]
    found = await find_choices(session, gateways[store], household_id, queries, now=now)

    states = pantry_states(session, household_id, today)
    preferred = preferred_ids(session, household_id)
    picks = []
    for thing, choices in zip(things, found, strict=True):
        item = find_item(session, household_id, thing["name"])
        state, note = PickState.TO_BUY, None
        preferred_id = None
        if item is not None:
            state, note = states.get(item.id, (state, note))
            preferred_id = preferred.get(item.id)
        choice = best_choice(choices, id_key, preferred_id, thing["query"])
        picks.append(new_pick(household_id, store, title, thing, item, state, note, choice, now))
    return put_on_board(session, household_id, picks)


def put_on_board(session, household_id, picks):
    # The new board replaces the last one; picks already on the list stay there
    session.execute(delete(Pick).where(Pick.household_id == household_id, Pick.added_at.is_(None)))
    session.execute(
        update(Pick)
        .where(Pick.household_id == household_id, Pick.shown.is_(True))
        .values(shown=False)
    )
    session.add_all(picks)
    session.flush()
    return picks


def range_of(choices, query):
    # The store's choices for a brand or kind ("magnum"): the products whose names have the
    # most of the search words (all of them when any do), ads left out unless nothing else,
    # the closest names first, then the store's order. At most MAX_WANTED.
    kept = [c for c in choices if not c.get("is_ad")] or list(choices)
    if not kept:
        return []
    best = max(words_matched(query, c["name"]) for c in kept)
    kept = [c for c in kept if words_matched(query, c["name"]) == best]
    kept.sort(key=lambda c: (not c["in_stock"], not name_match(query, c["name"])[0]))
    return kept[:MAX_WANTED]


async def find_range(session, gateways, household_id, title, query, now, today):
    # One search for a brand or kind, every matching product as its own pick on the board.
    # Returns the new picks (one NOT_FOUND pick when the store has nothing).
    title = " ".join(str(title).split())[:TITLE_LENGTH]
    query = " ".join(str(query).split())[:TITLE_LENGTH]
    if not title or not query:
        raise ValueError("Give the board a title and what to search for")

    store = get_household(session, household_id).store
    find_choices = STORE_SEARCH[store][0]
    (choices,) = await find_choices(session, gateways[store], household_id, [query], now=now)

    item = find_item(session, household_id, query)
    state, note = PickState.TO_BUY, None
    if item is not None:
        state, note = pantry_states(session, household_id, today).get(item.id, (state, note))
    picks = []
    for choice in range_of(choices, query):
        thing = {"name": (choice["name"] or query)[:TITLE_LENGTH], "packs": 1}
        picks.append(new_pick(household_id, store, title, thing, item, state, note, choice, now))
    if not picks:
        thing = {"name": query, "packs": 1}
        picks.append(new_pick(household_id, store, title, thing, item, state, note, None, now))
    for pick in picks:
        pick.from_range = True
    return put_on_board(session, household_id, picks)


# --------------------------------------------------
# 3. THE BOARD
# --------------------------------------------------


def store_order(pick):
    # The store's cart the pick went into (Swiggy checkout or Zepto order), or None
    if pick.store == "zepto":
        return pick.zepto_order
    return pick.checkout


def is_ordered(pick):
    order = store_order(pick)
    return order is not None and order.status == CheckoutStatus.PLACED


def status_of(pick):
    if pick.added_at is None:
        return "suggested"
    if is_ordered(pick):
        return "ordered"
    return "added"


def product_id(pick):
    # The store's id of the pick's product, or None when the store had nothing
    if pick.store == "swiggy":
        return pick.spin_id
    return pick.variant_id


def can_add(pick):
    # Has a store product in stock
    return product_id(pick) is not None and pick.in_stock


def pick_out(pick):
    return {
        "id": pick.id,
        "store": pick.store,
        "wanted": pick.wanted,
        "state": pick.state,
        "note": pick.note,
        "name": pick.name,
        "brand": pick.brand,
        "size": pick.size,
        "price_paise": pick.price_paise,
        "mrp_paise": pick.mrp_paise,
        "image_url": pick.image_url,
        "in_stock": pick.in_stock,
        "quantity": pick.quantity,
        "status": status_of(pick),
    }


def shown_picks(session, household_id):
    return list(
        session.scalars(
            select(Pick)
            .where(Pick.household_id == household_id, Pick.shown.is_(True))
            .order_by(Pick.id)
        )
    )


def board(session, household_id):
    # {"title", "store", "store_name", "range", "picks"} for the board on show, or None.
    # range: a brand's choices ("magnum"), so no Add all
    picks = shown_picks(session, household_id)
    if not picks:
        return None
    out = []
    for pick in picks:
        out.append(pick_out(pick))
    store = picks[0].store
    return {
        "title": picks[0].title,
        "store": store,
        "store_name": STORES[store],
        "range": picks[0].from_range,
        "picks": out,
    }


def household_pick(session, household_id, pick_id):
    pick = session.get(Pick, pick_id)
    if pick is None or pick.household_id != household_id:
        raise NotFoundError(f"Pick {pick_id} not found")
    return pick


# --------------------------------------------------
# 4. ADD, REMOVE, CLOSE
# --------------------------------------------------


def add_pick(session, household_id, pick_id, now):
    # One pick onto the list (also one the pantry has: "Add anyway")
    pick = household_pick(session, household_id, pick_id)
    require_store(session, household_id, pick.store)  # it goes into that store's cart
    store_name = STORES[pick.store]
    if product_id(pick) is None:
        raise ValueError(f"{store_name} has no product for {pick.wanted}")
    if not pick.in_stock:
        raise ValueError(f"{pick.name} is out of stock on {store_name}")
    if pick.added_at is None:
        pick.added_at = now
    session.flush()
    return pick


def add_all(session, household_id, now):
    # Every pick on the board that is not at home or on the list yet. Returns those added.
    added = []
    shown = shown_picks(session, household_id)
    if shown:
        require_store(session, household_id, shown[0].store)  # it goes into that store's cart
    for pick in shown:
        if pick.state == PickState.TO_BUY and pick.added_at is None and can_add(pick):
            pick.added_at = now
            added.append(pick)
    session.flush()
    return added


def order_under_way(session, pick):
    # The pick's cart waits for the household's OK, or its order is being placed or paid.
    # Taking it off the list then would not take it out of that store's cart.
    order = store_order(pick)
    if order is None:
        return False
    if order.status in UNDER_WAY:
        return True
    if order.status != CheckoutStatus.REVIEWED:
        return False
    if pick.store == "zepto":
        for_order = AgentConfirmation.zepto_order_id == order.id
    else:
        for_order = AgentConfirmation.checkout_id == order.id
    waiting = session.scalar(
        select(AgentConfirmation.id)
        .where(for_order, AgentConfirmation.status == ConfirmationStatus.PENDING)
        .limit(1)
    )
    return waiting is not None


def remove_pick(session, household_id, pick_id):
    # Off the list again; it stays on the board while the board is shown
    pick = household_pick(session, household_id, pick_id)
    if is_ordered(pick):
        raise ConflictError(f"{pick.name} was already ordered")
    if order_under_way(session, pick):
        raise ConflictError(
            f"{pick.name} is in the order waiting for your OK or being placed. "
            "Decline that order first, or wait until it is settled"
        )
    if pick.shown:
        pick.added_at = None
        pick.checkout = None
        pick.zepto_order = None
    else:
        session.delete(pick)
    session.flush()


def set_packs(session, household_id, pick_id, packs):
    # How many packs of a pick to buy (on the board or on the list)
    pick = household_pick(session, household_id, pick_id)
    if isinstance(packs, bool) or not isinstance(packs, int) or not 1 <= packs <= MAX_PACKS:
        raise ValueError(f"Packs must be a whole number from 1 to {MAX_PACKS}")
    if is_ordered(pick):
        raise ConflictError(f"{pick.name} was already ordered")
    if order_under_way(session, pick):
        raise ConflictError(
            f"{pick.name} is in the order waiting for your OK or being placed. "
            "Decline that order first, or wait until it is settled"
        )
    pick.quantity = packs
    session.flush()
    return pick


def close_board(session, household_id):
    # Back to the list: picks never added go, added ones stay on the list
    for pick in shown_picks(session, household_id):
        if pick.added_at is None:
            session.delete(pick)
        else:
            pick.shown = False
    session.flush()


# --------------------------------------------------
# 5. ON THE LIST, NOT ORDERED YET
# --------------------------------------------------


def waiting_picks(session, household_id, store=None):
    # Added to the list and not in a placed order yet; of one store, or of the store the
    # household orders from now (picks of the other store wait until it switches back)
    if store is None:
        store = get_household(session, household_id).store
    return list(
        session.scalars(
            select(Pick)
            .outerjoin(SwiggyCheckout, Pick.checkout_id == SwiggyCheckout.id)
            .outerjoin(ZeptoOrder, Pick.zepto_order_id == ZeptoOrder.id)
            .where(
                Pick.household_id == household_id,
                Pick.store == store,
                Pick.added_at.is_not(None),
                or_(
                    Pick.checkout_id.is_(None),
                    SwiggyCheckout.status != CheckoutStatus.PLACED,
                ),
                or_(
                    Pick.zepto_order_id.is_(None),
                    ZeptoOrder.status != CheckoutStatus.PLACED,
                ),
            )
            .order_by(Pick.id)
        )
    )


def group_name(pick):
    return f"For {pick.title}"


def find_waiting(session, household_id, name):
    # A pick on the list by the thing's name or the product's name
    key = name_key(name)
    for pick in waiting_picks(session, household_id):
        if key in (name_key(pick.wanted), name_key(pick.name or "")):
            return pick
    return None
