import json
from datetime import date
from decimal import Decimal

from pydantic import ValidationError
from sqlalchemy import String, and_, cast, or_, select

from home_butler.agent import confirmations
from home_butler.api.schemas import HouseholdUpdate
from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.core.money import to_paise, to_rupees
from home_butler.core.text import name_key
from home_butler.db.models import AgentItem, AgentItemKind, CheckoutStatus, StockEventKind
from home_butler.households import service as households
from home_butler.meals import dishes, photos
from home_butler.pantry import items, profile
from home_butler.pantry.estimates import apply_pack_answer, confirm_estimates
from home_butler.pantry.plan import build_plan
from home_butler.shopping import picks
from home_butler.spending.service import list_purchases, weekly_spending
from home_butler.swiggy import accounts, catalog, history
from home_butler.swiggy import cart as cart_service
from home_butler.swiggy import checkout as checkout_service
from home_butler.zepto import accounts as zepto_accounts
from home_butler.zepto import cart as zepto_cart
from home_butler.zepto import catalog as zepto_catalog
from home_butler.zepto import checkout as zepto_checkout
from home_butler.zepto import history as zepto_history

# The agent's tools: thin wrappers over the household's own services and the stores.
# The maths (plan, rates, packs) stays in plain code; the model only asks for it.
# No tool can place an order: propose_order only records a proposal for the household's tap.
#
# Every tool gets ctx {"session", "gateway" (Swiggy's), "zepto", "household_id",
# "conversation_id", "now", "today", "swiggy_needs", "zepto_needs", "picks_shown",
# "dishes_shown", "follow_ups"} ("today" is the household's local date) and the model's
# arguments, and returns a dict.

MAX_WEEKS = 52
MAX_PURCHASES = 20
MAX_PRODUCTS = 8
UNITS = "g, kg, ml, l, pc or dozen"


# --------------------------------------------------
# 1. SMALL HELPERS
# --------------------------------------------------


def rupees(paise):
    if paise is None:
        return None
    return float(to_rupees(paise))


def rounded(value, places=1):
    if value is None:
        return None
    return round(value, places)


def parse_day(value, ctx, what):
    # null means today, where the household is
    if value is None:
        return ctx["today"]
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{what} must be a date like 2026-12-31") from exc


def find_item(ctx, name):
    found = items.find_item(ctx["session"], ctx["household_id"], name)
    if found is None:
        raise NotFoundError(
            f"There is no item called {name!r}. Use a name from get_plan, or add_item first."
        )
    return found


def dump(result):
    # Tool output for the model: compact JSON, dates and enums as text
    return json.dumps(result, default=str, ensure_ascii=False, separators=(",", ":"))


# --------------------------------------------------
# 2. HOUSEHOLD AND PANTRY TOOLS
# --------------------------------------------------


async def household_overview(ctx, args):
    session = ctx["session"]
    hid = ctx["household_id"]
    household = households.get_household(session, hid)
    members = households.list_members(session, hid)

    guests_or_away = []
    for c in households.list_headcount_changes(session, hid):
        if c.end >= ctx["today"]:
            guests_or_away.append(
                {"start": c.start, "end": c.end, "people_change": c.delta, "note": c.note}
            )

    return {
        "today": ctx["today"].isoformat(),
        "people": len(members),
        "members": [{"age_group": m.age_group, "diet": m.diet} for m in members],
        "order_every_days": household.order_every_days,
        "buffer_days": household.buffer_days,
        "weekly_budget_rupees": rupees(household.weekly_budget_paise),
        "home_meals_per_day": household.home_meals_per_day,
        "staple": household.staple,
        "meals_out_per_week": household.meals_out_per_week,
        "guests_or_away": guests_or_away,
        "items_tracked": len(items.list_items(session, hid)),
        "swiggy_connected": accounts.find_account(session, hid) is not None,
        "zepto_connected": zepto_accounts.find_account(session, hid) is not None,
        "orders_from": households.STORES[household.store],
    }


async def get_plan(ctx, args):
    statuses = build_plan(ctx["session"], ctx["household_id"], ctx["today"], args["cover_days"])

    plan = []
    for s in statuses:
        rate = s["rate"]
        line = s["line"]
        plan.append(
            {
                "name": s["name"],
                "category": s["category"],
                "unit": s["unit"],
                "stock": rounded(s["stock"]),
                "days_left": rounded(s["days_left"]),
                "use_per_day": rounded(rate["rate_per_person_day"], 2) if rate else None,
                "use_is_per": "person" if s["per_person"] else "household",
                "use_learned_from": rate["source"] if rate else None,
                "cover_days": s["cover_days"],
                "order_amount": rounded(line["order_amount"]) if line else None,
                "packs": line["packs"] if line else None,
                "awaiting_confirmation": s["awaiting_confirmation"],
                "estimate_basis": s["estimate_basis"],
                "photo_check_due": s["check_due"],
                "needs_info": s["needs_info"],
            }
        )
    added = []
    for pick in picks.waiting_picks(ctx["session"], ctx["household_id"]):
        added.append({"name": pick.name or pick.wanted, "size": pick.size, "packs": pick.quantity})
    return {"items": plan, "also_added_from_the_store": added}


async def add_item(ctx, args):
    item = items.add_item(
        ctx["session"],
        ctx["household_id"],
        name=args["name"],
        unit=args["unit"],
        category=args["category"],
        per_person=args["per_person"],
        shelf_life_days=args["shelf_life_days"],
    )
    return {"added": item.name, "measured_in": item.unit}


async def record_stock(ctx, args):
    item = find_item(ctx, args["item"])
    day = parse_day(args["day"], ctx, "day")
    if day > ctx["today"]:
        raise ValueError("Stock can only be recorded for today or earlier")

    kind = StockEventKind(args["kind"])
    event = items.record_stock(
        ctx["session"],
        item.id,
        kind=kind,
        day=day,
        amount=args["amount"],
        unit=args["unit"],
        source="agent",
    )
    return {"recorded": kind, "item": item.name, "amount": event.amount, "unit": item.unit}


async def record_pack_lasts(ctx, args):
    item = find_item(ctx, args["item"])
    updated = apply_pack_answer(
        ctx["session"],
        item.id,
        args["pack_amount"],
        args["unit"],
        args["lasts_days"],
        on=ctx["today"],
    )
    return {"item": updated.name, "starting_use_from": updated.estimate_basis}


async def estimate_from_profile(ctx, args):
    # The model only says which food group each item is; the amounts come from the sources
    picks = []
    for pick in args["items"]:
        item = find_item(ctx, pick["item"])
        picks.append({"item_id": item.id, "food_group": pick["food_group"]})
    result = profile.estimate_from_profile(
        ctx["session"], ctx["household_id"], picks, on=ctx["today"]
    )
    result["next"] = (
        "Show each estimate with its basis and ask the household to confirm them all once, "
        "or to correct any item with how long a pack lasts them."
    )
    return result


async def confirm_profile_estimates(ctx, args):
    # Only after the household said the estimates are right
    confirmed = confirm_estimates(ctx["session"], ctx["household_id"], on=ctx["today"])
    names = []
    for item in confirmed:
        names.append(item.name)
    return {"confirmed": names}


async def add_headcount_change(ctx, args):
    row = households.add_headcount_change(
        ctx["session"],
        ctx["household_id"],
        start=parse_day(args["start"], ctx, "start"),
        end=parse_day(args["end"], ctx, "end"),
        delta=args["people_change"],
        note=args["note"],
    )
    return {"start": row.start, "end": row.end, "people_change": row.delta, "note": row.note}


async def update_household_settings(ctx, args):
    # null leaves a setting as it is
    given = {}
    for key, value in args.items():
        if value is not None:
            given[key] = value
    if not given:
        raise ValueError("Give at least one setting to change")
    changed = sorted(given)

    # Checked by the same rules as the API's settings form
    if "weekly_budget_rupees" in given:
        given["weekly_budget"] = Decimal(str(given.pop("weekly_budget_rupees")))
    try:
        body = HouseholdUpdate.model_validate(given)
    except ValidationError as exc:
        problems = []
        for e in exc.errors():
            problems.append(f"{'.'.join(map(str, e['loc']))}: {e['msg']}")
        raise ValueError("; ".join(problems)) from exc

    changes = body.model_dump(exclude_unset=True)
    if "weekly_budget" in changes:
        changes["weekly_budget_paise"] = to_paise(changes.pop("weekly_budget"))
    households.update_household(ctx["session"], ctx["household_id"], **changes)
    return {"changed": changed}


# --------------------------------------------------
# 3. SPENDING TOOLS
# --------------------------------------------------


async def spending(ctx, args):
    weeks = weekly_spending(
        ctx["session"],
        ctx["household_id"],
        today=ctx["today"],
        weeks=min(args["weeks"], MAX_WEEKS),
    )

    out = []
    for w in weeks:
        by_category = {}
        for category, paise in w["by_category"].items():
            by_category[category] = rupees(paise)
        out.append(
            {
                "week_start": w["week_start"],
                "total_rupees": rupees(w["total_paise"]),
                "budget_rupees": rupees(w["budget_paise"]),
                "over_budget": w["over_budget"],
                "by_category_rupees": by_category,
            }
        )
    return {"weeks": out}


async def recent_purchases(ctx, args):
    limit = max(1, min(args["limit"], MAX_PURCHASES))
    found = list_purchases(ctx["session"], ctx["household_id"])[:limit]

    purchases = []
    for p in found:
        lines = []
        for line in p.lines:
            lines.append(
                {"name": line.description, "packs": line.packs, "price": rupees(line.price_paise)}
            )
        purchases.append(
            {
                "bought_on": p.bought_on,
                "source": p.source,
                "store": p.store,
                "total_rupees": rupees(p.total_paise),
                "lines": lines,
            }
        )
    return {"purchases": purchases}


# --------------------------------------------------
# 4. SWIGGY TOOLS
# --------------------------------------------------


async def swiggy_status(ctx, args):
    account = accounts.find_account(ctx["session"], ctx["household_id"])
    if account is None:
        return {"connected": False, "next": "They tap Connect Swiggy; the app shows the button."}
    answer = {
        "connected": True,
        "delivery_address": account.address_label,
        "address_chosen": account.address_id is not None,
    }
    if account.address_id is None:
        answer["next"] = "They choose the address with Connect Swiggy (/swiggy in Telegram)."
    return answer


async def products_to_link(ctx, args):
    found = catalog.unlinked_names(ctx["session"], ctx["household_id"])
    return {"products": found[:MAX_PRODUCTS], "total": len(found)}


def swiggy_shopping(ctx):
    # Swiggy products, carts and orders only while the household orders from Swiggy
    households.require_store(ctx["session"], ctx["household_id"], "swiggy")


async def search_swiggy(ctx, args):
    swiggy_shopping(ctx)
    item = find_item(ctx, args["item"])
    found = await catalog.search(
        ctx["session"], ctx["gateway"], item.id, query=args["query"], now=ctx["now"]
    )

    products = []
    for c in found[:MAX_PRODUCTS]:
        products.append(
            {
                "spin_id": c["spin_id"],
                "sku_id": c["sku_id"],
                "name": c["name"],
                "brand": c["brand"],
                "size": c["size"],
                "pack_amount": c["pack_amount"],
                "pack_unit": c["pack_unit"],
                "price_rupees": rupees(c["price_paise"]),
                "in_stock": c["in_stock"],
            }
        )
    return {"item": item.name, "products": products}


async def link_swiggy_product(ctx, args):
    item = find_item(ctx, args["item"])
    product, restocked = catalog.link_product(
        ctx["session"],
        item.id,
        name=args["name"],
        pack_amount=args["pack_amount"],
        pack_unit=args["pack_unit"],
        spin_id=args["spin_id"],
        sku_id=args["sku_id"],
    )
    return {"item": item.name, "product": product.name, "past_lines_now_counted": restocked}


def picks_out(found):
    out = []
    for pick in found:
        out.append(
            {
                "for": pick.wanted,
                "product": pick.name,
                "size": pick.size,
                "price_rupees": rupees(pick.price_paise),
                "in_stock": pick.in_stock,
                "state": pick.state,
                "note": pick.note,
                "on_list": pick.added_at is not None,
            }
        )
    return out


MAX_FOLLOW_UPS = 3
FOLLOW_UP_LENGTH = 40


def follow_ups(given):
    # The model's suggestions for what the household might say next, kept short
    kept = []
    for text in given or []:
        text = " ".join(str(text).split())
        if text and len(text) <= FOLLOW_UP_LENGTH and text not in kept:
            kept.append(text)
    return kept[:MAX_FOLLOW_UPS]


def gateways(ctx):
    return {"swiggy": ctx["gateway"], "zepto": ctx["zepto"]}


async def show_products(ctx, args):
    # From the store the household orders from
    session = ctx["session"]
    past = None
    if households.get_household(session, ctx["household_id"]).store == "zepto":
        past = await zepto_usual_first(ctx)
    wanted = []
    for thing in args["items"]:
        wanted.append({"name": thing["name"], "query": thing["query"], "packs": thing["packs"]})
    found = await picks.find_picks(
        session,
        gateways(ctx),
        ctx["household_id"],
        title=args["title"],
        wanted=wanted,
        now=ctx["now"],
        today=ctx["today"],
    )
    ctx["picks_shown"] = True
    ctx["follow_ups"] = follow_ups(args["follow_ups"])
    answer = {
        "title": found[0].title,
        "picks": picks_out(found),
        "next": "The app shows these as cards with photos and prices (in Telegram, as a list "
        "under your reply). Answer in one or two short sentences: what is already at home or "
        "on the list, and the to_buy picks by their `for` names exactly. No ingredient "
        "list, recipe, prices or sizes unless they ask. They add picks with a tap, or ask you.",
    }
    return with_past(answer, past)


async def show_range(ctx, args):
    # Every product the store has for one brand or kind, as cards on the board
    session = ctx["session"]
    past = None
    if households.get_household(session, ctx["household_id"]).store == "zepto":
        past = await zepto_usual_first(ctx)
    found = await picks.find_range(
        session,
        gateways(ctx),
        ctx["household_id"],
        title=args["title"],
        query=args["query"],
        now=ctx["now"],
        today=ctx["today"],
    )
    ctx["picks_shown"] = True
    ctx["follow_ups"] = follow_ups(args["follow_ups"])
    answer = {
        "title": found[0].title,
        "picks": picks_out(found),
        "next": "The app shows all of these as cards with photos and prices (in Telegram, as "
        "a list under your reply). Answer in one short sentence: how many there are, and "
        "whether they are what they asked for (say so plainly if none has the brand or name "
        "they said). No list of names, prices or sizes unless they ask. They add the ones "
        "they want with a tap, or tell you which.",
    }
    return with_past(answer, past)


async def add_to_list(ctx, args):
    # Added products go into the next cart of the board's store (refused for the other one)
    session = ctx["session"]
    hid = ctx["household_id"]
    if args["names"] is None:
        added = picks.add_all(session, hid, ctx["now"])
        return {"added": [p.name for p in added], "next": "They are bought with the next cart."}

    board = picks.shown_picks(session, hid)
    added = []
    not_added = []
    for name in args["names"]:
        key = name_key(name)
        pick = None
        for shown in board:
            if key in (name_key(shown.wanted), name_key(shown.name or "")):
                pick = shown
        if pick is None:
            not_added.append({"name": name, "why": "Not on the board; use show_products first"})
            continue
        try:
            picks.add_pick(session, hid, pick.id, ctx["now"])
        except ValueError as exc:
            not_added.append({"name": name, "why": str(exc)})
            continue
        added.append(pick.name)
    return {"added": added, "not_added": not_added}


async def set_packs(ctx, args):
    # How many packs of a pick to buy: one on the board or one added to the list
    session = ctx["session"]
    hid = ctx["household_id"]
    pick = picks.find_waiting(session, hid, args["name"])
    if pick is None:
        key = name_key(args["name"])
        for shown in picks.shown_picks(session, hid):
            if key in (name_key(shown.wanted), name_key(shown.name or "")):
                pick = shown
    if pick is None:
        raise NotFoundError(f"{args['name']} is not on the board or the list")
    picks.set_packs(session, hid, pick.id, args["packs"])
    return {"name": pick.name or pick.wanted, "packs": pick.quantity}


async def remove_from_list(ctx, args):
    removed = []
    not_found = []
    not_removed = []
    for name in args["names"]:
        pick = picks.find_waiting(ctx["session"], ctx["household_id"], name)
        if pick is None:
            not_found.append(name)
            continue
        try:
            picks.remove_pick(ctx["session"], ctx["household_id"], pick.id)
        except ConflictError as exc:
            not_removed.append({"name": name, "why": str(exc)})
            continue
        removed.append(pick.name or pick.wanted)
    return {"removed": removed, "not_on_list": not_found, "not_removed": not_removed}


async def build_cart(ctx, args):
    # Fills the real Swiggy cart and reviews it; nothing is ordered
    lines = None
    if args["lines"] is not None:
        lines = []
        for x in args["lines"]:
            lines.append(
                {"spin_id": x["spin_id"], "sku_id": x["sku_id"], "quantity": x["quantity"]}
            )

    review = await cart_service.build_cart(
        ctx["session"],
        ctx["gateway"],
        ctx["household_id"],
        now=ctx["now"],
        today=ctx["today"],
        lines=lines,
        cover_days=args["cover_days"],
    )
    if review["checkout_id"] is None:
        return {"cart": "empty", "nothing_needed": True, "not_linked": review["not_linked"]}

    cart_lines = []
    for line in review["lines"]:
        cart_lines.append(
            {
                "spin_id": line["spin_id"],
                "sku_id": line["sku_id"],
                "name": line["name"],
                "variant": line["variant"],
                "quantity": line["quantity"],
                "in_stock": line["in_stock"],
                "price_rupees": rupees(line["price_paise"]),
            }
        )
    return {
        "checkout_id": review["checkout_id"],
        "delivery_address": review["address_label"],
        "lines": cart_lines,
        "bill": review["bill"],
        "to_pay": review["to_pay"],
        "warnings": review["warnings"],
        "not_linked": review["not_linked"],
    }


async def payment_options(ctx, args):
    swiggy_shopping(ctx)
    choices = await checkout_service.list_payment_choices(
        ctx["session"], ctx["gateway"], ctx["household_id"], now=ctx["now"]
    )
    return {"options": [{"id": c["id"], "label": c["label"]} for c in choices]}


async def propose_order(ctx, args):
    # Only a proposal: the household's tap on Confirm places the order
    swiggy_shopping(ctx)
    proposal = await confirmations.propose(
        ctx["session"],
        ctx["gateway"],
        ctx["household_id"],
        conversation_id=ctx["conversation_id"],
        checkout_id=args["checkout_id"],
        payment_choice=args["payment_choice"],
        now=ctx["now"],
    )
    return {
        "proposal_id": proposal.id,
        "summary": proposal.summary,
        "next": "The household must tap Confirm in the app. You cannot place the order.",
    }


async def order_status(ctx, args):
    checkout = checkout_service.household_checkout(
        ctx["session"], ctx["household_id"], args["checkout_id"]
    )
    answer = {
        "status": checkout.status,
        "total_rupees": rupees(checkout.total_paise),
        "payment_method": checkout.payment_method,
        "swiggy_message": checkout.message,
        "payment_link": checkout.payment_url,
    }
    if checkout.status == CheckoutStatus.UNKNOWN:
        answer["next"] = checkout_service.UNCLEAR_MESSAGE

    if checkout.status == CheckoutStatus.PLACED and checkout.order_ids:
        found = await checkout_service.delivery_status(
            ctx["session"], ctx["gateway"], ctx["household_id"], checkout.id, now=ctx["now"]
        )
        answer["deliveries"] = []
        for d in found:
            answer["deliveries"].append(
                {"eta": d["eta_text"], "status": d["status_text"], "delivered": d["delivered"]}
            )
    return answer


async def import_swiggy_orders(ctx, args):
    summary = await history.import_orders(
        ctx["session"], ctx["gateway"], ctx["household_id"], now=ctx["now"]
    )
    return {
        "imported": summary["imported"],
        "already_recorded": summary["already_recorded"],
        "still_active": summary["still_active"],
        "cancelled": summary["cancelled"],
        "unreadable": summary["unreadable"],
        "products_not_linked_to_items": sorted(summary["unlinked_names"]),
    }


# --------------------------------------------------
# 5. ZEPTO TOOLS
# --------------------------------------------------
# Zepto's rules: its past-order products first (once per conversation), then searches with
# their exact names where one fits. Orders: payment methods, Zepto's preview, the household's
# tap on Confirm, sent once; tracking stays in the Zepto app.

USUAL_TOOL = "zepto_usual_products"


async def zepto_status(ctx, args):
    account = zepto_accounts.find_account(ctx["session"], ctx["household_id"])
    if account is None:
        return {"connected": False, "next": "They tap Connect Zepto; the app shows the button."}
    answer = {
        "connected": True,
        "delivery_address": account.address_label,
        "address_chosen": account.address_id is not None,
    }
    if account.address_id is None:
        answer["next"] = "They choose the address with Connect Zepto (/zepto in Telegram)."
    return answer


def zepto_shopping(ctx):
    # Zepto products only while the household orders from Zepto
    households.require_store(ctx["session"], ctx["household_id"], "zepto")


PAST_KEY = "zepto_past_products"  # in a search's answer: the past products it looked at
PAST_NEXT = (
    "Use one of these exact names as search words (show_products query, show_range, "
    "search_zepto) only for a thing that is the same product: same brand and same kind "
    "(a similar name of another kind does not count). Otherwise search with the "
    "household's own words."
)


def zepto_usual_looked_at(ctx):
    # True when this conversation has looked at the past-order products: the tool, or a
    # search that did it on its own (its answer carries PAST_KEY)
    if ctx.get("zepto_usual_known"):
        return True
    looked = ctx["session"].scalar(
        select(AgentItem.id)
        .where(
            AgentItem.conversation_id == ctx["conversation_id"],
            or_(
                and_(AgentItem.kind == AgentItemKind.TOOL_CALL, AgentItem.text == USUAL_TOOL),
                and_(
                    AgentItem.kind == AgentItemKind.TOOL_OUTPUT,
                    cast(AgentItem.payload, String).like(f"%{PAST_KEY}%"),
                ),
            ),
        )
        .limit(1)
    )
    ctx["zepto_usual_known"] = looked is not None
    return ctx["zepto_usual_known"]


async def zepto_usual_first(ctx):
    # Zepto asks for the past-order products before any search, once per conversation. A
    # search looks at them itself when the model has not; returns them then, else None.
    if zepto_usual_looked_at(ctx):
        return None
    found = await zepto_catalog.usual_products(
        ctx["session"], ctx["zepto"], ctx["household_id"], now=ctx["now"]
    )
    ctx["zepto_usual_known"] = True
    return found


def with_past(answer, past):
    # A search's answer, with the past products when it looked at them itself
    if past is not None:
        answer[PAST_KEY] = {"products": past, "next": PAST_NEXT}
    return answer


async def zepto_usual_products(ctx, args):
    found = await zepto_catalog.usual_products(
        ctx["session"], ctx["zepto"], ctx["household_id"], now=ctx["now"]
    )
    ctx["zepto_usual_known"] = True
    return {
        "products": found,
        "next": f"{PAST_NEXT} Do not call this again in this conversation.",
    }


async def search_zepto(ctx, args):
    zepto_shopping(ctx)
    past = await zepto_usual_first(ctx)
    found = await zepto_catalog.search(
        ctx["session"], ctx["zepto"], ctx["household_id"], args["query"], now=ctx["now"]
    )
    products = []
    for c in found[:MAX_PRODUCTS]:
        products.append(
            {
                "variant_id": c["variant_id"],
                "name": c["name"],
                "size": c["size"],
                "pack_amount": c["pack_amount"],
                "pack_unit": c["pack_unit"],
                "price_rupees": rupees(c["price_paise"]),
                "in_stock": c["in_stock"],
                "ad": c["is_ad"],
            }
        )
    return with_past({"products": products}, past)


async def link_zepto_product(ctx, args):
    item = find_item(ctx, args["item"])
    product, restocked = zepto_catalog.link_product(
        ctx["session"],
        item.id,
        name=args["name"],
        variant_id=args["variant_id"],
        pack_amount=args["pack_amount"],
        pack_unit=args["pack_unit"],
    )
    return {"item": item.name, "product": product.name, "past_orders_restocked": restocked}


async def import_zepto_orders(ctx, args):
    # Read-only: delivered Zepto orders into purchases (and stock, for linked products)
    summary = await zepto_history.import_orders(
        ctx["session"], ctx["zepto"], ctx["household_id"], now=ctx["now"]
    )
    out = zepto_history.summary_out(summary)
    out["products_not_linked_to_items"] = out.pop("unlinked_names")[:MAX_PRODUCTS]
    if out["more_waiting"]:
        out["next"] = "More orders are waiting: call this again to bring them in."
    return out


async def zepto_products_to_link(ctx, args):
    found = zepto_history.unlinked_names(ctx["session"], ctx["household_id"])
    return {"products": found[:MAX_PRODUCTS], "total": len(found)}


async def build_zepto_cart(ctx, args):
    # Fills the real Zepto cart and reviews it; nothing is ordered
    lines = None
    if args["lines"] is not None:
        lines = [{"variant_id": x["variant_id"], "quantity": x["quantity"]} for x in args["lines"]]
    review = await zepto_cart.build_cart(
        ctx["session"],
        ctx["zepto"],
        ctx["household_id"],
        now=ctx["now"],
        today=ctx["today"],
        lines=lines,
        cover_days=args["cover_days"],
    )
    if review["order_id"] is None:
        return {
            "cart": "empty",
            "warnings": review["warnings"],
            "not_linked": review["not_linked"],
        }

    cart_lines = []
    for line in review["lines"]:
        cart_lines.append(
            {
                "variant_id": line["variant_id"],
                "name": line["name"],
                "size": line["size"],
                "quantity": line["quantity"],
                "price_rupees": rupees(line["price_paise"]),
            }
        )
    return {
        "order_id": review["order_id"],
        "delivery_address": review["address_label"],
        "lines": cart_lines,
        "items_rupees": rupees(review["items_paise"]),
        "fees": "Zepto adds delivery and other fees; propose_zepto_order shows its preview",
        "warnings": review["warnings"],
        "not_linked": review["not_linked"],
    }


async def zepto_payment_options(ctx, args):
    zepto_shopping(ctx)
    found = await zepto_checkout.payment_choices(
        ctx["session"], ctx["zepto"], ctx["household_id"], now=ctx["now"]
    )
    answer = {"options": found["choices"]}
    if not found["choices"]:
        answer["next"] = (
            "Zepto does not offer cash on delivery for this order now, and Pantrio pays only "
            "that way for now: they can order in the Zepto app."
        )
    return answer


async def propose_zepto_order(ctx, args):
    # Zepto's preview, then only a proposal: the household's tap on Confirm places the order
    zepto_shopping(ctx)
    found = await confirmations.propose_zepto(
        ctx["session"],
        ctx["zepto"],
        ctx["household_id"],
        ctx["conversation_id"],
        args["order_id"],
        args["payment_choice"],
        now=ctx["now"],
    )
    if found["proposal"] is None:
        return {
            "drop_zone_needed": True,
            "slots": found["drop_zone_slots"],
            "next": "Ask the household where Zepto should drop the order, from these slots "
            "only; then choose_zepto_drop_zone and propose again.",
        }
    proposal = found["proposal"]
    return {
        "proposal_id": proposal.id,
        "summary": proposal.summary,
        "next": "The household must tap Confirm in the app. You cannot place the order.",
    }


async def choose_zepto_drop_zone(ctx, args):
    zepto_shopping(ctx)
    await zepto_checkout.choose_drop_zone(
        ctx["session"],
        ctx["zepto"],
        ctx["household_id"],
        args["order_id"],
        args["slot"],
        now=ctx["now"],
    )
    return {"chosen": args["slot"], "next": "Call propose_zepto_order again."}


async def zepto_order_status(ctx, args):
    # An unclear order is looked for in Zepto's history; tracking is in the Zepto app
    order = zepto_cart.household_order(ctx["session"], ctx["household_id"], args["order_id"])
    if order.status == CheckoutStatus.UNKNOWN:
        order = await zepto_checkout.recheck(
            ctx["session"], ctx["zepto"], ctx["household_id"], order.id, now=ctx["now"]
        )
    answer = {
        "status": order.status,
        "items_rupees": rupees(order.items_paise),
        "payment": zepto_checkout.COD_LABEL,
        "zepto_order": order.order_ref,
        "zepto_message": order.message,
    }
    if order.status == CheckoutStatus.UNKNOWN:
        answer["next"] = zepto_checkout.UNCLEAR_MESSAGE
    elif order.status == CheckoutStatus.PLACED:
        answer["next"] = zepto_checkout.TRACK
    return answer


async def settle_zepto_order(ctx, args):
    # Only with what the household saw in the Zepto app
    order = zepto_checkout.settle(
        ctx["session"], ctx["household_id"], args["order_id"], args["placed"]
    )
    return {"status": order.status, "message": order.message}


# --------------------------------------------------
# 6. MEAL TOOLS
# --------------------------------------------------
# Dish ideas for a meal or a party, with recipes the model writes, and the food plan.
# The app shows the ideas as cards (photos, recipes, what is at home).


def dishes_brief(found):
    out = []
    for dish in found:
        out.append(
            {
                "name": dish["name"],
                "status": dish["status"],
                "people": dish["people"],
                "at_home": f"{dish['at_home']} of {dish['total']}",
                "to_buy": [i["name"] for i in dish["ingredients"] if i["state"] == "buy"],
            }
        )
    return out


def dishes_by_name(ctx, names):
    return [dishes.find_dish(ctx["session"], ctx["household_id"], name) for name in names]


def plan_day(value):
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"The day must be {DATE}") from exc


async def suggest_dishes(ctx, args):
    session = ctx["session"]
    hid = ctx["household_id"]
    made = dishes.suggest(
        session,
        hid,
        title=args["title"],
        day=plan_day(args["day"]),
        meal=args["meal"],
        extra_people=args["guests"],
        recipes=args["dishes"],
        now=ctx["now"],
    )
    ctx["dishes_shown"] = True
    ctx["follow_ups"] = follow_ups(args["follow_ups"])
    stocks = dishes.pantry_stocks(session, hid, ctx["today"])
    return {
        "people": made[0].people,
        "dishes": dishes_brief([dishes.dish_out(session, d, stocks) for d in made]),
        "next": "The app shows these as cards with photos, recipes and what is at home. "
        "Answer in one or two short sentences: the dishes by name, and ask whether to add "
        "any to their food plan and put the missing ingredients in the cart. No recipes, "
        "ingredient lists or steps unless they ask.",
    }


async def plan_dishes(ctx, args):
    # Into the food plan, or (planned false) off it again
    session = ctx["session"]
    hid = ctx["household_id"]
    sources = photos.shared_sources()
    done = []
    for dish in dishes_by_name(ctx, args["names"]):
        if args["planned"]:
            dishes.plan_dish(session, hid, dish.id, ctx["now"])
            await photos.report_use(sources, dish.photo)
        else:
            dishes.unplan_dish(session, hid, dish.id)
        done.append(dish.name)
    return {"planned" if args["planned"] else "taken_off": done}


async def set_dish_people(ctx, args):
    session = ctx["session"]
    for dish in dishes_by_name(ctx, args["names"]):
        dishes.set_people(session, ctx["household_id"], dish.id, args["people"])
    return {"names": args["names"], "people": args["people"]}


async def add_dish_ingredients(ctx, args):
    # What the dishes need and is not at home, onto the list (also plans the dishes)
    session = ctx["session"]
    hid = ctx["household_id"]
    if args["names"] is None:
        chosen = [d for d in dishes.shown_dishes(session, hid) if d.status == "planned"]
        if not chosen:
            raise ValueError("No dish on the board is in the food plan yet: name the dishes")
    else:
        chosen = dishes_by_name(ctx, args["names"])
    for dish in chosen:
        dishes.plan_dish(session, hid, dish.id, ctx["now"])
    result = await dishes.add_missing(
        session, gateways(ctx), hid, chosen, now=ctx["now"], today=ctx["today"]
    )
    result["next"] = (
        "They are on the list for the next cart; nothing is ordered. Say what was added and "
        "anything not added, briefly."
    )
    return result


async def food_plan(ctx, args):
    plan = dishes.food_plan(ctx["session"], ctx["household_id"], ctx["today"])
    return {
        "planned": [
            {**brief, "day": d["day"], "title": d["title"]}
            for brief, d in zip(dishes_brief(plan["planned"]), plan["planned"], strict=True)
        ],
        "recently_cooked": [d["name"] for d in plan["cooked"]],
    }


async def mark_dish_cooked(ctx, args):
    dish = dishes.find_dish(ctx["session"], ctx["household_id"], args["name"])
    done = dishes.mark_cooked(
        ctx["session"], ctx["household_id"], dish.id, ctx["today"], ctx["now"], args["used"]
    )
    return {
        "name": done.name,
        "taken_off": [f"{u['text']} {u['name']}" for u in done.used],
        "next": "Spices, salt and oil are kept as they are. They can undo it on the Meals page.",
    }


# --------------------------------------------------
# 7. TOOL SCHEMAS
# --------------------------------------------------
# Strict schemas, as OpenAI needs them: every property is required, optional ones may be
# null ("not given"), and no extra keys are allowed.


def params(**properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def field(kind, description, null=False, enum=None):
    if null:
        schema = {"type": [kind, "null"], "description": description}
    else:
        schema = {"type": kind, "description": description}
    if enum is not None:
        schema["enum"] = enum + [None] if null else enum
    return schema


ITEM = field("string", "The item's name as the household calls it, or as get_plan lists it")
DATE = "a date like 2026-12-31"
COVER_DAYS = "Days the order should cover; null for the household's schedule"

CART_LINES = field("array", "Exact cart lines; null to use the plan", null=True)
CART_LINES["items"] = params(
    spin_id=field("string", "From search_swiggy or an earlier cart"),
    sku_id=field("string", "From search_swiggy or an earlier cart"),
    quantity=field("integer", "Packs, at least 1"),
)

ZEPTO_LINES = field("array", "Exact cart lines; null to use the plan", null=True)
ZEPTO_LINES["items"] = params(
    variant_id=field("string", "From search_zepto or an earlier Zepto cart"),
    quantity=field("integer", "Packs, at least 1"),
)
ZEPTO_ORDER = field("integer", "order_id from build_zepto_cart")


# --------------------------------------------------
# 8. ALL TOOLS
# --------------------------------------------------

TOOLS = [
    {
        "name": "household_overview",
        "description": "Who lives here, the order schedule, budget, guests or people away, "
        "which store orders go to, and whether Swiggy and Zepto are connected. Call it first "
        "when you need the household's settings.",
        "parameters": params(),
        "run": household_overview,
    },
    {
        "name": "get_plan",
        "description": "Every tracked item with its stock, days left, daily use and what to "
        "order. Amounts are in the item's unit (g, ml or pc). Items awaiting_confirmation run on "
        "an estimate the household has not confirmed; needs_info items cannot be planned "
        "until the household says how long a pack lasts or gives a stock reading.",
        "parameters": params(cover_days=field("integer", COVER_DAYS, null=True)),
        "run": get_plan,
    },
    {
        "name": "add_item",
        "description": "Start tracking a new item the household keeps at home and wants "
        "Pantrio to watch over time. Only when they ask to track it. Not for a dish, a "
        "recipe or things to buy now: that is show_products. Ask the household if the unit "
        "or per_person is unclear.",
        "parameters": params(
            name=field("string", "Short name, e.g. Toor dal"),
            unit=field("string", f"How it is measured: {UNITS}"),
            category=field("string", "e.g. Dairy, Staples, Cleaning", null=True),
            per_person=field(
                "boolean",
                "true when use grows with the people at home (food); false for things the "
                "household uses as one (detergent)",
            ),
            shelf_life_days=field(
                "integer", "Days it keeps once bought, for perishables; else null", null=True
            ),
        ),
        "run": add_item,
    },
    {
        "name": "record_stock",
        "description": "Save what the household told you about an item: how much is left now "
        "(reading) or how much they just added (restock).",
        "parameters": params(
            item=ITEM,
            kind=field(
                "string",
                "reading: how much is left; restock: how much was added",
                enum=["reading", "restock"],
            ),
            amount=field("number", "The amount, in `unit`"),
            unit=field("string", f"One of {UNITS}; must match the item's kind of measure"),
            day=field("string", f"When, as {DATE}; null for today", null=True),
        ),
        "run": record_stock,
    },
    {
        "name": "record_pack_lasts",
        "description": "Save the household's own answer to 'how long does a pack last you?'. It "
        "sets the item's starting daily use; real readings replace it later.",
        "parameters": params(
            item=ITEM,
            pack_amount=field("number", "Pack size, in `unit`"),
            unit=field("string", f"One of {UNITS}"),
            lasts_days=field("integer", "Days the pack lasts the household"),
        ),
        "run": record_pack_lasts,
    },
    {
        "name": "estimate_from_profile",
        "description": "Starting daily use for items with no history, from published Indian "
        "figures (ICMR-NIN My Plate, NSSO 2022-23) and the household profile. You only pick "
        "each item's food group; the amounts are worked out in code. The estimates wait for "
        "the household's one-time OK.",
        "parameters": params(
            items={
                "type": "array",
                "description": "The items to estimate, each with its food group",
                "items": params(
                    item=ITEM,
                    food_group=field(
                        "string",
                        "rice; wheat (atta, roti); pulses (dals, chana, rajma); milk (milk, "
                        "curd); oil (cooking oil, ghee); none (anything else)",
                        enum=profile.FOOD_GROUPS,
                    ),
                ),
            },
        ),
        "run": estimate_from_profile,
    },
    {
        "name": "confirm_profile_estimates",
        "description": "Confirm every estimate waiting for the household's OK. Only after the "
        "household said they are right; corrections go through record_pack_lasts first.",
        "parameters": params(),
        "run": confirm_profile_estimates,
    },
    {
        "name": "add_headcount_change",
        "description": "Guests coming or people away, so the plan buys more or less for those "
        "days.",
        "parameters": params(
            start=field("string", f"First day, as {DATE}"),
            end=field("string", f"Last day, as {DATE}"),
            people_change=field(
                "integer", "People more (guests, positive) or fewer (away, negative) at home"
            ),
            note=field("string", "Short reason, e.g. Parents visiting", null=True),
        ),
        "run": add_headcount_change,
    },
    {
        "name": "update_household_settings",
        "description": "Change settings the household asked to change. null leaves a setting as "
        "it is.",
        "parameters": params(
            order_every_days=field("integer", "Days between orders, 1-60", null=True),
            buffer_days=field("integer", "Extra days of stock to keep, 0-30", null=True),
            weekly_budget_rupees=field("number", "Weekly grocery budget in rupees", null=True),
            home_meals_per_day=field("integer", "Meals cooked at home a day, 0-6", null=True),
            staple=field("string", "Main staple", null=True, enum=["rice", "roti", "both"]),
            meals_out_per_week=field("integer", "Meals eaten out a week, 0-42", null=True),
        ),
        "run": update_household_settings,
    },
    {
        "name": "spending",
        "description": "Grocery spending per week (Monday to Sunday), newest first, against "
        "the budget.",
        "parameters": params(weeks=field("integer", f"How many weeks back, 1-{MAX_WEEKS}")),
        "run": spending,
    },
    {
        "name": "recent_purchases",
        "description": "The latest purchases with their lines, newest first.",
        "parameters": params(limit=field("integer", f"How many, 1-{MAX_PURCHASES}")),
        "run": recent_purchases,
    },
    {
        "name": "swiggy_status",
        "description": "Whether Swiggy Instamart is connected and where it delivers.",
        "parameters": params(),
        "run": swiggy_status,
    },
    {
        "name": "products_to_link",
        "description": "Products from past Swiggy orders not matched to a pantry item yet, "
        "most bought first, with how many orders had them.",
        "parameters": params(),
        "run": products_to_link,
    },
    {
        "name": "search_swiggy",
        "description": "Search Swiggy Instamart for an item's products at the household's address.",
        "parameters": params(
            item=ITEM,
            query=field("string", "Search words; null to search by the item's name", null=True),
        ),
        "run": search_swiggy,
    },
    {
        "name": "link_swiggy_product",
        "description": "Make a product from search_swiggy the one carts use for an item. Only "
        "after the household picked it or agreed to your pick.",
        "parameters": params(
            item=ITEM,
            name=field(
                "string",
                "The product's name: exactly as products_to_link lists it when matching past "
                "orders, otherwise as search_swiggy gave it",
            ),
            pack_amount=field("number", "Pack size from search_swiggy"),
            pack_unit=field("string", "Pack unit from search_swiggy"),
            spin_id=field("string", "spin_id from search_swiggy"),
            sku_id=field("string", "sku_id from search_swiggy"),
        ),
        "run": link_swiggy_product,
    },
    {
        "name": "show_products",
        "description": "Find products, at the store orders go to (Swiggy or Zepto), for what "
        "the household asks about: what a dish or meal needs, or a few things they want, also "
        "a particular product they name (call it again each time; an earlier board may be "
        "closed). For a brand or kind with no variant, use show_range. One "
        "product per thing, shown on the app's board as cards with photos; what is at home or "
        "already on the list is marked. It replaces the last board and adds nothing to the "
        "list. On Zepto, the first search in a conversation also looks at the past "
        "products.",
        "parameters": params(
            title=field("string", "What it is for, short, e.g. White sauce pasta"),
            items={
                "type": "array",
                "description": f"The things to buy, at most {picks.MAX_WANTED}",
                "items": params(
                    name=field("string", "The thing as a shopper buys it, short, e.g. Butter"),
                    query=field(
                        "string",
                        "Search words: on Zepto, the exact name from "
                        f"{USUAL_TOOL} when one matches; else words when the name alone is "
                        "vague, e.g. penne pasta; null to search by the name",
                        null=True,
                    ),
                    packs=field(
                        "integer",
                        "Packs, only when the household said how many; else null",
                        null=True,
                    ),
                ),
            },
            follow_ups={
                "type": "array",
                "description": f"Up to {MAX_FOLLOW_UPS} short things the household might say "
                f"next about this, in their words, at most {FOLLOW_UP_LENGTH} characters, e.g. "
                "Make it for 4; the app shows them as buttons. [] for none.",
                "items": {"type": "string"},
            },
        ),
        "run": show_products,
    },
    {
        "name": "show_range",
        "description": "Show every product the store (Swiggy or Zepto) has for one brand or "
        "kind the household names without a particular variant, e.g. magnum, cornetto, "
        f"basmati rice: up to {picks.MAX_WANTED} cards on the app's board, the closest "
        "names first. Call it again each time; an earlier board may be closed. It replaces "
        "the last board and adds nothing to the list. On Zepto, the first search in a "
        "conversation also looks at the past products.",
        "parameters": params(
            title=field("string", "The brand or kind, short, e.g. Magnum ice cream"),
            query=field(
                "string",
                "Search words: the brand or kind as the store sells it, e.g. Magnum",
            ),
            follow_ups={
                "type": "array",
                "description": f"Up to {MAX_FOLLOW_UPS} short things the household might say "
                f"next, in their words, at most {FOLLOW_UP_LENGTH} characters, e.g. Only "
                "chocolate ones; the app shows them as buttons. [] for none.",
                "items": {"type": "string"},
            },
        ),
        "run": show_range,
    },
    {
        "name": "add_to_list",
        "description": "Put picks from the board on the household's list, only when they ask "
        '("add them", "add the butter"). Added picks go into the next cart built from the '
        "plan.",
        "parameters": params(
            names={
                "type": ["array", "null"],
                "description": "The picks to add, by their `for` names; null adds every to_buy "
                "pick on the board",
                "items": {"type": "string"},
            },
        ),
        "run": add_to_list,
    },
    {
        "name": "set_packs",
        "description": "Change how many packs of a product on the board or the list to buy "
        '("make it 3 packs of butter"). Plan items are worked out by the plan instead.',
        "parameters": params(
            name=field("string", "The pick's `for` name or product name"),
            packs=field("integer", f"Packs, 1 to {picks.MAX_PACKS}"),
        ),
        "run": set_packs,
    },
    {
        "name": "remove_from_list",
        "description": "Take picks the household added off the list again.",
        "parameters": params(
            names={
                "type": "array",
                "description": "The picks, by their `for` or product names",
                "items": {"type": "string"},
            },
        ),
        "run": remove_from_list,
    },
    {
        "name": "suggest_dishes",
        "description": 'Dish ideas for a meal or a party ("5 guests on Saturday, I need snacks"): '
        f"up to {dishes.MAX_DISHES} dishes with your own recipes, shown in the app as cards with "
        "photos, the recipe scaled to everyone eating, and which ingredients are at home. It "
        "replaces the last ideas; dishes in the food plan stay. Nothing is bought or planned.",
        "parameters": params(
            title=field("string", "The occasion, short, e.g. Party snacks"),
            day=field(
                "string", f"The day it is for, as {DATE}; null if they did not say", null=True
            ),
            meal=field("string", "Which meal; null if unclear", null=True, enum=list(dishes.MEALS)),
            guests=field(
                "integer", "People coming on top of the household (0 for just the household)"
            ),
            dishes={
                "type": "array",
                "description": f"Different dishes that suit what they asked (diet, time), "
                f"at most {dishes.MAX_DISHES}",
                "items": params(
                    name=field("string", "The dish's usual name, e.g. Paneer tikka"),
                    kind=field("string", "e.g. Starter, Main, Side, Sweet, Drink", null=True),
                    minutes=field("integer", "Cooking time in minutes", null=True),
                    time_note=field(
                        "string", "Waiting time to plan for, e.g. 1 hour to marinate", null=True
                    ),
                    tags={
                        "type": "array",
                        "description": "Up to 4 short facts, e.g. Vegetarian, Jain, Kid-friendly, "
                        "No deep-frying",
                        "items": {"type": "string"},
                    },
                    serves=field("integer", "People the amounts below are for"),
                    ingredients={
                        "type": "array",
                        "description": "Every ingredient with its amount for `serves` people",
                        "items": params(
                            name=field("string", "As a shopper buys it, e.g. Paneer, Onion"),
                            amount=field("number", "How much; null for to taste", null=True),
                            unit=field(
                                "string",
                                f"Prefer {UNITS} (pc for things counted, like onions) so it can be "
                                "checked against the pantry; tbsp, tsp or cup only for small "
                                "amounts; null with amount null",
                                null=True,
                            ),
                            staple=field(
                                "boolean",
                                "True for salt, water, oil and everyday spices: kept at home, "
                                "never bought",
                            ),
                        ),
                    },
                    steps={
                        "type": "array",
                        "description": "The method, one short step each",
                        "items": {"type": "string"},
                    },
                ),
            },
            follow_ups={
                "type": "array",
                "description": f"Up to {MAX_FOLLOW_UPS} short things they might say next, at most "
                f"{FOLLOW_UP_LENGTH} characters, e.g. Show lunch ideas, Make it Jain. [] for none.",
                "items": {"type": "string"},
            },
        ),
        "run": suggest_dishes,
    },
    {
        "name": "plan_dishes",
        "description": "Put dishes from the ideas into the household's food plan when they choose "
        "them, or take them off the plan (planned false).",
        "parameters": params(
            names={
                "type": "array",
                "description": "The dishes' names",
                "items": {"type": "string"},
            },
            planned=field("boolean", "True to plan them, false to take them off the plan"),
        ),
        "run": plan_dishes,
    },
    {
        "name": "set_dish_people",
        "description": 'Cook dishes for a different number of people ("make it for 12"); the '
        "recipe amounts follow.",
        "parameters": params(
            names={
                "type": "array",
                "description": "The dishes' names",
                "items": {"type": "string"},
            },
            people=field("integer", f"Everyone eating, 1 to {dishes.MAX_PEOPLE}"),
        ),
        "run": set_dish_people,
    },
    {
        "name": "add_dish_ingredients",
        "description": "Only when they ask: put what the dishes need and is not at home on the "
        "list, from the store orders go to (enough packs for the amounts); it also plans the "
        "dishes. Nothing is ordered. On Zepto it uses their past-order product names itself.",
        "parameters": params(
            names={
                "type": ["array", "null"],
                "description": "The dishes' names; null for the planned dishes on the board",
                "items": {"type": "string"},
            },
        ),
        "run": add_dish_ingredients,
    },
    {
        "name": "food_plan",
        "description": "The household's food plan: dishes planned (with day and what is still to "
        "buy) and the ones cooked lately.",
        "parameters": params(),
        "run": food_plan,
    },
    {
        "name": "mark_dish_cooked",
        "description": "When they say they cooked a planned dish: takes its ingredients off the "
        "pantry (staples are kept). If they say they used a different amount of something, give "
        "it in used.",
        "parameters": params(
            name=field("string", "The dish's name"),
            used={
                "type": ["array", "null"],
                "description": "Only ingredients used differently from the recipe; null if none",
                "items": params(
                    name=field("string", "The ingredient as the recipe names it"),
                    amount=field("number", "How much was really used (0 if none)"),
                    unit=field("string", UNITS),
                ),
            },
        ),
        "run": mark_dish_cooked,
    },
    {
        "name": "build_cart",
        "description": "Fill the household's Swiggy cart and get the bill to review. It "
        "replaces whatever is in their Swiggy cart. With lines null it uses the plan and the "
        "picks they added; with lines it uses exactly those. Nothing is ordered.",
        "parameters": params(
            cover_days=field("integer", COVER_DAYS, null=True),
            lines=CART_LINES,
        ),
        "run": build_cart,
    },
    {
        "name": "payment_options",
        "description": "How the household can pay for the cart now. Ask them which one, every "
        "time.",
        "parameters": params(),
        "run": payment_options,
    },
    {
        "name": "propose_order",
        "description": "Ask the household to confirm the reviewed cart with the payment they "
        "chose. It does NOT place the order: the household's tap on Confirm does.",
        "parameters": params(
            checkout_id=field("integer", "checkout_id from build_cart"),
            payment_choice=field("string", "The id of the option the household chose"),
        ),
        "run": propose_order,
    },
    {
        "name": "order_status",
        "description": "What happened to an order attempt, and its delivery once placed.",
        "parameters": params(checkout_id=field("integer", "checkout_id from build_cart")),
        "run": order_status,
    },
    {
        "name": "zepto_status",
        "description": "Whether Zepto is connected and where it delivers.",
        "parameters": params(),
        "run": zepto_status,
    },
    {
        "name": USUAL_TOOL,
        "description": "The products the household ordered on Zepto before, most ordered "
        "first. Zepto asks for this before any Zepto search, once per conversation; the "
        "first search does it on its own when this was not called.",
        "parameters": params(),
        "run": zepto_usual_products,
    },
    {
        "name": "search_zepto",
        "description": "Search Zepto for one product at the household's store, to link it "
        "to an item. It shows the household nothing: to show products, use show_products "
        "or show_range.",
        "parameters": params(
            query=field(
                "string",
                f"A concrete product, e.g. toned milk, or the exact name from {USUAL_TOOL}; "
                "never the household's words as they are",
            ),
        ),
        "run": search_zepto,
    },
    {
        "name": "link_zepto_product",
        "description": "Make a Zepto product the one boards use for an item. Only after the "
        "household picked it or agreed to your pick.",
        "parameters": params(
            item=ITEM,
            name=field("string", "The product's name as search_zepto gave it"),
            variant_id=field("string", "variant_id from search_zepto"),
            pack_amount=field("number", "Pack size from search_zepto"),
            pack_unit=field("string", "Pack unit from search_zepto"),
        ),
        "run": link_zepto_product,
    },
    {
        "name": "build_zepto_cart",
        "description": "Fill the household's Zepto cart and review it. It replaces whatever "
        "is in their Zepto cart. With lines null it uses the plan and the Zepto picks they "
        "added; with lines it uses exactly those. Nothing is ordered.",
        "parameters": params(
            cover_days=field("integer", COVER_DAYS, null=True),
            lines=ZEPTO_LINES,
        ),
        "run": build_zepto_cart,
    },
    {
        "name": "zepto_payment_options",
        "description": "How the household can pay Zepto for the cart now (Pantrio uses cash "
        "on delivery only, for now). Call it before every Zepto proposal and ask them.",
        "parameters": params(),
        "run": zepto_payment_options,
    },
    {
        "name": "propose_zepto_order",
        "description": "Get Zepto's preview of the reviewed cart and ask the household to "
        "confirm it. It does NOT place the order: the household's tap on Confirm does. When "
        "Zepto needs a drop zone, it returns the slots instead.",
        "parameters": params(
            order_id=ZEPTO_ORDER,
            payment_choice=field("string", "The id of the option the household chose"),
        ),
        "run": propose_zepto_order,
    },
    {
        "name": "choose_zepto_drop_zone",
        "description": "Tell Zepto where to drop the order: only a slot Zepto offered and the "
        "household chose.",
        "parameters": params(
            order_id=ZEPTO_ORDER,
            slot=field("string", "One of the slots propose_zepto_order returned, as given"),
        ),
        "run": choose_zepto_drop_zone,
    },
    {
        "name": "zepto_order_status",
        "description": "What happened to a Zepto order attempt. Delivery tracking is in the "
        "Zepto app.",
        "parameters": params(order_id=ZEPTO_ORDER),
        "run": zepto_order_status,
    },
    {
        "name": "settle_zepto_order",
        "description": "Only for an unclear Zepto order, after the household looked in the "
        "Zepto app: record whether it went through.",
        "parameters": params(
            order_id=ZEPTO_ORDER,
            placed=field("boolean", "True if they saw the order in the Zepto app"),
        ),
        "run": settle_zepto_order,
    },
    {
        "name": "import_zepto_orders",
        "description": "Bring the household's delivered Zepto orders into purchases and stock "
        "(read-only; up to 20 new orders a run).",
        "parameters": params(),
        "run": import_zepto_orders,
    },
    {
        "name": "zepto_products_to_link",
        "description": "Products from past Zepto orders not matched to a pantry item yet, most "
        "bought first.",
        "parameters": params(),
        "run": zepto_products_to_link,
    },
    {
        "name": "import_swiggy_orders",
        "description": "Bring the household's recent Swiggy orders (last 15 days) into "
        "purchases and stock.",
        "parameters": params(),
        "run": import_swiggy_orders,
    },
]

TOOLS_BY_NAME = {tool["name"]: tool for tool in TOOLS}
