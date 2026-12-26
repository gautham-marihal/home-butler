import pytest
from sqlalchemy import select

from home_butler.bot import chat
from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.db.models import DishStatus, Pick, StockEvent, StockEventKind
from home_butler.meals import dishes
from home_butler.pantry import items
from tests.conftest import NOW
from tests.integration.helpers import READING, TODAY, make_household, stock
from tests.integration.test_zepto_picks import zepto_home
from tests.zepto_fakes import zepto_product

# Dish ideas, the food plan, "cooked" and the missing ingredients onto the list. Every
# recipe, amount, pantry reading and product here is a test input, not real data.

PARTY = "Test party snacks"


# --------------------------------------------------
# 1. HELPERS
# --------------------------------------------------


def ingredient(name, amount, unit, staple=False):
    return {"name": name, "amount": amount, "unit": unit, "staple": staple}


def recipe(name="Test paneer tikka", serves=4, ingredients=None):
    # A test recipe for `serves` people, as the agent's model would write it
    if ingredients is None:
        ingredients = [
            ingredient("Paneer", 400, "g"),
            ingredient("Capsicum", 2, "pc"),
            ingredient("Curd", 1, "cup"),
            ingredient("Salt", None, None, staple=True),
        ]
    return {
        "name": name,
        "kind": "Starter",
        "minutes": 30,
        "time_note": "1 hour to marinate",
        "tags": ["Vegetarian"],
        "serves": serves,
        "ingredients": ingredients,
        "steps": ["Test step one", "Test step two"],
    }


def home_with_pantry(session):
    # 4 people; 500 g of paneer and 10 capsicums at home (test readings)
    hid = make_household(session, 4)
    paneer = items.add_item(session, hid, "Paneer", "g")
    capsicum = items.add_item(session, hid, "Capsicum", "pc")
    stock(session, paneer.id, READING, TODAY, 500, "g")
    stock(session, capsicum.id, READING, TODAY, 10, "pc")
    session.commit()
    return hid, paneer, capsicum


def suggest(session, hid, recipes=None, guests=5):
    made = dishes.suggest(
        session, hid, PARTY, TODAY, "snacks", guests, recipes or [recipe()], now=NOW
    )
    session.commit()
    return made


def at_home(session, hid):
    return dishes.pantry_stocks(session, hid, TODAY)


def lines_of(session, dish):
    out = dishes.dish_out(session, dish, dishes.pantry_stocks(session, dish.household_id, TODAY))
    return out, {i["name"]: i for i in out["ingredients"]}


# --------------------------------------------------
# 2. RECIPES SCALED AND CHECKED AGAINST THE PANTRY
# --------------------------------------------------


def test_recipe_is_scaled_to_everyone_and_checked_against_the_pantry(session):
    hid, _, _ = home_with_pantry(session)
    (dish,) = suggest(session, hid)

    assert dish.people == 9  # 4 at home + 5 guests
    out, lines = lines_of(session, dish)
    # 400 g for 4 -> 900 g for 9: 500 g at home is not enough
    assert lines["Paneer"]["text"] == "900 g"
    assert lines["Paneer"]["state"] == "buy"
    assert lines["Paneer"]["note"] == "About 500 g at home"
    # 2 for 4 -> 4.5, rounded up to whole pieces; 10 at home
    assert lines["Capsicum"]["text"] == "5"
    assert lines["Capsicum"]["state"] == "at_home"
    # Not tracked by the pantry: bought; staples are never bought
    assert lines["Curd"]["text"] == "2.2 cup"
    assert lines["Curd"]["state"] == "buy"
    assert lines["Salt"]["text"] == "to taste"
    assert lines["Salt"]["state"] == "staple"
    assert (out["at_home"], out["total"], out["to_buy"]) == (2, 4, 2)
    assert lines["Paneer"]["take_off"]["text"] == "900 g"
    assert lines["Curd"]["take_off"] is None


def test_more_people_scale_the_amounts(session):
    hid, _, _ = home_with_pantry(session)
    (dish,) = suggest(session, hid, guests=0)
    _, lines = lines_of(session, dish)
    assert lines["Paneer"]["state"] == "at_home"  # 400 g for 4: 500 g is enough

    dishes.set_people(session, hid, dish.id, 12)
    _, lines = lines_of(session, dish)
    assert lines["Paneer"]["text"] == "1.2 kg"
    assert lines["Paneer"]["state"] == "buy"
    with pytest.raises(ValueError, match="1 to 50"):
        dishes.set_people(session, hid, dish.id, 0)


def test_recipes_are_checked(session):
    hid, _, _ = home_with_pantry(session)
    no_serves = {**recipe(), "serves": 0}
    no_steps = {**recipe(), "steps": []}
    with pytest.raises(ValueError, match="how many people"):
        suggest(session, hid, [no_serves])
    with pytest.raises(ValueError, match="ingredients and steps"):
        suggest(session, hid, [no_steps])
    with pytest.raises(ValueError, match="At most 6"):
        suggest(session, hid, [recipe(f"Test dish {n}") for n in range(7)])
    with pytest.raises(ValueError, match="Guests"):
        suggest(session, hid, guests=-1)


# --------------------------------------------------
# 3. IDEAS AND THE FOOD PLAN
# --------------------------------------------------


def test_new_ideas_replace_old_ones_but_planned_dishes_stay(session):
    hid, _, _ = home_with_pantry(session)
    first, second = suggest(session, hid, [recipe("Test tikka"), recipe("Test chaat")])
    dishes.plan_dish(session, hid, first.id, NOW)

    (new,) = suggest(session, hid, [recipe("Test samosa")])
    board = dishes.board(session, hid, TODAY)
    assert [d["name"] for d in board["dishes"]] == ["Test samosa"]
    with pytest.raises(NotFoundError):
        dishes.find_dish(session, hid, second.name)  # not chosen: gone
    plan = dishes.food_plan(session, hid, TODAY)
    assert [d["name"] for d in plan["planned"]] == ["Test tikka"]

    # Off the plan again: gone, as it is not on the board any more
    dishes.unplan_dish(session, hid, first.id)
    assert dishes.food_plan(session, hid, TODAY)["planned"] == []
    # On the board: back to an idea
    dishes.plan_dish(session, hid, new.id, NOW)
    dishes.unplan_dish(session, hid, new.id)
    assert new.status == DishStatus.SUGGESTED

    dishes.close_board(session, hid)
    assert dishes.board(session, hid, TODAY) is None


def test_dishes_belong_to_their_household(session):
    hid, _, _ = home_with_pantry(session)
    other = make_household(session, 1)
    (dish,) = suggest(session, hid)
    with pytest.raises(NotFoundError):
        dishes.plan_dish(session, other, dish.id, NOW)
    with pytest.raises(NotFoundError):
        dishes.find_dish(session, other, "Test paneer tikka")
    assert dishes.find_dish(session, hid, "test PANEER tikka").id == dish.id


# --------------------------------------------------
# 4. COOKED: OFF THE PANTRY, AND UNDO
# --------------------------------------------------


def test_cooked_takes_the_ingredients_off_and_undo_puts_them_back(session):
    hid, paneer, capsicum = home_with_pantry(session)
    (dish,) = suggest(session, hid, guests=0)  # 400 g paneer, 2 capsicums for 4
    dishes.plan_dish(session, hid, dish.id, NOW)

    dishes.mark_cooked(session, hid, dish.id, TODAY, NOW)
    session.commit()
    assert dish.status == DishStatus.COOKED
    assert {u["name"]: u["text"] for u in dish.used} == {"Paneer": "400 g", "Capsicum": "2 pc"}
    assert at_home(session, hid)[paneer.id] == pytest.approx(100)
    assert at_home(session, hid)[capsicum.id] == pytest.approx(8)
    with pytest.raises(ConflictError):
        dishes.mark_cooked(session, hid, dish.id, TODAY, NOW)

    dishes.undo_cooked(session, hid, dish.id)
    session.commit()
    assert dish.status == DishStatus.PLANNED
    assert at_home(session, hid)[paneer.id] == pytest.approx(500)
    cooked = session.scalars(select(StockEvent).where(StockEvent.kind == StockEventKind.COOKED))
    assert list(cooked) == []


def test_cooked_with_amounts_used_differently(session):
    hid, paneer, capsicum = home_with_pantry(session)
    (dish,) = suggest(session, hid, guests=0)
    used = [
        {"name": "paneer", "amount": 0.3, "unit": "kg"},
        {"name": "Capsicum", "amount": 0, "unit": "pc"},  # none used
    ]
    dishes.mark_cooked(session, hid, dish.id, TODAY, NOW, used)
    assert {u["name"]: u["text"] for u in dish.used} == {"Paneer": "300 g"}
    assert at_home(session, hid)[capsicum.id] == pytest.approx(10)


def test_cooked_refuses_wrong_units_and_other_ingredients(session):
    hid, _, _ = home_with_pantry(session)
    (dish,) = suggest(session, hid, guests=0)
    with pytest.raises(ValueError, match="measured in g"):
        dishes.mark_cooked(
            session, hid, dish.id, TODAY, NOW, [{"name": "Paneer", "amount": 1, "unit": "l"}]
        )
    with pytest.raises(ValueError, match="not a tracked ingredient"):
        dishes.mark_cooked(
            session, hid, dish.id, TODAY, NOW, [{"name": "Curd", "amount": 1, "unit": "g"}]
        )


# --------------------------------------------------
# 5. WHAT IS MISSING, ONTO THE LIST
# --------------------------------------------------


def test_shopping_needs_add_up_dishes_and_take_off_what_is_home(session):
    hid, _, _ = home_with_pantry(session)
    tikka = recipe("Test tikka", ingredients=[ingredient("Paneer", 400, "g")])
    bhurji = recipe("Test bhurji", ingredients=[ingredient("paneer", 0.4, "kg")])
    both = suggest(session, hid, [tikka, bhurji], guests=0)
    # 400 g + 400 g, each fine alone, but 800 g together: 300 g more than the 500 g at home
    (need,) = dishes.shopping_needs(session, hid, both, TODAY)
    assert need["name"] == "Paneer"
    assert need["need"] == pytest.approx(300)


@pytest.mark.anyio
async def test_missing_ingredients_go_on_the_list_from_zepto(session):
    hid, gateway, zepto = await zepto_home(session)
    paneer = items.add_item(session, hid, "Paneer", "g")
    stock(session, paneer.id, READING, TODAY, 100, "g")
    zepto.past = [("Test Fresh Paneer 200 g", 4, "pv-paneer")]
    zepto.catalogue["test fresh paneer 200 g"] = [
        zepto_product("pv-paneer", "Test Fresh Paneer", 9000, "200 g")
    ]
    zepto.catalogue["curd"] = [zepto_product("pv-curd", "Test Curd", 4000, "400 g", 0)]
    ingredients = [
        ingredient("Paneer", 250, "g"),
        ingredient("Curd", 1, "cup"),
        ingredient("Saffron", 1, "g"),
        ingredient("Salt", None, None, staple=True),
    ]
    (dish,) = suggest(session, hid, [recipe(serves=2, ingredients=ingredients)], guests=0)

    gateways = {"swiggy": None, "zepto": gateway}
    result = await dishes.add_missing(session, gateways, hid, [dish], now=NOW, today=TODAY)
    session.commit()

    # 250 g for 2 -> 250 g for 2 people; 100 g at home: 150 g more is one 200 g pack.
    assert result["added"] == [{"for": "Paneer", "product": "Test Fresh Paneer", "packs": 1}]
    assert {n["for"] for n in result["not_added"]} == {"Curd", "Saffron"}
    # Searched with the household's past Zepto product name, as Zepto asks
    searched = [c for c in zepto.calls if c[0] == "search_multiple_products"]
    assert "Test Fresh Paneer 200 g" in searched[0][1]["queries"]
    added = session.scalars(select(Pick).where(Pick.added_at.is_not(None))).all()
    assert [(p.wanted, p.quantity) for p in added] == [("Paneer", 1)]


@pytest.mark.anyio
async def test_enough_packs_for_a_big_party(session):
    hid, gateway, zepto = await zepto_home(session)
    zepto.catalogue["paneer"] = [zepto_product("pv-paneer", "Test Paneer", 9000, "200 g")]
    (dish,) = suggest(session, hid, [recipe(ingredients=[ingredient("Paneer", 400, "g")])], 8)
    gateways = {"swiggy": None, "zepto": gateway}
    result = await dishes.add_missing(session, gateways, hid, [dish], now=NOW, today=TODAY)
    # 2 at home + 8 guests: 400 g for 4 -> 1 kg; not tracked, so all of it: 5 packs of 200 g
    assert result["added"][0]["packs"] == 5


def test_the_bot_lists_the_ideas(session):
    hid, _, _ = home_with_pantry(session)
    assert chat.dishes_reply(session, hid, NOW) is None
    suggest(session, hid)
    message = chat.dishes_reply(session, hid, NOW)
    assert message["text"].splitlines() == [
        f"{PARTY} · for 9",
        "• Test paneer tikka · 30 min · 2 of 4 at home",
        "Recipes and photos are in the app. Say which to plan or what to add.",
    ]
