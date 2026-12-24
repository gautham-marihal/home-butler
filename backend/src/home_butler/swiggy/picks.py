from sqlalchemy import delete, or_, select, update

from home_butler.core.errors import ConflictError, NotFoundError, NotReadyError
from home_butler.core.text import name_key
from home_butler.db.models import (
    AgentConfirmation,
    CheckoutStatus,
    ConfirmationStatus,
    PickState,
    SwiggyCheckout,
    SwiggyPick,
)
from home_butler.pantry.items import find_item, in_item_unit
from home_butler.pantry.plan import build_plan
from home_butler.pantry.units import amount_text
from home_butler.swiggy.accounts import get_account, instamart, require_address
from home_butler.swiggy.catalog import preferred_products, product_choices

# Swiggy products for what the household asks about ("what do I need for white sauce
# pasta?"): one pick per thing needed, shown on the board as cards with photos.
# Things the pantry already has are marked, not added. A tap on Add puts a pick on the
# list; the next cart includes it, and once that order is placed it counts as bought.
#
# A pick is "suggested" until added, "added" until its order is placed, then "ordered".

MAX_WANTED = 12  # things on one board (each is one Swiggy search)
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


def best_choice(choices, spin_id=None):
    # The product the household already buys for the item, else Swiggy's first one in stock
    if spin_id:
        for choice in choices:
            if choice["spin_id"] == spin_id:
                return choice
    for choice in choices:
        if choice["in_stock"]:
            return choice
    if choices:
        return choices[0]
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


async def find_picks(session, gateway, household_id, title, wanted, now, today):
    # Search Swiggy for each thing and make the result the household's board.
    # Returns the new picks. Nothing changes if a search fails.
    title = " ".join(str(title).split())[:TITLE_LENGTH]
    if not title:
        raise ValueError("Give the board a title, e.g. the dish")
    things = wanted_list(wanted)

    address_id = require_address(get_account(session, household_id))
    states = pantry_states(session, household_id, today)
    preferred = preferred_products(session, household_id)

    picks = []
    async with instamart(session, gateway, household_id, now=now) as im:
        for thing in things:
            item = find_item(session, household_id, thing["name"])
            state, note = PickState.TO_BUY, None
            if item is not None and item.id in states:
                state, note = states[item.id]

            result = await im.call(
                "search_products", {"query": thing["query"], "addressId": address_id}
            )
            spin_id = None
            if item is not None and item.id in preferred:
                spin_id = preferred[item.id].spin_id
            choice = best_choice(product_choices(result["data"]), spin_id)

            pick = SwiggyPick(
                household_id=household_id,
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
                    pick.note = "Not found on Swiggy"
            else:
                pick.spin_id = choice["spin_id"]
                pick.sku_id = choice["sku_id"]
                pick.name = (choice["name"] or thing["name"])[:200]
                pick.brand = (choice["brand"] or "")[:120] or None
                pick.size = (choice["size"] or "")[:60] or None
                pick.pack_amount = pack_in_item_unit(item, choice)
                pick.price_paise = choice["price_paise"]
                pick.mrp_paise = choice["mrp_paise"]
                pick.image_url = choice["image_url"]
                pick.in_stock = choice["in_stock"]
            picks.append(pick)

    # The new board replaces the last one; picks already on the list stay there
    session.execute(
        delete(SwiggyPick).where(
            SwiggyPick.household_id == household_id, SwiggyPick.added_at.is_(None)
        )
    )
    session.execute(
        update(SwiggyPick)
        .where(SwiggyPick.household_id == household_id, SwiggyPick.shown.is_(True))
        .values(shown=False)
    )
    session.add_all(picks)
    session.flush()
    return picks


# --------------------------------------------------
# 3. THE BOARD
# --------------------------------------------------


def is_ordered(pick):
    return pick.checkout is not None and pick.checkout.status == CheckoutStatus.PLACED


def status_of(pick):
    if pick.added_at is None:
        return "suggested"
    if is_ordered(pick):
        return "ordered"
    return "added"


def can_add(pick):
    # Has a Swiggy product in stock
    return pick.spin_id is not None and pick.in_stock


def pick_out(pick):
    return {
        "id": pick.id,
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
            select(SwiggyPick)
            .where(SwiggyPick.household_id == household_id, SwiggyPick.shown.is_(True))
            .order_by(SwiggyPick.id)
        )
    )


def board(session, household_id):
    # {"title", "picks"} for the board on show, or None
    picks = shown_picks(session, household_id)
    if not picks:
        return None
    out = []
    for pick in picks:
        out.append(pick_out(pick))
    return {"title": picks[0].title, "picks": out}


def household_pick(session, household_id, pick_id):
    pick = session.get(SwiggyPick, pick_id)
    if pick is None or pick.household_id != household_id:
        raise NotFoundError(f"Pick {pick_id} not found")
    return pick


# --------------------------------------------------
# 4. ADD, REMOVE, CLOSE
# --------------------------------------------------


def add_pick(session, household_id, pick_id, now):
    # One pick onto the list (also one the pantry has: "Add anyway")
    pick = household_pick(session, household_id, pick_id)
    if pick.spin_id is None:
        raise ValueError(f"Swiggy has no product for {pick.wanted}")
    if not pick.in_stock:
        raise ValueError(f"{pick.name} is out of stock on Swiggy")
    if pick.added_at is None:
        pick.added_at = now
    session.flush()
    return pick


def add_all(session, household_id, now):
    # Every pick on the board that is not at home or on the list yet. Returns those added.
    added = []
    for pick in shown_picks(session, household_id):
        if pick.state == PickState.TO_BUY and pick.added_at is None and can_add(pick):
            pick.added_at = now
            added.append(pick)
    session.flush()
    return added


def order_under_way(session, pick):
    # The pick's cart waits for the household's OK, or its order is being placed or paid.
    # Taking it off the list then would not take it out of that Swiggy cart.
    checkout = pick.checkout
    if checkout is None:
        return False
    if checkout.status in UNDER_WAY:
        return True
    if checkout.status != CheckoutStatus.REVIEWED:
        return False
    waiting = session.scalar(
        select(AgentConfirmation.id)
        .where(
            AgentConfirmation.checkout_id == checkout.id,
            AgentConfirmation.status == ConfirmationStatus.PENDING,
        )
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
        pick.checkout_id = None
    else:
        session.delete(pick)
    session.flush()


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


def waiting_picks(session, household_id):
    # Added to the list and not in a placed order yet
    return list(
        session.scalars(
            select(SwiggyPick)
            .outerjoin(SwiggyCheckout, SwiggyPick.checkout_id == SwiggyCheckout.id)
            .where(
                SwiggyPick.household_id == household_id,
                SwiggyPick.added_at.is_not(None),
                or_(
                    SwiggyPick.checkout_id.is_(None),
                    SwiggyCheckout.status != CheckoutStatus.PLACED,
                ),
            )
            .order_by(SwiggyPick.id)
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
