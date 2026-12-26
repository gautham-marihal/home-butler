import pytest

from home_butler.core.errors import ConflictError, NotFoundError, NotReadyError
from home_butler.db.models import (
    AgentConfirmation,
    AgentConversation,
    CheckoutStatus,
    ConfirmationStatus,
    PickState,
    SwiggyCheckout,
)
from home_butler.households import service as households
from home_butler.pantry import items
from home_butler.shopping import picks
from home_butler.swiggy import accounts, catalog
from home_butler.swiggy import cart as cart_service
from home_butler.swiggy import checkout as checkout_service
from home_butler.swiggy.tools import SwiggyToolError
from tests.conftest import NOW
from tests.integration.helpers import READING, TODAY, make_household, pack_answer, stock
from tests.swiggy_fakes import (
    ADDRESS_ID,
    TEST_IMAGES,
    FakeInstamart,
    FakeLoginServer,
    make_gateway,
    stock_pasta,
)

# The board of Swiggy picks: one product per thing asked for, what the pantry has marked,
# Add / remove / close, and added picks going into the cart until their order is placed.
# Every product, price and pantry amount is a test input (tests/swiggy_fakes.py).

pytestmark = pytest.mark.anyio

PASTA = "White sauce pasta"
CASH = "cash:Cash"


# --------------------------------------------------
# 1. HELPERS
# --------------------------------------------------


async def swiggy_home(session, monkeypatch, order_every_days=7):
    # A household connected to the fake Swiggy, delivering to its one test address
    login = FakeLoginServer()
    im = FakeInstamart()
    gateway = make_gateway(login, im)
    stock_pasta(im, monkeypatch)
    hid = make_household(session, 2, order_every_days=order_every_days)
    url = await accounts.start_login(session, gateway, hid, now=NOW)
    code, state = login.authorize(url)
    await accounts.finish_login(session, gateway, state=state, code=code, now=NOW)
    accounts.set_address(session, hid, ADDRESS_ID, "Home")
    session.commit()
    return hid, gateway, im


def thing(name, query=None, packs=None):
    return {"name": name, "query": query, "packs": packs}


async def pasta_board(session, gateway, hid, wanted=None):
    if wanted is None:
        wanted = [thing("Penne", "penne pasta"), thing("Butter"), thing("Cheese")]
    gateways = {"swiggy": gateway, "zepto": None}
    found = await picks.find_picks(session, gateways, hid, PASTA, wanted, now=NOW, today=TODAY)
    session.commit()
    return found


def by_wanted(found):
    return {pick.wanted: pick for pick in found}


# --------------------------------------------------
# 2. FINDING PICKS
# --------------------------------------------------


async def test_one_product_per_thing_with_its_photo(session, monkeypatch):
    hid, gateway, im = await swiggy_home(session, monkeypatch)
    found = by_wanted(await pasta_board(session, gateway, hid))

    penne = found["Penne"]
    assert penne.spin_id == "spin-penne-500"  # the first one in stock, not the sold-out one
    assert (penne.name, penne.size, penne.price_paise) == ("Test Penne", "500 g", 9900)
    assert penne.image_url == (
        "https://media-assets.swiggy.com/swiggy/image/upload/fl_lossy,f_auto,q_auto,w_400/"
        "test/spin-penne-500.png"
    )
    assert penne.state == PickState.TO_BUY
    assert found["Cheese"].in_stock is False  # nothing in stock: the first one, marked
    queries = [args["query"] for name, args in im.calls if name == "search_products"]
    assert queries == ["penne pasta", "Butter", "Cheese"]

    board = picks.board(session, hid)
    assert board["title"] == PASTA
    assert [p["status"] for p in board["picks"]] == ["suggested"] * 3


async def test_pantry_items_are_marked_not_bought_again(session, monkeypatch):
    hid, gateway, _ = await swiggy_home(session, monkeypatch)
    milk = items.add_item(session, hid, "Milk", "ml", per_person=True)
    pack_answer(session, milk.id, 1, "l", 2)  # a starting rate and no milk: on the list
    stock(session, milk.id, READING, TODAY, 0, "ml")
    pepper = items.add_item(session, hid, "Black pepper", "g")
    stock(session, pepper.id, READING, TODAY, 100, "g")  # some at home, no rate yet
    session.commit()

    wanted = [thing("Milk"), thing("Black pepper"), thing("Saffron")]
    found = by_wanted(await pasta_board(session, gateway, hid, wanted))

    assert (found["Milk"].state, found["Milk"].note) == (PickState.ON_LIST, "On this week's list")
    assert found["Milk"].item_id == milk.id
    assert found["Milk"].pack_amount == 500  # in the item's unit, so an order restocks it
    assert (found["Black pepper"].state, found["Black pepper"].note) == (
        PickState.AT_HOME,
        "About 100 g at home",
    )
    assert found["Black pepper"].spin_id is None  # Swiggy found nothing; still at home
    assert (found["Saffron"].state, found["Saffron"].note) == (
        PickState.NOT_FOUND,
        "Not found on Swiggy",
    )


async def test_the_product_the_household_buys_comes_first(session, monkeypatch):
    hid, gateway, im = await swiggy_home(session, monkeypatch)
    butter = items.add_item(session, hid, "Butter", "g")
    catalog.link_product(
        session,
        butter.id,
        "Test Butter",
        100,
        "g",
        spin_id="spin-butter-100",
        sku_id="sku-spin-butter-100",
    )
    session.commit()
    other = {
        "spinId": "spin-other",
        "skuId": "sku-other",
        "displayName": "Other Butter",
        "quantityDescription": "500 g",
        "price": {"offerPrice": 250},
        "isInStockAndAvailable": True,
    }
    usual = {
        "spinId": "spin-butter-100",
        "skuId": "sku-spin-butter-100",
        "displayName": "Test Butter",
        "quantityDescription": "100 g",
        "price": {"offerPrice": 56},
        "isInStockAndAvailable": True,
    }
    im.handlers["search_products"] = lambda _: {
        "products": [{"variations": [other]}, {"variations": [usual]}]
    }

    (pick,) = await pasta_board(session, gateway, hid, [thing("Butter")])
    assert pick.spin_id == "spin-butter-100"
    assert pick.image_url is None  # no photo given: the app shows an icon


async def test_a_new_board_replaces_the_last_but_keeps_what_was_added(session, monkeypatch):
    hid, gateway, _ = await swiggy_home(session, monkeypatch)
    first = by_wanted(await pasta_board(session, gateway, hid))
    picks.add_pick(session, hid, first["Butter"].id, NOW)
    session.commit()

    second = await pasta_board(session, gateway, hid, [thing("Penne", "penne pasta", packs=2)])
    assert second[0].quantity == 2
    assert [p["wanted"] for p in picks.board(session, hid)["picks"]] == ["Penne"]
    assert [p.wanted for p in picks.waiting_picks(session, hid)] == ["Butter"]


async def test_a_failed_search_changes_nothing(session, monkeypatch):
    hid, gateway, im = await swiggy_home(session, monkeypatch)
    await pasta_board(session, gateway, hid)
    im.handlers["search_products"] = lambda _: SwiggyToolError("Search is down (test)")
    with pytest.raises(SwiggyToolError):
        await pasta_board(session, gateway, hid, [thing("Butter")])
    session.rollback()
    assert len(picks.board(session, hid)["picks"]) == 3


async def test_what_can_be_asked_for(session, monkeypatch):
    hid, gateway, _ = await swiggy_home(session, monkeypatch)
    too_many = [thing(f"Thing {i}") for i in range(picks.MAX_WANTED + 1)]
    for wanted, title in (([], PASTA), (too_many, PASTA), ([thing("Butter")], " ")):
        with pytest.raises(ValueError):
            await picks.find_picks(
                session, {"swiggy": gateway}, hid, title, wanted, now=NOW, today=TODAY
            )
    with pytest.raises(ValueError, match="Packs"):
        await pasta_board(session, gateway, hid, [thing("Butter", packs=0)])

    # The same thing twice is searched once
    found = await pasta_board(session, gateway, hid, [thing("Butter"), thing(" butter ")])
    assert [p.wanted for p in found] == ["Butter"]


# --------------------------------------------------
# 3. ADD, REMOVE, CLOSE
# --------------------------------------------------


async def test_add_all_adds_only_what_can_be_bought(session, monkeypatch):
    hid, gateway, _ = await swiggy_home(session, monkeypatch)
    found = by_wanted(await pasta_board(session, gateway, hid))

    added = picks.add_all(session, hid, NOW)
    assert [p.wanted for p in added] == ["Penne", "Butter"]  # the cheese is out of stock
    assert picks.add_all(session, hid, NOW) == []  # nothing left to add
    with pytest.raises(ValueError, match="out of stock"):
        picks.add_pick(session, hid, found["Cheese"].id, NOW)

    statuses = {p["wanted"]: p["status"] for p in picks.board(session, hid)["picks"]}
    assert statuses == {"Penne": "added", "Butter": "added", "Cheese": "suggested"}


async def test_at_home_can_still_be_added_but_not_found_cannot(session, monkeypatch):
    hid, gateway, _ = await swiggy_home(session, monkeypatch)
    milk = items.add_item(session, hid, "Milk", "ml")
    stock(session, milk.id, READING, TODAY, 1000, "ml")
    session.commit()
    found = by_wanted(await pasta_board(session, gateway, hid, [thing("Milk"), thing("Saffron")]))

    assert picks.add_all(session, hid, NOW) == []  # at home: not added by Add all
    picks.add_pick(session, hid, found["Milk"].id, NOW)  # "Add anyway"
    with pytest.raises(ValueError, match="no product"):
        picks.add_pick(session, hid, found["Saffron"].id, NOW)


async def test_remove_and_close(session, monkeypatch):
    hid, gateway, _ = await swiggy_home(session, monkeypatch)
    found = by_wanted(await pasta_board(session, gateway, hid))
    picks.add_all(session, hid, NOW)

    picks.remove_pick(session, hid, found["Penne"].id)  # back to suggested, still shown
    assert [p.wanted for p in picks.waiting_picks(session, hid)] == ["Butter"]
    assert len(picks.board(session, hid)["picks"]) == 3

    picks.close_board(session, hid)
    assert picks.board(session, hid) is None
    (butter,) = picks.waiting_picks(session, hid)  # added ones stay on the list
    assert picks.find_waiting(session, hid, "test butter") is butter

    picks.remove_pick(session, hid, butter.id)  # off the list and off the board: gone
    assert picks.waiting_picks(session, hid) == []
    with pytest.raises(NotFoundError):
        picks.remove_pick(session, hid, butter.id)


async def test_picks_belong_to_their_household(session, monkeypatch):
    hid, gateway, _ = await swiggy_home(session, monkeypatch)
    (pick,) = await pasta_board(session, gateway, hid, [thing("Butter")])
    other = households.create_household(session, "Other test home").id
    with pytest.raises(NotFoundError):
        picks.add_pick(session, other, pick.id, NOW)
    with pytest.raises(NotFoundError):
        picks.remove_pick(session, other, pick.id)


# --------------------------------------------------
# 4. INTO THE CART AND BOUGHT
# --------------------------------------------------


async def test_added_picks_go_into_the_cart_until_ordered(session, monkeypatch):
    hid, gateway, im = await swiggy_home(session, monkeypatch)
    milk = items.add_item(session, hid, "Milk", "ml", per_person=True)
    pack_answer(session, milk.id, 1, "l", 2)
    stock(session, milk.id, READING, TODAY, 0, "ml")
    catalog.link_product(
        session,
        milk.id,
        "Test Toned Milk",
        500,
        "ml",
        spin_id="spin-milk-500",
        sku_id="sku-milk-500",
    )
    session.commit()
    found = by_wanted(await pasta_board(session, gateway, hid, [thing("Butter"), thing("Milk")]))
    picks.add_pick(session, hid, found["Butter"].id, NOW)
    picks.add_pick(session, hid, found["Milk"].id, NOW)  # on the plan already: one pack more

    review = await cart_service.build_cart(session, gateway, hid, now=NOW, today=TODAY)
    session.commit()
    sent = {line["spinId"]: line["quantity"] for line in im.cart}
    assert sent == {"spin-milk-500": 8, "spin-butter-100": 1}  # 7 packs planned, plus 1
    groups = {line["name"]: line["group"] for line in review["lines"]}
    assert groups == {"Test Toned Milk": None, "Test Butter": f"For {PASTA}"}

    placed = await checkout_service.place_order(
        session, gateway, hid, review["checkout_id"], CASH, confirmed=True, now=NOW
    )
    session.commit()
    assert placed["checkout"].status == CheckoutStatus.PLACED
    assert picks.waiting_picks(session, hid) == []
    statuses = {p["wanted"]: p["status"] for p in picks.board(session, hid)["picks"]}
    assert statuses == {"Butter": "ordered", "Milk": "ordered"}
    with pytest.raises(ConflictError):
        picks.remove_pick(session, hid, found["Butter"].id)


async def test_a_pick_in_an_order_under_way_stays_on_the_list(session, monkeypatch):
    # Taking it off would leave it in the Swiggy cart the household is about to order
    hid, gateway, im = await swiggy_home(session, monkeypatch, order_every_days=None)
    butter = by_wanted(await pasta_board(session, gateway, hid, [thing("Butter")]))["Butter"]
    picks.add_pick(session, hid, butter.id, NOW)
    review = await cart_service.build_cart(session, gateway, hid, now=NOW, today=TODAY)
    conversation = AgentConversation(household_id=hid, provider="fake", created_at=NOW)
    session.add(conversation)
    session.flush()
    proposal = AgentConfirmation(
        household_id=hid,
        conversation_id=conversation.id,
        checkout_id=review["checkout_id"],
        payment_choice=CASH,
        summary="Test order",
        status=ConfirmationStatus.PENDING,
        created_at=NOW,
    )
    session.add(proposal)
    session.commit()

    with pytest.raises(ConflictError):
        picks.remove_pick(session, hid, butter.id)  # waiting for Confirm

    proposal.status = ConfirmationStatus.DECLINED
    checkout = session.get(SwiggyCheckout, review["checkout_id"])
    for status in picks.UNDER_WAY:
        checkout.status = status
        with pytest.raises(ConflictError):
            picks.remove_pick(session, hid, butter.id)  # being placed or paid

    checkout.status = CheckoutStatus.REVIEWED  # declined, nothing under way: it can go
    picks.remove_pick(session, hid, butter.id)
    assert picks.waiting_picks(session, hid) == []


async def test_without_a_plan_the_cart_is_what_was_added(session, monkeypatch):
    hid, gateway, im = await swiggy_home(session, monkeypatch, order_every_days=None)
    with pytest.raises(NotReadyError):
        await cart_service.build_cart(session, gateway, hid, now=NOW, today=TODAY)

    await pasta_board(session, gateway, hid, [thing("Butter")])
    picks.add_all(session, hid, NOW)
    review = await cart_service.build_cart(session, gateway, hid, now=NOW, today=TODAY)
    assert [(line["name"], line["quantity"]) for line in review["lines"]] == [("Test Butter", 1)]


def test_card_photos_are_resized_only_on_swiggy():
    assert catalog.small_image(f"{TEST_IMAGES}a.png").endswith("w_400/test/a.png")
    resized = catalog.small_image(f"{TEST_IMAGES}a.png")
    assert catalog.small_image(resized) == resized  # not resized twice
    other = "https://instamart-media-assets.swiggy.com/a.png"
    assert catalog.small_image(other) == other  # another Swiggy server: kept as it is
    for bad in (
        "https://images.test/a.png",  # not Swiggy's
        "https://swiggy.com.images.test/a.png",
        "https://images.test/?x=.swiggy.com",
        "http://media-assets.swiggy.com/a.png",
        "javascript:alert(1)",
        None,
        5,
        "https://" + "a" * 400,
    ):
        assert catalog.small_image(bad) is None
