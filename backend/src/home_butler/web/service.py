from collections import defaultdict
from datetime import timedelta

from sqlalchemy import or_, select

from home_butler.agent import confirmations
from home_butler.agent.conversation import run_turn
from home_butler.bot import members
from home_butler.core.errors import NotReadyError
from home_butler.db.models import (
    AgentConfirmation,
    CheckoutStatus,
    ConfirmationStatus,
    Item,
    SwiggyCheckout,
    ZeptoOrder,
)
from home_butler.households.service import STORES, get_household
from home_butler.meals import dishes
from home_butler.pantry.plan import build_plan
from home_butler.pantry.units import amount_text
from home_butler.shopping import picks
from home_butler.spending.service import list_purchases, weekly_spending

# What the web app shows: the shopping list, the dashboard, and a chat turn.
# Money is in paise (whole numbers); the page shows rupees.

OTHER = "Other"
DASHBOARD_WEEKS = 8
RECENT_DAYS = 30
RECENT_LIMIT = 10


# --------------------------------------------------
# 1. THE SHOPPING LIST
# --------------------------------------------------
# {"source": "cart" | "plan", "store", "store_name" (where orders go now), "checkout_id",
#  "cart_store", "cart_store_name", "fees_extra",
#  "groups": [{"category", "lines"}], "total_paise", "this_week_paise", "last_week_paise",
#  "note", "proposals", "board"}
# The list is the cart (Swiggy or Zepto) while an order waits for the household's OK,
# otherwise the plan and the picks the household added. "board" is the picks on show (or
# None). A Zepto cart's total is the items at Zepto's prices: fees_extra says fees come on top.
# Each line: {"name", "detail", "quantity", "price_paise", "pick_id", "image_url"};
# pick_id is set on an added pick, which can be taken off the list.


def list_line(name, detail, quantity, price_paise, pick_id=None, image_url=None):
    return {
        "name": name,
        "detail": detail,
        "quantity": quantity,
        "price_paise": price_paise,
        "pick_id": pick_id,
        "image_url": image_url,
    }


def grouped(lines_by_category):
    groups = []
    for category in sorted(lines_by_category, key=lambda c: (c == OTHER, c.lower())):
        groups.append({"category": category, "lines": lines_by_category[category]})
    return groups


def pending_proposals(session, household_id):
    # Orders waiting for the household's OK, from any of its chats, whose cart can still
    # be ordered (a newer cart or a decision ends them)
    return list(
        session.scalars(
            select(AgentConfirmation)
            .outerjoin(SwiggyCheckout, SwiggyCheckout.id == AgentConfirmation.checkout_id)
            .outerjoin(ZeptoOrder, ZeptoOrder.id == AgentConfirmation.zepto_order_id)
            .where(
                AgentConfirmation.household_id == household_id,
                AgentConfirmation.status == ConfirmationStatus.PENDING,
                or_(
                    SwiggyCheckout.status == CheckoutStatus.REVIEWED,
                    ZeptoOrder.status == CheckoutStatus.REVIEWED,
                ),
            )
            .order_by(AgentConfirmation.id)
        )
    )


def proposals_out(proposals):
    out = []
    for p in proposals:
        out.append({"id": p.id, "summary": p.summary, "store": p.store})
    return out


def waiting_cart(session, proposals):
    # The cart (Swiggy checkout or Zepto order) of the newest order waiting for an OK. A
    # cart reviewed but never proposed (or declined) is not shown: the plan may have changed.
    if not proposals:
        return None
    return confirmations.order_of(session, proposals[-1])


def cart_list(session, checkout):
    item_ids = [line["item_id"] for line in checkout.lines if line.get("item_id")]
    categories = {}
    if item_ids:
        for item in session.scalars(select(Item).where(Item.id.in_(item_ids))):
            categories[item.id] = item.category

    by_category = defaultdict(list)
    for line in checkout.lines:
        # Picks the household added keep their own group ("For white sauce pasta")
        category = line.get("group") or categories.get(line.get("item_id")) or OTHER
        by_category[category].append(
            list_line(
                line["name"],
                line.get("variant") or line.get("size"),
                line["quantity"],
                line.get("price_paise"),
            )
        )
    return grouped(by_category)


def plan_list(statuses):
    by_category = defaultdict(list)
    for status in statuses:
        line = status["line"]
        if line is None or line["order_amount"] <= 0:
            continue
        by_category[status["category"] or OTHER].append(
            list_line(
                status["name"],
                amount_text(line["order_amount"], status["unit"]),
                line["packs"],
                None,
            )
        )
    return grouped(by_category)


def added_groups(session, household_id):
    # Picks the household added (of the store it orders from), grouped by what they were
    # for, after the plan
    by_title = defaultdict(list)
    for pick in picks.waiting_picks(session, household_id):
        price = pick.price_paise * pick.quantity if pick.price_paise is not None else None
        by_title[picks.group_name(pick)].append(
            list_line(
                pick.name or pick.wanted, pick.size, pick.quantity, price, pick.id, pick.image_url
            )
        )
    groups = []
    for title, lines in by_title.items():
        groups.append({"category": title, "lines": lines})
    return groups


def shopping_list(session, household_id, today):
    weeks = weekly_spending(session, household_id, today, 2)
    store = get_household(session, household_id).store
    result = {
        "source": "plan",
        "store": store,
        "store_name": STORES[store],
        "checkout_id": None,
        "cart_store": None,
        "cart_store_name": None,
        "fees_extra": False,
        "groups": [],
        "total_paise": None,
        "this_week_paise": weeks[0]["total_paise"],
        "last_week_paise": weeks[1]["total_paise"],
        "note": None,
        "board": picks.board(session, household_id),
        "dishes": dishes.board(session, household_id, today),  # dish ideas on show, or None
    }

    proposals = pending_proposals(session, household_id)
    result["proposals"] = proposals_out(proposals)
    checkout = waiting_cart(session, proposals)
    if checkout is not None:
        store = proposals[-1].store
        result["source"] = "cart"
        result["checkout_id"] = checkout.id
        result["cart_store"] = store
        result["cart_store_name"] = STORES[store]
        result["groups"] = cart_list(session, checkout)
        if store == "zepto":
            result["total_paise"] = checkout.items_paise
            result["fees_extra"] = True
        else:
            result["total_paise"] = checkout.total_paise
        return result

    try:
        result["groups"] = plan_list(build_plan(session, household_id, today))
    except NotReadyError as exc:
        result["note"] = str(exc)
    result["groups"] += added_groups(session, household_id)
    if not result["groups"] and result["note"] is None:
        result["note"] = "Nothing to buy right now, or I need to know more about your items"
    return result


# --------------------------------------------------
# 2. THE DASHBOARD
# --------------------------------------------------


def dashboard(session, household_id, today):
    household = get_household(session, household_id)

    weeks = []
    for week in weekly_spending(session, household_id, today, DASHBOARD_WEEKS):
        weeks.append(
            {
                "week_start": week["week_start"].isoformat(),
                "total_paise": week["total_paise"],
                "by_category": week["by_category"],
                "over_budget": week["over_budget"],
            }
        )

    pantry = []
    note = None
    try:
        statuses = build_plan(session, household_id, today)
    except NotReadyError as exc:
        statuses = []
        note = str(exc)
    for status in statuses:
        stock = None
        if status["stock"] is not None:
            stock = amount_text(status["stock"], status["unit"])
        days = status["days_left"]
        pantry.append(
            {
                "name": status["name"],
                "category": status["category"] or OTHER,
                "stock": stock,
                "days_left": round(days, 1) if days is not None else None,
                "needs_info": status["needs_info"],
            }
        )

    recent = []
    since = today - timedelta(days=RECENT_DAYS)
    purchases = list_purchases(session, household_id, start=since, end=today)
    for purchase in sorted(purchases, key=lambda p: (p.bought_on, p.id), reverse=True):
        recent.append(
            {
                "bought_on": purchase.bought_on.isoformat(),
                "source": purchase.source,
                "store": purchase.store,
                "total_paise": purchase.total_paise,
                "lines": len(purchase.lines),
            }
        )

    return {
        "household": household.name,
        "budget_paise": household.weekly_budget_paise,
        "weeks": weeks,
        "pantry": pantry,
        "pantry_note": note,
        "purchases": recent[:RECENT_LIMIT],
    }


# --------------------------------------------------
# 3. A CHAT TURN FROM THE WEB APP
# --------------------------------------------------


async def web_turn(session, model, gateways, locks, member, text, now):
    # The web app shares the conversation of the person's private chat with the bot
    user_id = member.telegram_user_id
    chat = members.chat_for_message(session, user_id, False, user_id, now)
    session.commit()

    turn = await run_turn(
        session,
        model,
        gateways,
        locks,
        household_id=chat.household_id,
        text=text,
        conversation_id=chat.conversation_id,
        now=now,
    )
    chat.conversation_id = turn["conversation"].id
    session.commit()
    return turn
