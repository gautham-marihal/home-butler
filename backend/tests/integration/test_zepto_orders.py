import pytest

from home_butler.agent import confirmations
from home_butler.core.errors import ConflictError
from home_butler.db.models import CheckoutStatus, ConfirmationStatus, PickState, ZeptoOrder
from home_butler.households import service as households
from home_butler.households.service import OtherStoreError
from home_butler.pantry import items
from home_butler.shopping import picks
from home_butler.zepto import cart, catalog, checkout
from home_butler.zepto.tools import ZeptoToolError, ZeptoUnavailableError
from tests.conftest import NOW
from tests.integration.helpers import READING, TODAY, pack_answer, stock
from tests.integration.test_zepto_picks import pasta_board, zepto_home
from tests.zepto_fakes import Words, payment_words, preview_data, product_details

# The Zepto cart and cash-on-delivery order, on the fake Zepto only: preview first, the
# household's Confirm, create_order(confirmOrder true) sent once and never retried, an
# unclear answer checked in the order history. Every product, price, slot and order code
# is a test input (tests/zepto_fakes.py).

pytestmark = pytest.mark.anyio


# --------------------------------------------------
# 1. HELPERS
# --------------------------------------------------


async def order_home(session):
    # A Zepto household with milk on the plan (linked to a Zepto product) and a fake Zepto
    # that knows the products
    hid, gateway, zepto = await zepto_home(session)
    milk = items.add_item(session, hid, "Milk", "ml", per_person=True)
    pack_answer(session, milk.id, 1, "l", 2)  # a starting rate and no milk: on the plan
    stock(session, milk.id, READING, TODAY, 0, "ml")
    catalog.link_product(session, milk.id, "Test Toned Milk", "pv-milk", 500, "ml")
    session.commit()
    zepto.details = {
        "pv-milk": product_details("pv-milk", "Test Toned Milk", 2900, "500 ml"),
        "pv-penne": product_details("pv-penne", "Test Penne", 9900, "500 g"),
        "pv-butter-500": product_details("pv-butter-500", "Test Butter", 30000, "500 g"),
        "pv-cheese": product_details("pv-cheese", "Test Cheese", 15000, "200 g", False),
    }
    return hid, gateway, zepto


async def reviewed(session, gateway, hid, lines=None):
    review = await cart.build_cart(session, gateway, hid, now=NOW, today=TODAY, lines=lines)
    session.commit()
    return review


async def proposed(session, gateway, hid, order_id):
    found = await confirmations.propose_zepto(
        session, gateway, hid, None, order_id, checkout.COD, now=NOW
    )
    session.commit()
    return found


def create_order_calls(zepto):
    return [args["confirmOrder"] for name, args in zepto.calls if name == "create_order"]


async def confirm(session, gateway, hid, proposal_id):
    gateways = {"swiggy": None, "zepto": gateway}
    return await confirmations.confirm(session, gateways, hid, proposal_id, now=NOW)


# --------------------------------------------------
# 2. CART AND REVIEW
# --------------------------------------------------


async def test_cart_from_the_plan_and_added_picks(session):
    hid, gateway, zepto = await order_home(session)
    board = await pasta_board(session, gateway, hid)
    picks.add_pick(session, hid, board["Penne"].id, now=NOW)
    session.commit()

    review = await reviewed(session, gateway, hid)
    lines = {line["variant_id"]: line for line in review["lines"]}
    assert set(lines) == {"pv-milk", "pv-penne"}
    assert lines["pv-penne"]["group"] == picks.group_name(board["Penne"])
    assert zepto.cart == {"pv-milk": lines["pv-milk"]["quantity"], "pv-penne": 1}
    expected = sum(line["price_paise"] * line["quantity"] for line in review["lines"])
    assert review["items_paise"] == expected

    # update_cart sends the whole cart, replacing what was there, with the device id
    update = next(args for name, args in zepto.calls if name == "update_cart")
    assert update["replaceCart"] is True
    assert update["deviceId"]
    # nothing was ordered or previewed while building the cart
    assert create_order_calls(zepto) == []
    assert session.get(ZeptoOrder, review["order_id"]).status == CheckoutStatus.REVIEWED


async def test_out_of_stock_and_limits_are_warned(session):
    hid, gateway, zepto = await order_home(session)
    zepto.details["pv-penne"]["maxAllowedQuantity"] = 2
    lines = [
        {"variant_id": "pv-cheese", "quantity": 1},
        {"variant_id": "pv-penne", "quantity": 5},
    ]
    review = await reviewed(session, gateway, hid, lines)
    assert zepto.cart == {"pv-penne": 2}
    assert any("Out of stock" in w and "Test Cheese" in w for w in review["warnings"])
    assert any("Test Penne: 2 instead of 5" in w for w in review["warnings"])


async def test_nothing_in_stock_makes_no_cart(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid, [{"variant_id": "pv-cheese", "quantity": 1}])
    assert review["order_id"] is None
    assert "update_cart" not in zepto.names()


async def test_a_new_review_replaces_the_old_one(session):
    hid, gateway, zepto = await order_home(session)
    first = await reviewed(session, gateway, hid)
    second = await reviewed(session, gateway, hid)
    assert session.get(ZeptoOrder, first["order_id"]).status == CheckoutStatus.SUPERSEDED
    assert session.get(ZeptoOrder, second["order_id"]).status == CheckoutStatus.REVIEWED


async def test_carts_only_for_the_chosen_store(session):
    hid, gateway, zepto = await order_home(session)
    households.set_store(session, hid, "swiggy")
    session.commit()
    with pytest.raises(OtherStoreError):
        await reviewed(session, gateway, hid)
    assert zepto.cart == {}


# --------------------------------------------------
# 3. PROPOSAL AND ORDER
# --------------------------------------------------


async def test_preview_then_confirm_places_once(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    found = await proposed(session, gateway, hid, review["order_id"])
    proposal = found["proposal"]
    assert found["drop_zone_slots"] is None
    # The summary: items, Zepto's preview as given, cash on delivery and the AI note
    assert "Test Toned Milk" in proposal.summary
    # Zepto's numbers (made up in the fake), never the address in its preview
    assert "Zepto preview: To pay Rs " in proposal.summary
    assert "delivery Rs 20.00, packaging Rs 10.00" in proposal.summary
    assert "1 Test Street" not in proposal.summary
    assert "Pay with: Cash on Delivery" in proposal.summary
    assert checkout.AI_NOTE in proposal.summary
    assert create_order_calls(zepto) == [False]  # the preview only
    assert zepto.placed == 0

    proposal, outcome = await confirm(session, gateway, hid, proposal.id)
    order = outcome["checkout"]
    assert proposal.status == ConfirmationStatus.CONFIRMED
    assert order.status == CheckoutStatus.PLACED
    assert order.order_ref == "TEST-1"
    assert order.message.startswith("Test order TEST-1 placed")
    assert order.message.endswith(checkout.TRACK)
    assert zepto.placed == 1
    # The preview again just before, then the order once
    assert create_order_calls(zepto) == [False, False, True]
    assert zepto.names().index("get_payment_methods") < zepto.names().index("create_order")


async def test_double_tap_orders_once(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    proposal = (await proposed(session, gateway, hid, review["order_id"]))["proposal"]
    await confirm(session, gateway, hid, proposal.id)
    with pytest.raises(ConflictError):
        await confirm(session, gateway, hid, proposal.id)
    assert zepto.placed == 1


async def test_placed_order_is_not_ordered_again(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    await proposed(session, gateway, hid, review["order_id"])
    order = session.get(ZeptoOrder, review["order_id"])
    order.status = CheckoutStatus.PLACED
    session.commit()
    with pytest.raises(ConflictError):
        await checkout.place_order(session, gateway, hid, order.id, confirmed=True, now=NOW)
    assert zepto.placed == 0


async def test_no_order_without_confirmation(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    with pytest.raises(ValueError):
        await checkout.place_order(
            session, gateway, hid, review["order_id"], confirmed=False, now=NOW
        )
    assert zepto.placed == 0


async def test_changed_cart_is_not_ordered(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    proposal = (await proposed(session, gateway, hid, review["order_id"]))["proposal"]
    zepto.cart["pv-penne"] = 1  # changed in the Zepto app after the review

    with pytest.raises(ConflictError):
        await confirm(session, gateway, hid, proposal.id)
    session.refresh(proposal)
    assert proposal.status == ConfirmationStatus.SUPERSEDED
    assert session.get(ZeptoOrder, review["order_id"]).status == CheckoutStatus.SUPERSEDED
    assert zepto.placed == 0


async def test_no_cash_on_delivery_no_proposal(session):
    hid, gateway, zepto = await order_home(session)
    zepto.payments = Words(payment_words(cod=False))  # listed under "Unavailable methods"
    review = await reviewed(session, gateway, hid)
    found = await checkout.payment_choices(session, gateway, hid, now=NOW)
    assert found["choices"] == []
    with pytest.raises(ConflictError):
        await proposed(session, gateway, hid, review["order_id"])
    assert "create_order" not in zepto.names()


async def test_only_cash_on_delivery(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    found = await checkout.payment_choices(session, gateway, hid, now=NOW)
    assert found["choices"] == [{"id": checkout.COD, "label": checkout.COD_LABEL}]
    with pytest.raises(ConflictError):
        await confirmations.propose_zepto(
            session, gateway, hid, None, review["order_id"], "upi", now=NOW
        )


async def test_cash_on_delivery_gone_at_confirm_orders_nothing(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    proposal = (await proposed(session, gateway, hid, review["order_id"]))["proposal"]
    zepto.payments = Words("Cash on delivery is not available for this order")

    with pytest.raises(ConflictError):
        await confirm(session, gateway, hid, proposal.id)
    assert zepto.placed == 0
    # Nothing went out: the reviewed cart can still be ordered with a new proposal
    assert session.get(ZeptoOrder, review["order_id"]).status == CheckoutStatus.REVIEWED


async def test_undeliverable_preview_makes_no_proposal(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    zepto.preview_answer = preview_data(zepto.cart, deliverable=False)
    with pytest.raises(ConflictError):
        await proposed(session, gateway, hid, review["order_id"])
    assert zepto.placed == 0


async def test_drop_zone_chosen_by_the_household(session):
    hid, gateway, zepto = await order_home(session)
    zepto.drop_zone = ["Test Gate 1", "Test Lobby"]
    review = await reviewed(session, gateway, hid)

    found = await proposed(session, gateway, hid, review["order_id"])
    assert found["proposal"] is None
    assert found["drop_zone_slots"] == ["Test Gate 1", "Test Lobby"]

    # Only a slot Zepto offered
    with pytest.raises(ValueError):
        await checkout.choose_drop_zone(
            session, gateway, hid, review["order_id"], "Made up", now=NOW
        )
    assert "update_drop_zone" not in zepto.names()

    await checkout.choose_drop_zone(session, gateway, hid, review["order_id"], "Test Lobby", NOW)
    session.commit()
    found = await proposed(session, gateway, hid, review["order_id"])
    assert found["proposal"] is not None
    _, outcome = await confirm(session, gateway, hid, found["proposal"].id)
    assert outcome["checkout"].status == CheckoutStatus.PLACED


async def test_zepto_refusal_fails_cleanly(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    proposal = (await proposed(session, gateway, hid, review["order_id"]))["proposal"]

    def refused(args):
        if not args["confirmOrder"]:
            return zepto.create_order(args)
        return ZeptoToolError("Test store closed")

    zepto.handlers["create_order"] = refused

    _, outcome = await confirm(session, gateway, hid, proposal.id)
    assert outcome["checkout"].status == CheckoutStatus.FAILED
    assert outcome["message"].endswith("Nothing was ordered.")
    assert create_order_calls(zepto).count(True) == 1


async def test_lost_answer_is_found_in_history_and_never_resent(session):
    hid, gateway, zepto = await order_home(session)
    zepto.orders = [{"id": "order-old", "code": "OLD-1"}]  # an earlier order
    review = await reviewed(session, gateway, hid)
    proposal = (await proposed(session, gateway, hid, review["order_id"]))["proposal"]
    zepto.order_answer = ZeptoUnavailableError("Test connection lost")  # after the order is in

    _, outcome = await confirm(session, gateway, hid, proposal.id)
    order = outcome["checkout"]
    assert order.status == CheckoutStatus.PLACED
    assert order.order_ref == "TEST-1"
    assert create_order_calls(zepto).count(True) == 1  # never sent twice


async def test_lost_answer_with_nothing_in_history_is_unknown(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    proposal = (await proposed(session, gateway, hid, review["order_id"]))["proposal"]

    def lost(args):
        if not args["confirmOrder"]:
            return zepto.create_order(args)
        return ZeptoUnavailableError("Test connection lost")  # nothing reached Zepto's history

    zepto.handlers["create_order"] = lost
    _, outcome = await confirm(session, gateway, hid, proposal.id)
    order = outcome["checkout"]
    assert order.status == CheckoutStatus.UNKNOWN
    assert order.message == checkout.UNCLEAR_MESSAGE
    session.refresh(proposal)
    assert proposal.status == ConfirmationStatus.CONFIRMED  # never offered again

    # No new cart while it is unclear
    with pytest.raises(ConflictError):
        await reviewed(session, gateway, hid)

    # The household looked in the Zepto app
    checkout.settle(session, hid, order.id, placed=False)
    session.commit()
    assert order.status == CheckoutStatus.FAILED
    assert create_order_calls(zepto).count(True) == 1


async def test_unknown_order_found_later(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    order = session.get(ZeptoOrder, review["order_id"])
    order.status = CheckoutStatus.UNKNOWN
    order.known_orders = []
    session.commit()
    zepto.orders = [{"id": "order-9", "code": "TEST-9"}]

    await checkout.recheck(session, gateway, hid, order.id, now=NOW)
    assert order.status == CheckoutStatus.PLACED
    assert order.order_ref == "TEST-9"


async def test_settle_only_unclear_orders(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    with pytest.raises(ConflictError):
        checkout.settle(session, hid, review["order_id"], placed=True)


async def test_placed_picks_leave_the_list(session):
    hid, gateway, zepto = await order_home(session)
    board = await pasta_board(session, gateway, hid)
    picks.add_pick(session, hid, board["Penne"].id, now=NOW)
    session.commit()
    review = await reviewed(session, gateway, hid)
    proposal = (await proposed(session, gateway, hid, review["order_id"]))["proposal"]
    assert [p.id for p in picks.waiting_picks(session, hid)] == [board["Penne"].id]

    await confirm(session, gateway, hid, proposal.id)
    assert picks.waiting_picks(session, hid) == []
    session.refresh(board["Penne"])
    assert board["Penne"].state == PickState.TO_BUY


async def test_orders_belong_to_their_household(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    other, other_gateway, _ = await zepto_home(session)
    with pytest.raises(LookupError):
        await confirmations.propose_zepto(
            session, other_gateway, other, None, review["order_id"], checkout.COD, now=NOW
        )


async def test_more_packs_of_a_pick_go_into_the_cart(session):
    hid, gateway, zepto = await order_home(session)
    board = await pasta_board(session, gateway, hid)
    penne = board["Penne"]
    picks.add_pick(session, hid, penne.id, now=NOW)
    picks.set_packs(session, hid, penne.id, 3)
    session.commit()
    for wrong in (0, picks.MAX_PACKS + 1, True):
        with pytest.raises(ValueError):
            picks.set_packs(session, hid, penne.id, wrong)

    review = await reviewed(session, gateway, hid)
    assert zepto.cart["pv-penne"] == 3

    # Locked while its order waits for the OK, and after it is placed
    proposal = (await proposed(session, gateway, hid, review["order_id"]))["proposal"]
    with pytest.raises(ConflictError):
        picks.set_packs(session, hid, penne.id, 2)
    await confirm(session, gateway, hid, proposal.id)
    with pytest.raises(ConflictError):
        picks.set_packs(session, hid, penne.id, 2)
