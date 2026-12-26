import pytest

from home_butler.core.errors import NotFoundError
from home_butler.db.models import ConfirmationStatus, ZeptoOrder
from home_butler.households import service as households
from home_butler.households.service import NoPhoneError, clean_phone, phone_label
from home_butler.shopping import preview
from home_butler.zepto.addresses import full_line, name_in
from home_butler.zepto.checkout import preview_bill
from home_butler.zepto.tools import ZeptoUnavailableError
from tests.conftest import NOW
from tests.integration.test_zepto_orders import confirm, order_home, proposed, reviewed
from tests.zepto_fakes import HOME_ID, Words, preview_data, saved_address

# The order preview page's data (items, prices, the store's bill, who and where) and the
# phone number Confirm needs. Every name, number, price and address is a test input
# (tests/zepto_fakes.py).

pytestmark = pytest.mark.anyio


def answer(data, message=None):
    return {"data": data, "message": message}


# --------------------------------------------------
# 1. THE PHONE NUMBER
# --------------------------------------------------


def test_phone_numbers_are_cleaned_and_shown_with_the_country_code():
    for typed in (
        "9000000001",
        "+91 90000 00001",
        "91 9000000001",
        "090000-00001",
        "(900) 0000001",
    ):
        assert clean_phone(typed) == "9000000001"
    for wrong in ("", "12345", "5000000001", "90000000011", "+1 9000000001", "phone"):
        with pytest.raises(ValueError, match="10-digit mobile number"):
            clean_phone(wrong)
    assert phone_label("9000000001") == "+91 90000 00001"
    assert phone_label(None) is None


async def test_confirm_needs_a_saved_phone_number(session):
    hid, gateway, zepto = await order_home(session)
    session.get(households.Household, hid).phone = None
    session.commit()
    review = await reviewed(session, gateway, hid)
    proposal = (await proposed(session, gateway, hid, review["order_id"]))["proposal"]

    with pytest.raises(NoPhoneError, match="Save a phone number"):
        await confirm(session, gateway, hid, proposal.id)
    session.refresh(proposal)
    assert proposal.status == ConfirmationStatus.PENDING  # still open: they can save and tap
    assert zepto.placed == 0

    households.set_phone(session, hid, "+91 90000 00001")
    session.commit()
    _, outcome = await confirm(session, gateway, hid, proposal.id)
    assert outcome["checkout"].status == "placed"
    assert zepto.placed == 1


# --------------------------------------------------
# 2. ZEPTO'S BILL
# --------------------------------------------------


def test_the_bill_comes_from_zeptos_numbers():
    found = preview_data({"pv-1": 2})  # items 10000, discount 500, delivery 2000, packing 1000
    found["otherFees"] = [
        {"title": "  Test   Handling Fee ", "amount": 1500},
        {"title": "Test Free Fee", "amount": 0},
        {"title": "Test Bad Fee", "amount": "15"},
    ]
    bill = preview_bill(answer(found))
    assert bill["to_pay_paise"] == found["toPayAmount"]
    assert [(r["label"], r["paise"], r["kind"]) for r in bill["rows"]] == [
        ("Items", 10000, "items"),
        ("Discount", 500, "discount"),
        ("Delivery fee", 2000, "fee"),
        ("Packaging fee", 1000, "fee"),
        ("Test Handling Fee", 1500, "fee"),
    ]

    found["deliveryFee"] = 0  # free delivery is still shown; other fees of 0 are not
    found["packagingFee"] = 0
    labels = [row["label"] for row in preview_bill(answer(found))["rows"]]
    assert "Delivery fee" in labels and "Packaging fee" not in labels

    assert preview_bill(answer(None, "Preview in words")) is None
    assert preview_bill(answer({"subTotal": 100})) is None  # no amount to pay


async def test_the_bill_is_kept_with_the_reviewed_order(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    await proposed(session, gateway, hid, review["order_id"])
    order = session.get(ZeptoOrder, review["order_id"])
    assert order.bill["to_pay_paise"] == preview_data(zepto.cart)["toPayAmount"]
    assert order.bill["rows"][0]["label"] == "Items"


# --------------------------------------------------
# 3. WHO AND WHERE
# --------------------------------------------------


def test_name_and_full_address_are_read_from_zeptos_answers():
    assert name_in("User Profile\n---\n**Name:** Test Person\nRegistered: Yes") == "Test Person"
    assert name_in("User Profile\nRegistered: Yes") is None
    assert name_in(None) is None
    raw = saved_address(HOME_ID, "home", "1 Test Street, Test Town")
    assert full_line(raw) == "1 Test Street, Test Town, Test State, 560000"
    assert full_line({"addressLine": "", "postalCode": "560000"}) == "560000"
    assert full_line({}) is None


async def test_zepto_preview_has_items_bill_and_contact(session):
    hid, gateway, zepto = await order_home(session)
    zepto.handlers["get_user_details"] = lambda _: Words("Name: Test Person\nActive: Yes")
    review = await reviewed(session, gateway, hid)
    proposal = (await proposed(session, gateway, hid, review["order_id"]))["proposal"]

    before = len(zepto.calls)
    shown = await preview.order_preview(session, {"zepto": gateway}, hid, proposal.id, NOW)
    # Showing the preview only reads: who the account is and its saved addresses
    assert [name for name, _ in zepto.calls[before:]] == [
        "get_user_details",
        "list_saved_addresses",
    ]
    assert (shown["store"], shown["store_name"], shown["payment"]) == (
        "zepto",
        "Zepto",
        "Cash on Delivery",
    )
    milk = next(item for item in shown["items"] if item["name"] == "Test Toned Milk")
    assert milk["size"] == "500 ml"
    assert milk["each_paise"] == 2900
    assert milk["total_paise"] == 2900 * milk["packs"]
    assert shown["packs"] == sum(zepto.cart.values())
    assert shown["total_paise"] == preview_data(zepto.cart)["toPayAmount"]
    assert [row["label"] for row in shown["bill"]][:2] == ["Items", "Discount"]
    assert shown["preview_words"] is None
    assert shown["contact"] == {
        "name": "Test Person",
        "phone": "+91 90000 00001",
        "address_label": "Home",
        "address_line": "1 Test Street, Test Town, Test State, 560000",
        "read_failed": False,
    }
    assert zepto.placed == 0


async def test_preview_still_shows_when_zepto_cannot_be_read(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    proposal = (await proposed(session, gateway, hid, review["order_id"]))["proposal"]
    zepto.handlers["get_user_details"] = lambda _: ZeptoUnavailableError("Test outage")

    shown = await preview.order_preview(session, {"zepto": gateway}, hid, proposal.id, NOW)
    contact = shown["contact"]
    assert contact["read_failed"] is True
    assert (contact["name"], contact["address_line"]) == (None, None)
    assert (contact["address_label"], contact["phone"]) == ("Home", "+91 90000 00001")
    assert shown["items"]  # the items and bill do not need Zepto


async def test_an_order_reviewed_before_bills_were_kept_shows_zeptos_words(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    proposal = (await proposed(session, gateway, hid, review["order_id"]))["proposal"]
    order = session.get(ZeptoOrder, review["order_id"])
    order.bill = None
    session.commit()

    shown = await preview.order_preview(session, {"zepto": gateway}, hid, proposal.id, NOW)
    assert shown["total_paise"] is None
    assert shown["bill"] == [
        {"label": "Items", "paise": order.items_paise, "text": None, "kind": "items"}
    ]
    assert shown["preview_words"] == order.preview


async def test_another_households_proposal_is_not_shown(session):
    hid, gateway, zepto = await order_home(session)
    review = await reviewed(session, gateway, hid)
    proposal = (await proposed(session, gateway, hid, review["order_id"]))["proposal"]
    other = households.create_household(session, "Test other home")
    session.commit()
    with pytest.raises(NotFoundError):
        await preview.order_preview(session, {"zepto": gateway}, other.id, proposal.id, NOW)
