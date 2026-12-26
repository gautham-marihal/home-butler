import math

from sqlalchemy import select

from home_butler.core.errors import ConflictError, NotFoundError, NotReadyError
from home_butler.core.text import name_key
from home_butler.db.models import (
    Dish,
    DishPhoto,
    DishStatus,
    Item,
    PickState,
    StockEvent,
    StockEventKind,
)
from home_butler.households.service import get_household, require_residents, residents
from home_butler.pantry.items import find_item, in_item_unit
from home_butler.pantry.packs import parse_pack
from home_butler.pantry.plan import build_plan
from home_butler.pantry.units import UNITS, BaseUnit, amount_text, to_base
from home_butler.shopping import picks
from home_butler.zepto import catalog as zepto_catalog

# Dish ideas for a meal ("snacks for Saturday's party, 5 guests") and the food plan.
# The agent's model writes each recipe for `serves` people; this code scales it to the
# people eating, checks every ingredient against the pantry, puts what is missing on the
# list through the store's search, and takes ingredients off the pantry once a dish is
# cooked (stock events of kind COOKED, which everyday usage is not learned from).
#
# An ingredient as kept: {"name", "amount" (number or None: to taste), "unit" (text or
# None), "staple" (salt, water, common spices: assumed at home, never bought or taken off)}

MAX_DISHES = 6  # ideas on one board
MAX_INGREDIENTS = 25
MAX_STEPS = 15
MAX_PEOPLE = 50
MEALS = ("breakfast", "lunch", "snacks", "dinner")
NAME_LENGTH = 120
STEP_LENGTH = 400
COOKED_SHOWN = 10  # cooked dishes the food plan lists


# --------------------------------------------------
# 1. READ THE MODEL'S RECIPES
# --------------------------------------------------


def clean(value, length):
    return " ".join(str(value or "").split())[:length]


def clean_ingredient(given):
    name = clean(given.get("name"), NAME_LENGTH)
    if not name:
        raise ValueError("Every ingredient needs a name")
    amount = given.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, int | float) or amount <= 0:
        amount = None  # to taste
    unit = clean(given.get("unit"), 20) or None
    return {
        "name": name,
        "amount": float(amount) if amount is not None else None,
        "unit": unit,
        "staple": bool(given.get("staple")),
    }


def clean_recipe(given):
    name = clean(given.get("name"), NAME_LENGTH)
    if not name:
        raise ValueError("Every dish needs a name")
    serves = given.get("serves")
    if isinstance(serves, bool) or not isinstance(serves, int) or not 1 <= serves <= MAX_PEOPLE:
        raise ValueError(f"{name}: say how many people the recipe serves (1 to {MAX_PEOPLE})")
    ingredients = [clean_ingredient(i) for i in given.get("ingredients") or []]
    steps = [clean(s, STEP_LENGTH) for s in given.get("steps") or [] if clean(s, STEP_LENGTH)]
    if not ingredients or not steps:
        raise ValueError(f"{name}: a recipe needs ingredients and steps")
    if len(ingredients) > MAX_INGREDIENTS or len(steps) > MAX_STEPS:
        raise ValueError(f"{name}: at most {MAX_INGREDIENTS} ingredients and {MAX_STEPS} steps")
    minutes = given.get("minutes")
    if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes <= 0:
        minutes = None
    tags = [clean(t, 30) for t in given.get("tags") or [] if clean(t, 30)][:6]
    return {
        "name": name,
        "kind": clean(given.get("kind"), 40) or None,
        "minutes": minutes,
        "time_note": clean(given.get("time_note"), 120) or None,
        "tags": tags,
        "serves": serves,
        "ingredients": ingredients,
        "steps": steps,
    }


# --------------------------------------------------
# 2. SCALE A RECIPE AND CHECK THE PANTRY
# --------------------------------------------------


def base_unit_of(unit):
    if unit is None or unit.strip().lower() not in UNITS:
        return None
    return UNITS[unit.strip().lower()][0]


def scaled_amount(ingredient, factor):
    # The amount for the people eating; whole pieces are rounded up (3 capsicums, not 2.6)
    if ingredient["amount"] is None:
        return None
    amount = ingredient["amount"] * factor
    if base_unit_of(ingredient["unit"]) is BaseUnit.PIECE:
        return float(math.ceil(amount - 1e-9))
    return amount


def nice(amount):
    if amount >= 100:
        return f"{round(amount / 5) * 5:g}"  # 903 g reads as 905 g
    return f"{round(amount, 1):g}"


def amount_label(amount, unit):
    # "900 g", "1.5 kg", "3 tbsp", "2" or "to taste"
    if amount is None:
        return "to taste"
    if base_unit_of(unit) in (BaseUnit.GRAM, BaseUnit.MILLILITRE):
        quantity = to_base(amount, unit)
        return amount_text(float(nice(quantity["amount"])), quantity["unit"])
    if unit is None or base_unit_of(unit) is BaseUnit.PIECE:
        return nice(amount)
    return f"{nice(amount)} {unit}"


def pantry_stocks(session, household_id, today):
    # Item id -> stock today in the item's unit (None when never heard of)
    try:
        statuses = build_plan(session, household_id, today)
    except NotReadyError:
        return {}
    return {s["item_id"]: s["stock"] for s in statuses}


def needed(session, household_id, ingredient, amount):
    # (item, need, unit): the pantry item (None when not tracked) and the amount in base
    # units (the item's, or the recipe's own when not tracked). need is None when the amount
    # cannot be compared (to taste, or "2 cups" of an item kept in g).
    item = find_item(session, household_id, ingredient["name"])
    unit = item.unit if item is not None else None
    if amount is None or base_unit_of(ingredient["unit"]) is None:
        return item, None, unit
    quantity = to_base(amount, ingredient["unit"])
    if item is not None and quantity["unit"] != item.unit:
        return item, None, unit
    return item, quantity["amount"], quantity["unit"]


def check_lines(session, household_id, dish, stocks):
    # Every ingredient for the people eating, with its state: at_home, buy or staple
    factor = dish.people / dish.serves
    lines = []
    for ingredient in dish.ingredients:
        amount = scaled_amount(ingredient, factor)
        line = {
            "name": ingredient["name"],
            "text": amount_label(amount, ingredient["unit"]),
            "state": "staple",
            "note": "Usually at home",
            "item_id": None,
            "need": None,  # base units (the item's, or the recipe's if untracked), if known
            "item_unit": None,
        }
        if not ingredient["staple"]:
            item, need, unit = needed(session, household_id, ingredient, amount)
            stock = stocks.get(item.id) if item is not None else None
            line["state"], line["note"] = "buy", None
            line["need"], line["item_unit"] = need, unit
            if item is not None:
                line["item_id"] = item.id
            if stock is not None and stock > 0:
                note = f"About {amount_text(stock, item.unit)} at home"
                if need is None or stock >= need:
                    line["state"], line["note"] = "at_home", note
                else:
                    line["note"] = note  # some at home, not enough
        lines.append(line)
    return lines


# --------------------------------------------------
# 3. IDEAS: THE BOARD OF DISHES
# --------------------------------------------------


def people_for(session, household_id, extra_people):
    if isinstance(extra_people, bool) or not isinstance(extra_people, int) or extra_people < 0:
        raise ValueError("Guests must be 0 or more")
    people = require_residents(session, household_id) + extra_people
    if not 1 <= people <= MAX_PEOPLE:
        raise ValueError(f"Cook for 1 to {MAX_PEOPLE} people")
    return people


def put_away_ideas(session, household_id):
    # Ideas never chosen go; planned dishes stay in the food plan, off the board.
    # Through the session (not a bulk delete), so dishes it holds stay correct.
    for dish in session.scalars(select(Dish).where(Dish.household_id == household_id)):
        if dish.status is DishStatus.SUGGESTED:
            session.delete(dish)
        else:
            dish.shown = False
    session.flush()


def cached_photo(session, name):
    return session.scalar(select(DishPhoto).where(DishPhoto.name_key == name_key(name)[:120]))


def suggest(session, household_id, title, day, meal, extra_people, recipes, now):
    # The new board of ideas replaces the last one; dishes in the food plan stay there
    title = clean(title, NAME_LENGTH)
    if not title:
        raise ValueError("Give the ideas a title, e.g. Party snacks")
    if meal is not None and meal not in MEALS:
        raise ValueError(f"The meal is one of {', '.join(MEALS)}")
    people = people_for(session, household_id, extra_people)
    cleaned = [clean_recipe(r) for r in recipes]
    if not cleaned:
        raise ValueError("Suggest at least one dish")
    if len(cleaned) > MAX_DISHES:
        raise ValueError(f"At most {MAX_DISHES} dishes at a time")

    put_away_ideas(session, household_id)
    dishes = []
    for recipe in cleaned:
        dishes.append(
            Dish(
                household_id=household_id,
                title=title,
                day=day,
                meal=meal,
                people=people,
                status=DishStatus.SUGGESTED,
                shown=True,
                photo=cached_photo(session, recipe["name"]),
                created_at=now,
                **recipe,
            )
        )
    session.add_all(dishes)
    session.flush()
    return dishes


def shown_dishes(session, household_id):
    return list(
        session.scalars(
            select(Dish)
            .where(Dish.household_id == household_id, Dish.shown.is_(True))
            .order_by(Dish.id)
        )
    )


def photo_out(photo):
    if photo is None or photo.source == "none" or not photo.url:
        return None
    return {
        "url": photo.url,
        "source": photo.source,
        "alt": photo.alt,
        "photographer": photo.photographer,
        "photographer_url": photo.photographer_url,
    }


def ingredient_out(line):
    # take_off: what "Cooked" takes off the pantry item (in the item's unit), or None when
    # the pantry does not track it or the amounts cannot be compared
    take_off = None
    if line["item_id"] is not None and line["need"] is not None and line["state"] != "staple":
        take_off = {"amount": line["need"], "unit": line["item_unit"]}
        take_off["text"] = amount_text(line["need"], line["item_unit"])
    return {
        "name": line["name"],
        "text": line["text"],
        "state": line["state"],
        "note": line["note"],
        "take_off": take_off,
    }


def dish_out(session, dish, stocks):
    lines = check_lines(session, dish.household_id, dish, stocks)
    at_home = sum(1 for line in lines if line["state"] != "buy")
    return {
        "id": dish.id,
        "title": dish.title,
        "day": dish.day,
        "meal": dish.meal,
        "people": dish.people,
        "name": dish.name,
        "kind": dish.kind,
        "minutes": dish.minutes,
        "time_note": dish.time_note,
        "tags": dish.tags,
        "status": dish.status,
        "ingredients": [ingredient_out(line) for line in lines],
        "steps": dish.steps,
        "at_home": at_home,
        "total": len(lines),
        "to_buy": len(lines) - at_home,
        "photo": photo_out(dish.photo),
        "used": dish.used,
        "cooked_at": dish.cooked_at,
    }


def board(session, household_id, today):
    # {"title", "day", "meal", "people", "dishes"} for the ideas on show, or None
    dishes = shown_dishes(session, household_id)
    if not dishes:
        return None
    stocks = pantry_stocks(session, household_id, today)
    first = dishes[0]
    return {
        "title": first.title,
        "day": first.day,
        "meal": first.meal,
        "people": first.people,
        "household_people": residents(session, household_id),  # "your family + 5 guests"
        "dishes": [dish_out(session, d, stocks) for d in dishes],
    }


def close_board(session, household_id):
    put_away_ideas(session, household_id)


# --------------------------------------------------
# 4. THE FOOD PLAN
# --------------------------------------------------


def household_dish(session, household_id, dish_id):
    dish = session.get(Dish, dish_id)
    if dish is None or dish.household_id != household_id:
        raise NotFoundError(f"Dish {dish_id} not found")
    return dish


def find_dish(session, household_id, name):
    # A dish on the board or in the plan by name (newest first), for the assistant
    key = name_key(name)
    for dish in session.scalars(
        select(Dish).where(Dish.household_id == household_id).order_by(Dish.id.desc())
    ):
        if name_key(dish.name) == key:
            return dish
    raise NotFoundError(f"No dish called {name} on the board or in the plan")


def plan_dish(session, household_id, dish_id, now):
    dish = household_dish(session, household_id, dish_id)
    if dish.status is DishStatus.COOKED:
        raise ConflictError(f"{dish.name} is already cooked")
    if dish.status is DishStatus.SUGGESTED:
        dish.status = DishStatus.PLANNED
        dish.planned_at = now
    session.flush()
    return dish


def unplan_dish(session, household_id, dish_id):
    # Back to an idea when it is on the board; else gone
    dish = household_dish(session, household_id, dish_id)
    if dish.status is DishStatus.COOKED:
        raise ConflictError(f"{dish.name} is cooked; undo that first")
    if dish.shown:
        dish.status = DishStatus.SUGGESTED
        dish.planned_at = None
    else:
        session.delete(dish)
    session.flush()


def set_people(session, household_id, dish_id, people):
    dish = household_dish(session, household_id, dish_id)
    if dish.status is DishStatus.COOKED:
        raise ConflictError(f"{dish.name} is already cooked")
    if isinstance(people, bool) or not isinstance(people, int) or not 1 <= people <= MAX_PEOPLE:
        raise ValueError(f"Cook for 1 to {MAX_PEOPLE} people")
    dish.people = people
    session.flush()
    return dish


def food_plan(session, household_id, today):
    # {"planned": [...], "cooked": [...]}: what is planned (by day) and the latest cooked
    stocks = pantry_stocks(session, household_id, today)
    planned = session.scalars(
        select(Dish)
        .where(Dish.household_id == household_id, Dish.status == DishStatus.PLANNED)
        .order_by(Dish.day.is_(None), Dish.day, Dish.id)
    )
    cooked = session.scalars(
        select(Dish)
        .where(Dish.household_id == household_id, Dish.status == DishStatus.COOKED)
        .order_by(Dish.cooked_at.desc())
        .limit(COOKED_SHOWN)
    )
    return {
        "planned": [dish_out(session, d, stocks) for d in planned],
        "cooked": [dish_out(session, d, stocks) for d in cooked],
        "household_people": residents(session, household_id),
    }


# --------------------------------------------------
# 5. COOKED: TAKE THE INGREDIENTS OFF THE PANTRY
# --------------------------------------------------


def used_amounts(session, lines, amounts):
    # {ingredient name key: base amount of its item} from [{"name", "amount", "unit"}]: the
    # amounts the household says they really used. Refuses a unit the item is not measured
    # in, and names that are not ingredients of the dish.
    lines_by_key = {name_key(line["name"]): line for line in lines}
    given = {}
    for entry in amounts or []:
        line = lines_by_key.get(name_key(entry["name"]))
        if line is None or line["item_id"] is None:
            raise ValueError(f"{entry['name']} is not a tracked ingredient of this dish")
        amount = entry["amount"]
        if isinstance(amount, bool) or not isinstance(amount, int | float) or amount < 0:
            raise ValueError(f"Say how much {entry['name']} was used (0 or more)")
        item = session.get(Item, line["item_id"])
        given[name_key(entry["name"])] = in_item_unit(item, amount, entry["unit"])["amount"]
    return given


def mark_cooked(session, household_id, dish_id, today, now, amounts=None):
    # Takes each tracked ingredient off its item (staples are kept as they are).
    # amounts: [{"name", "amount", "unit"}] for ingredients used differently (0: not used).
    dish = household_dish(session, household_id, dish_id)
    if dish.status is DishStatus.COOKED:
        raise ConflictError(f"{dish.name} is already marked as cooked")
    lines = check_lines(session, household_id, dish, stocks={})
    given = used_amounts(session, lines, amounts)

    used = []
    for line in lines:
        if line["item_id"] is None:
            continue
        amount = given.get(name_key(line["name"]), line["need"])
        if amount is None or amount <= 0:
            continue
        event = StockEvent(kind=StockEventKind.COOKED, day=today, amount=float(amount))
        event.source = "dish"
        # Through the item, so stock it already holds in this session counts the dish
        item = session.get(Item, line["item_id"])
        item.stock_events.append(event)
        session.flush()
        used.append(
            {
                "name": line["name"],
                "item_id": line["item_id"],
                "amount": float(amount),
                "unit": line["item_unit"],
                "text": amount_text(float(amount), line["item_unit"]),
                "event_id": event.id,
            }
        )

    dish.status = DishStatus.COOKED
    dish.cooked_at = now
    dish.used = used
    session.flush()
    return dish


def undo_cooked(session, household_id, dish_id):
    dish = household_dish(session, household_id, dish_id)
    if dish.status is not DishStatus.COOKED:
        raise ConflictError(f"{dish.name} is not marked as cooked")
    for entry in dish.used or []:
        event = session.get(StockEvent, entry["event_id"])
        if event is not None and event.kind is StockEventKind.COOKED:
            item = event.item
            session.delete(event)
            session.flush()
            session.expire(item, ["stock_events"])  # as pantry/items.py does
    dish.status = DishStatus.PLANNED
    dish.cooked_at = None
    dish.used = None
    session.flush()
    return dish


# --------------------------------------------------
# 6. WHAT IS MISSING, ONTO THE LIST
# --------------------------------------------------


def shopping_needs(session, household_id, dishes, today):
    # The ingredients to buy for these dishes together: two dishes needing 500 g of onion
    # each need 1 kg, whatever is at home for one of them. [{"name", "need", "unit"}]
    stocks = pantry_stocks(session, household_id, today)
    totals = {}
    for dish in dishes:
        for line in check_lines(session, household_id, dish, stocks={}):
            if line["state"] == "staple":
                continue
            # One pantry item (named "onion" or "onions") or else one name
            key = line["item_id"] if line["item_id"] is not None else name_key(line["name"])
            total = totals.setdefault(
                key,
                {
                    "name": line["name"],
                    "item_id": line["item_id"],
                    "need": 0.0,
                    "unit": line["item_unit"],
                    "known": True,
                },
            )
            if line["need"] is None:
                total["known"] = False
            else:
                total["need"] += line["need"]

    wanted = []
    for total in totals.values():
        stock = stocks.get(total["item_id"]) if total["item_id"] is not None else None
        if stock is not None and stock > 0 and (not total["known"] or stock >= total["need"]):
            continue  # enough at home (or at home, amount not comparable)
        need = None
        if total["known"] and total["unit"] is not None:
            need = max(total["need"] - (stock or 0.0), 0.0)
        wanted.append({"name": total["name"], "need": need, "unit": total["unit"]})
    return wanted


def packs_for(pick, want):
    # Enough packs of the store's product to cover what is missing, when both sizes are known
    pack = parse_pack(pick.size)
    if want["need"] is None or pack is None or pack["unit"] != want["unit"] or pack["amount"] <= 0:
        return 1
    return min(max(math.ceil(want["need"] / pack["amount"] - 1e-9), 1), picks.MAX_PACKS)


def usual_query(name, usual):
    # Zepto asks for its past-order product names as search words where one fits: the
    # first (most ordered) product whose name has every word of the ingredient
    wanted = set(name_key(name).split())
    for product in usual:
        if wanted <= set(name_key(product["name"]).split()):
            return product["name"]
    return None


async def add_missing(session, gateways, household_id, dishes, now, today):
    # Searches the household's store for what the dishes need and is not at home, and puts
    # each product found on the list (the next cart). Nothing is ordered here.
    # Returns {"added": [{"for", "product", "packs"}], "not_added": [{"for", "why"}]}
    if not dishes:
        raise ValueError("Choose a dish first")
    wanted = shopping_needs(session, household_id, dishes, today)
    result = {"added": [], "not_added": []}
    if not wanted:
        return result
    usual = []
    if get_household(session, household_id).store == "zepto":
        usual = await zepto_catalog.usual_products(
            session, gateways["zepto"], household_id, now=now
        )

    title = dishes[0].title
    # Each search replaces the board's picks not yet added, so every chunk is added before
    # the next one is searched
    for start in range(0, len(wanted), picks.MAX_WANTED):
        chunk = wanted[start : start + picks.MAX_WANTED]
        found = await picks.find_picks(
            session,
            gateways,
            household_id,
            title=title,
            wanted=[
                {"name": w["name"], "query": usual_query(w["name"], usual), "packs": None}
                for w in chunk
            ],
            now=now,
            today=today,
        )
        by_name = {name_key(w["name"]): w for w in chunk}
        for pick in found:
            want = by_name[name_key(pick.wanted)]
            if not picks.can_add(pick):
                why = pick.note or f"{pick.name} is out of stock"
                result["not_added"].append({"for": pick.wanted, "why": why})
                continue
            picks.add_pick(session, household_id, pick.id, now)  # the store's rules
            pick.state = PickState.TO_BUY  # needed for the dish, whatever else is at home
            pick.quantity = packs_for(pick, want)
            result["added"].append(
                {"for": pick.wanted, "product": pick.name, "packs": pick.quantity}
            )
    session.flush()
    return result
