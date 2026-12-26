import pytest

from home_butler.core.errors import NotReadyError
from home_butler.db.models import PickState
from home_butler.households import service as households
from home_butler.households.service import OtherStoreError
from home_butler.pantry import items
from home_butler.shopping import picks
from home_butler.zepto import accounts, catalog
from home_butler.zepto.tools import ZeptoAuthError
from tests.conftest import NOW, TEST_PHONE
from tests.integration.helpers import READING, TODAY, make_household, pack_answer, stock
from tests.zepto_fakes import (
    HOME_ID,
    FakeLoginServer,
    FakeZepto,
    make_gateway,
    zepto_product,
)

# The board of picks from Zepto: one search for every thing, the household's own product
# first, ads last, and picks kept to their store. Every product, price and pantry amount is
# a test input (tests/zepto_fakes.py).

pytestmark = pytest.mark.anyio

PASTA = "White sauce pasta"


# --------------------------------------------------
# 1. HELPERS
# --------------------------------------------------


async def zepto_home(session, zepto=None):
    # A household that orders from the fake Zepto, delivering to its one test address
    zepto = zepto or FakeZepto()
    login = FakeLoginServer()
    gateway = make_gateway(login, zepto)
    hid = make_household(session, 2)
    url = await accounts.start_login(session, gateway, hid, now=NOW)
    code, state = login.authorize(url)
    await accounts.finish_login(session, gateway, state=state, code=code, now=NOW)
    accounts.set_address(session, hid, HOME_ID, "Home")
    households.set_store(session, hid, "zepto")
    # A test phone number: Confirm needs one saved
    households.set_phone(session, hid, TEST_PHONE)
    session.commit()

    zepto.catalogue["penne pasta"] = [
        zepto_product("pv-ad", "Test Sponsored Penne", 8000, "500 g", ad=True),
        zepto_product("pv-penne", "Test Penne", 9900, "500 g", mrp=12000),
    ]
    zepto.catalogue["butter"] = [
        zepto_product("pv-butter-500", "Test Butter", 30000, "500 g"),
        zepto_product("pv-butter-100", "Test Butter", 6600, "100 g"),
    ]
    zepto.catalogue["cheese"] = [zepto_product("pv-cheese", "Test Cheese", 15000, "200 g", 0)]
    return hid, gateway, zepto


def thing(name, query=None, packs=None):
    return {"name": name, "query": query, "packs": packs}


async def pasta_board(session, gateway, hid, wanted=None):
    if wanted is None:
        wanted = [thing("Penne", "penne pasta"), thing("Butter"), thing("Cheese")]
    gateways = {"swiggy": None, "zepto": gateway}
    found = await picks.find_picks(session, gateways, hid, PASTA, wanted, now=NOW, today=TODAY)
    session.commit()
    return {pick.wanted: pick for pick in found}


# --------------------------------------------------
# 2. FINDING PICKS
# --------------------------------------------------


async def test_one_search_for_every_thing(session):
    hid, gateway, zepto = await zepto_home(session)
    found = await pasta_board(session, gateway, hid)

    searches = [args for name, args in zepto.calls if name == "search_multiple_products"]
    assert searches == [{"queries": ["penne pasta", "Butter", "Cheese"]}]
    assert "search_products" not in zepto.names()
    assert zepto.store_address == HOME_ID  # the store was chosen first

    penne = found["Penne"]
    assert penne.store == "zepto"
    assert penne.variant_id == "pv-penne"  # the ad is passed over
    assert penne.spin_id is None
    assert (penne.name, penne.size, penne.price_paise, penne.mrp_paise) == (
        "Test Penne",
        "500 g",
        9900,
        12000,
    )
    assert penne.image_url.startswith("https://cdn.zeptonow.com/production/ik-seo/tr:w-400,")
    assert found["Cheese"].in_stock is False

    board = picks.board(session, hid)
    assert (board["store"], board["store_name"], board["range"]) == ("zepto", "Zepto", False)
    assert [p["store"] for p in board["picks"]] == ["zepto"] * 3


async def test_the_linked_product_comes_first_and_missing_things_are_marked(session):
    hid, gateway, _ = await zepto_home(session)
    butter = items.add_item(session, hid, "Butter", "g")
    pack_answer(session, butter.id, 100, "g", 7)
    stock(session, butter.id, READING, TODAY, 0, "g")
    catalog.link_product(session, butter.id, "Test Butter 100 g", "pv-butter-100", 100, "g")
    session.commit()

    found = await pasta_board(session, gateway, hid, [thing("Butter"), thing("Saffron")])
    assert found["Butter"].variant_id == "pv-butter-100"  # not the first one, the linked one
    assert found["Butter"].pack_amount == 100
    assert found["Butter"].state == PickState.ON_LIST
    assert (found["Saffron"].state, found["Saffron"].note) == (
        PickState.NOT_FOUND,
        "Not found on Zepto",
    )


async def test_the_name_that_fits_the_search_words_wins(session):
    # Zepto may list another flavour first, even for an exact name; ties keep its order
    hid, gateway, zepto = await zepto_home(session)
    zepto.catalogue["test cone truffle stick"] = [
        zepto_product("pv-brownie", "Test Cone Brownie Stick", 8000, "60 g"),
        zepto_product("pv-truffle", "Test Cone Truffle Stick", 8000, "60 g"),
    ]
    zepto.catalogue["test cone"] = [
        zepto_product("pv-almond", "Test Cone Almond Stick", 8000, "60 g"),
        zepto_product("pv-truffle", "Test Cone Truffle Stick", 8000, "60 g"),
    ]
    wanted = [thing("Truffle stick", "test cone truffle stick"), thing("Cone", "test cone")]
    found = await pasta_board(session, gateway, hid, wanted)
    assert found["Truffle stick"].variant_id == "pv-truffle"
    assert found["Cone"].variant_id == "pv-almond"  # both fit: Zepto's first one


async def test_a_brand_shows_its_range(session):
    # Every product with the brand's name, in stock first; ads and other brands left out
    hid, gateway, zepto = await zepto_home(session)
    zepto.catalogue["testcone"] = [
        zepto_product("pv-ad", "TestCone Sponsored Stick", 5000, "60 g", ad=True),
        zepto_product("pv-gone", "TestCone Almond Stick", 8000, "60 g", available=0),
        zepto_product("pv-other", "Other Brand Bar", 4000, "50 g"),
        zepto_product("pv-truffle", "TestCone Truffle Stick", 8000, "60 g"),
        zepto_product("pv-brownie", "TestCone Brownie Stick", 8500, "60 g"),
    ]
    gateways = {"swiggy": None, "zepto": gateway}
    found = await picks.find_range(
        session, gateways, hid, "TestCone ice cream", "testcone", now=NOW, today=TODAY
    )
    session.commit()
    assert [p.variant_id for p in found] == ["pv-truffle", "pv-brownie", "pv-gone"]
    assert [p.wanted for p in found] == [
        "TestCone Truffle Stick",
        "TestCone Brownie Stick",
        "TestCone Almond Stick",
    ]
    assert {p.title for p in found} == {"TestCone ice cream"}
    shown = picks.board(session, hid)
    assert [p["name"] for p in shown["picks"]] == [p.name for p in found]
    assert shown["range"] is True  # chosen card by card: no Add all

    # Nothing at the store: one card that says so
    (missing,) = await picks.find_range(
        session, gateways, hid, "Saffron", "saffron", now=NOW, today=TODAY
    )
    assert (missing.state, missing.note) == (PickState.NOT_FOUND, "Not found on Zepto")
    assert len(picks.board(session, hid)["picks"]) == 1


def test_names_match_whatever_the_apostrophes_and_case():
    exact = picks.name_match("Test Wall's Cone", "TEST WALL S CONE")
    assert exact == (True, True, 0)
    assert picks.name_match("Test Wall's Cone", "Test Wall's Cone Combo") == (False, True, -1)
    assert picks.name_match("Test Wall's Cone", "Test Cone") == (False, False, 0)
    assert picks.name_match(None, "Test Cone") == (False, False, 0)
    assert picks.name_match("milk", "Test Toned Milk") == (False, True, 0)  # one word


async def test_some_of_the_words_do_not_move_a_product_ahead(session):
    # The store's own brand first, not another brand that has more of the general words
    hid, gateway, zepto = await zepto_home(session)
    zepto.catalogue["testcone ice cream"] = [
        zepto_product("pv-brand", "Test Wall's TestCone Double Chocolate Cone", 5000, "105 ml"),
        zepto_product("pv-other", "Other Choco Ice Cream Disc Cone", 6000, "100 ml"),
    ]
    found = await pasta_board(session, gateway, hid, [thing("Cone", "testcone ice cream")])
    assert found["Cone"].variant_id == "pv-brand"


async def test_the_single_pack_wins_over_a_combo(session):
    hid, gateway, zepto = await zepto_home(session)
    zepto.catalogue["test cone truffle"] = [
        zepto_product("pv-combo", "Test Cone Truffle Stick Combo", 40000, "5 x 60 g"),
        zepto_product("pv-stick", "Test Cone Truffle Stick", 8000, "60 g"),
    ]
    zepto.catalogue["test"] = [
        zepto_product("pv-long", "Test Toned Fresh Milk", 3000, "500 ml"),
        zepto_product("pv-short", "Test Bar", 1000, "50 g"),
    ]
    wanted = [thing("Truffle", "test cone truffle"), thing("Test", "test")]
    found = await pasta_board(session, gateway, hid, wanted)
    assert found["Truffle"].variant_id == "pv-stick"
    assert found["Test"].variant_id == "pv-long"  # one word: Zepto's first one


async def test_more_than_five_things_are_searched_five_at_a_time(session):
    hid, gateway, zepto = await zepto_home(session)
    names = [f"Test thing {i}" for i in range(1, 8)]
    for name in names:
        zepto.catalogue[name.lower()] = [zepto_product(f"pv-{name[-1]}", name, 1000, "1 kg")]
    found = await pasta_board(session, gateway, hid, [thing(n) for n in names])

    assert [found[n].variant_id for n in names] == [f"pv-{i}" for i in range(1, 8)]
    searches = [args["queries"] for name, args in zepto.calls if name == "search_multiple_products"]
    assert searches == [names[:5], names[5:]]
    assert all(p.state == PickState.TO_BUY for p in found.values())  # none "not found"


async def test_a_thing_left_out_of_the_answer_is_searched_alone(session):
    hid, gateway, zepto = await zepto_home(session)
    answer = zepto.handlers["search_multiple_products"]

    def drops_the_last(args):
        data = answer(args)
        data["sections"] = data["sections"][:-1]
        return data

    zepto.handlers["search_multiple_products"] = drops_the_last
    found = await pasta_board(session, gateway, hid, [thing("Butter"), thing("Cheese")])
    assert found["Cheese"].variant_id == "pv-cheese"
    assert zepto.calls[-1] == ("search_products", {"query": "Cheese"})


async def test_a_renewed_login_chooses_the_store_again(session):
    zepto = FakeZepto()
    hid, gateway, _ = await zepto_home(session, zepto)
    first = zepto.handlers["search_multiple_products"]
    answers = [ZeptoAuthError("401")]

    def expired_once(args):
        return answers.pop() if answers else first(args)

    zepto.handlers["search_multiple_products"] = expired_once
    found = await pasta_board(session, gateway, hid, [thing("Butter")])
    assert found["Butter"].variant_id == "pv-butter-500"
    assert zepto.names().count("select_saved_address") == 2  # once per session


async def test_no_address_no_search(session):
    hid, gateway, zepto = await zepto_home(session)
    accounts.set_address(session, hid, None, None)
    session.commit()
    with pytest.raises(NotReadyError):
        await pasta_board(session, gateway, hid)
    assert picks.board(session, hid) is None
    assert "search_multiple_products" not in zepto.names()


# --------------------------------------------------
# 3. PICKS STAY WITH THEIR STORE
# --------------------------------------------------


async def test_picks_wait_for_their_own_store(session):
    hid, gateway, _ = await zepto_home(session)
    found = await pasta_board(session, gateway, hid)
    added = picks.add_all(session, hid, NOW)
    assert [p.wanted for p in added] == ["Penne", "Butter"]  # cheese is out of stock
    assert [p.wanted for p in picks.waiting_picks(session, hid)] == ["Penne", "Butter"]

    # Ordering from Swiggy now: Zepto's picks wait, and the Zepto board adds nothing
    households.set_store(session, hid, "swiggy")
    assert picks.waiting_picks(session, hid) == []
    assert [p.wanted for p in picks.waiting_picks(session, hid, "zepto")] == ["Penne", "Butter"]
    with pytest.raises(OtherStoreError):
        picks.add_pick(session, hid, found["Cheese"].id, NOW)
    with pytest.raises(OtherStoreError):
        picks.add_all(session, hid, NOW)

    # Taking one off the list works from either store
    picks.remove_pick(session, hid, found["Penne"].id)
    assert [p.wanted for p in picks.waiting_picks(session, hid, "zepto")] == ["Butter"]


async def test_usual_products_from_past_orders(session):
    hid, gateway, zepto = await zepto_home(session)
    zepto.past = [("Test Toned Milk 500 ml", 8, "pv-milk"), ("Test Bread", 1, "pv-bread")]
    found = await catalog.usual_products(session, gateway, hid, NOW)
    assert found == [
        {"name": "Test Toned Milk 500 ml", "orders": 8, "variant_id": "pv-milk"},
        {"name": "Test Bread", "orders": 1, "variant_id": "pv-bread"},
    ]
    assert zepto.names()[-1] == "get_past_order_items"


async def test_search_and_link(session):
    hid, gateway, zepto = await zepto_home(session)
    found = await catalog.search(session, gateway, hid, "  butter ", NOW)
    assert [c["variant_id"] for c in found] == ["pv-butter-500", "pv-butter-100"]
    assert zepto.calls[-1] == ("search_products", {"query": "butter"})
    with pytest.raises(ValueError):
        await catalog.search(session, gateway, hid, " ", NOW)

    butter = items.add_item(session, hid, "Butter", "kg")
    product, _ = catalog.link_product(session, butter.id, "Test Butter", "pv-butter-500", 500, "g")
    assert (product.variant_id, product.pack_amount, product.preferred) == (
        "pv-butter-500",
        500,  # base units (g)
        True,
    )
    other, _ = catalog.link_product(
        session, butter.id, "Test Butter Small", "pv-butter-100", 100, "g"
    )
    assert [p.preferred for p in catalog.list_products(session, butter.id)] == [True, False]
    assert catalog.preferred_ids(session, hid) == {butter.id: other.variant_id}
    with pytest.raises(ValueError):
        catalog.link_product(session, butter.id, "Test", " ", 1, "g")
