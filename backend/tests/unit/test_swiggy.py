import base64
import hashlib
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta

import httpx2
import pytest
from mcp import MCPError
from mcp_types import CallToolResult, TextContent

from home_butler.db.models import CheckoutStatus, SwiggyCheckout
from home_butler.pantry.packs import parse_pack
from home_butler.pantry.units import BaseUnit
from home_butler.swiggy import oauth
from home_butler.swiggy.cart import cart_warnings, fingerprint
from home_butler.swiggy.catalog import money, product_choices
from home_butler.swiggy.checkout import payment_choices
from home_butler.swiggy.history import order_day, order_moment
from home_butler.swiggy.recovery import compare
from home_butler.swiggy.tools import (
    Instamart,
    SwiggyAuthError,
    SwiggyForbiddenError,
    SwiggyRateLimitError,
    SwiggyToolError,
    SwiggyUnavailableError,
    classify,
    read_tool_result,
)
from tests.swiggy_fakes import PAYMENT_OPTIONS, FakeLoginServer, fake_token

# Swiggy pieces that need no database: parsing, result reading, error sorting, retry rules.
# Every Swiggy value here is a test input shaped like Swiggy's published schemas.

# --------------------------------------------------
# 1. PACK SIZES AND MONEY
# --------------------------------------------------


@pytest.mark.parametrize(
    ("text", "amount", "unit"),
    [
        ("500 ml", 500, BaseUnit.MILLILITRE),
        ("1 L", 1000, BaseUnit.MILLILITRE),
        ("5 kg", 5000, BaseUnit.GRAM),
        ("2 x 200 g", 400, BaseUnit.GRAM),
        ("6 pieces", 6, BaseUnit.PIECE),
        ("1 dozen", 12, BaseUnit.PIECE),
        ("Pack of 1 (450 g)", 450, BaseUnit.GRAM),
    ],
)
def test_pack_sizes(text, amount, unit):
    pack = parse_pack(text)
    assert pack is not None
    assert (pack["amount"], pack["unit"]) == (pytest.approx(amount), unit)


@pytest.mark.parametrize("text", [None, "", "1 unit", "Family pack"])
def test_unclear_pack_sizes_are_none(text):
    assert parse_pack(text) is None


def test_money():
    assert money(30) == 3000
    assert money("₹1,245.50") == 124550
    assert money(None) is None
    assert money("free") is None
    assert money(True) is None


def test_product_choices_skip_variants_without_ids():
    data = {
        "products": [
            {
                "displayName": "Test Curd",
                "brand": "Test Brand",
                "variations": [
                    {
                        "spinId": "s1",
                        "skuId": "k1",
                        "quantityDescription": "400 g",
                        "price": {"mrp": 50, "offerPrice": 45},
                        "isInStockAndAvailable": False,
                    },
                    {"spinId": "s2", "quantityDescription": "1 kg"},
                ],
            }
        ]
    }
    [choice] = product_choices(data)
    assert choice["name"] == "Test Curd"
    assert choice["pack_amount"] == 400
    assert choice["price_paise"] == 4500
    assert choice["in_stock"] is False
    assert product_choices({"products": None}) == []


# --------------------------------------------------
# 2. READING TOOL RESULTS
# --------------------------------------------------


def test_structured_content_is_the_data():
    result = CallToolResult(
        content=[TextContent(type="text", text="Found 1 address")],
        structured_content={"addresses": [{"id": "a1"}]},
    )
    assert read_tool_result(result) == {
        "data": {"addresses": [{"id": "a1"}]},
        "message": "Found 1 address",
    }


def test_envelope_in_structured_content():
    result = CallToolResult(
        content=[],
        structured_content={"success": True, "data": {"orderId": "O1"}, "message": "Placed"},
    )
    assert read_tool_result(result) == {"data": {"orderId": "O1"}, "message": "Placed"}


def test_envelope_in_text_keeps_siblings():
    text = '{"success": true, "data": {"a": 1}, "latitude": 12.9, "message": "ok"}'
    result = CallToolResult(content=[TextContent(type="text", text=text)])
    assert read_tool_result(result) == {"data": {"latitude": 12.9, "a": 1}, "message": "ok"}


def test_errors_carry_swiggys_message_and_report():
    result = CallToolResult(
        content=[],
        structured_content={
            "success": False,
            "error": {"message": "Item out of stock", "reportId": "ERR-1"},
        },
        is_error=True,
    )
    with pytest.raises(SwiggyToolError, match="Item out of stock") as caught:
        read_tool_result(result)
    assert caught.value.report_id == "ERR-1"


def test_plain_text_error():
    result = CallToolResult(content=[TextContent(type="text", text="Bad")], is_error=True)
    with pytest.raises(SwiggyToolError, match="Bad"):
        read_tool_result(result)


def test_no_data_at_all():
    result = CallToolResult(content=[TextContent(type="text", text="just prose")])
    with pytest.raises(SwiggyUnavailableError):
        read_tool_result(result)


@pytest.mark.parametrize(
    ("status", "code", "expected"),
    [
        (401, -32603, SwiggyAuthError),
        (None, -32001, SwiggyAuthError),
        (419, -32603, SwiggyAuthError),
        (403, -32603, SwiggyForbiddenError),  # the login is fine, Swiggy says no
        (None, -32003, SwiggyForbiddenError),
        (429, -32603, SwiggyRateLimitError),
        (None, -32000, SwiggyRateLimitError),
        (400, -32603, SwiggyToolError),
        (503, -32603, SwiggyUnavailableError),
        (None, -32603, SwiggyUnavailableError),
    ],
)
def test_classify(status, code, expected):
    assert isinstance(classify(MCPError(code, "x"), status, 7.0), expected)


# --------------------------------------------------
# 3. PAYMENT, CART FINGERPRINT AND WARNINGS
# --------------------------------------------------


def test_payment_choices_follow_swiggys_offer():
    choices = {}
    for choice in payment_choices(PAYMENT_OPTIONS):
        choices[choice["id"]] = choice
    assert set(choices) == {"upi_app:gpay://upi/", "upi_qr:PayWithQR", "cash:Cash"}
    assert choices["upi_app:gpay://upi/"]["checkout_args"] == {
        "paymentMethod": "UPI",
        "intentApp": "gpay://upi/",
    }
    assert choices["upi_qr:PayWithQR"]["checkout_args"] == {
        "paymentMethod": "UPI",
        "generateUPIQR": True,
    }

    disabled = {"platforms": {"mobile": {"methods": [{"id": "x", "enabled": False}]}}}
    assert payment_choices(disabled) == []
    no_qr = {"platforms": {"desktop": {"methods": [{"id": "SomethingElse"}]}}}
    assert payment_choices(no_qr) == []


def test_fingerprint_follows_items_total_and_address():
    cart = {
        "items": [{"spinId": "a", "quantity": 2}, {"spinId": "b", "quantity": 1}],
        "billBreakdown": {"toPay": {"value": "₹100"}},
    }
    reordered = {**cart, "items": list(reversed(cart["items"]))}
    assert fingerprint(cart, "addr") == fingerprint(reordered, "addr")
    assert fingerprint(cart, "addr") != fingerprint(cart, "other")

    more = {**cart, "items": [{"spinId": "a", "quantity": 3}, {"spinId": "b", "quantity": 1}]}
    assert fingerprint(cart, "addr") != fingerprint(more, "addr")

    dearer = {**cart, "billBreakdown": {"toPay": {"value": "₹101"}}}
    assert fingerprint(cart, "addr") != fingerprint(dearer, "addr")


def test_cart_warnings():
    cart = {
        "addressWarning": "Far away",
        "cartWarning": {"statusCode": 1, "message": "Below minimum"},
        "unserviceableItems": [{"itemName": "Ice"}],
    }
    update = {
        "removedOutOfStockItems": [{"itemName": "Eggs"}],
        "reducedQuantityItems": [
            {"itemName": "Milk", "requestedQuantity": 9, "cappedQuantity": 6, "reason": "limit"}
        ],
    }
    assert cart_warnings(cart, update) == [
        "Far away",
        "Below minimum",
        "Not deliverable here: Ice",
        "Out of stock, removed: Eggs",
        "Milk: 6 instead of 9 (limit)",
    ]


# --------------------------------------------------
# 4. ORDER DATES
# --------------------------------------------------


@pytest.mark.parametrize(
    ("created", "expected"),
    [
        ("2026-12-14T20:00:00Z", date(2026, 12, 15)),  # 01:30 in India
        ("2026-12-14T10:00:00", date(2026, 12, 14)),
        ("1797278400000", date(2026, 12, 15)),  # 2026-12-14T20:00Z in epoch milliseconds
        (1797278400, date(2026, 12, 15)),  # the same in seconds
        ("not a date", None),
    ],
)
def test_order_day(created, expected):
    assert order_day(created, "Asia/Kolkata") == expected


def test_order_moment_without_zone_is_local_time():
    moment = order_moment("2026-12-15T10:00:00", "Asia/Kolkata")
    assert moment == datetime(2026, 12, 15, 4, 30, tzinfo=UTC)


# --------------------------------------------------
# 5. COMPARING AN ORDER WITH A LOST ATTEMPT
# --------------------------------------------------

SENT = datetime(2026, 12, 15, 4, 30, tzinfo=UTC)  # test input


def attempt(order_ids=None):
    # An order attempt whose answer was lost (test input)
    return SwiggyCheckout(
        household_id=1,
        status=CheckoutStatus.UNKNOWN,
        address_id="addr-test",
        fingerprint="f",
        total_paise=21000,
        lines=[{"name": "Test  Toned Milk", "quantity": 7}],
        order_ids=order_ids,
    )


def swiggy_order(**extra):
    # One of Swiggy's orders, 4 minutes after the attempt went out (test input)
    order = {
        "orderId": "T-1",
        "createdAt": int((SENT + timedelta(minutes=4)).timestamp() * 1000),
        "status": "DELIVERED",
        "billDetails": {"grandTotal": 210},
        "items": [{"name": "test toned milk", "quantity": 7}],
    }
    order.update(extra)
    return order


def test_same_items_and_total_is_likely():
    match = compare(swiggy_order(), attempt(), sent_at=SENT, timezone="Asia/Kolkata")
    assert match is not None
    assert (match["minutes_apart"], match["same_items"], match["same_total"]) == (4, True, True)
    assert match["likely"]


def test_differences_are_shown_not_hidden():
    other = swiggy_order(items=[{"name": "test toned milk", "quantity": 6}], status="CANCELLED")
    match = compare(other, attempt(), sent_at=SENT, timezone="Asia/Kolkata")
    assert match is not None
    assert (match["same_items"], match["cancelled"], match["likely"]) == (False, True, False)


def test_known_order_id_is_likely():
    other = swiggy_order(billDetails={"grandTotal": 999})
    match = compare(other, attempt(["T-1"]), sent_at=SENT, timezone="Asia/Kolkata")
    assert match is not None
    assert match["likely"]


@pytest.mark.parametrize(
    "extra",
    [{"orderId": ""}, {"createdAt": "not a time"}, {"createdAt": "2026-12-15T05:00:00Z"}],
)
def test_unusable_or_outside_the_window(extra):
    order = swiggy_order(**extra)
    assert compare(order, attempt(), sent_at=SENT, timezone="Asia/Kolkata") is None


# --------------------------------------------------
# 6. OAUTH
# --------------------------------------------------


def test_pkce_challenge_is_s256_of_verifier():
    verifier, challenge = oauth.pkce_pair()
    digest = hashlib.sha256(verifier.encode()).digest()
    assert challenge == base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    assert 43 <= len(verifier) <= 128


def test_token_subject():
    assert oauth.token_subject(fake_token("user-9", 1)) == "user-9"
    assert oauth.token_subject("not-a-jwt") is None


@pytest.mark.anyio
async def test_discovery_and_errors():
    login = FakeLoginServer()
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(login.handle)) as http:
        server = await oauth.discover(http, "https://mcp.test/im")
        assert server["token_endpoint"] == "https://mcp.test/auth/token"
        now = datetime(2026, 12, 15, tzinfo=UTC)
        with pytest.raises(oauth.OAuthError) as caught:
            await oauth.refresh(http, server, refresh_token="unknown", now=now)
        assert caught.value.error == "invalid_grant"


@pytest.mark.anyio
async def test_discovery_without_server():
    def handler(request):
        return httpx2.Response(200, json={"authorization_servers": []})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as http:
        with pytest.raises(oauth.OAuthError, match="no authorization server"):
            await oauth.discover(http, "https://mcp.test/im")


# --------------------------------------------------
# 7. RETRY RULES
# --------------------------------------------------


class ScriptedSession:
    # A tool session that answers from a script: each entry is a result or an error
    def __init__(self, script):
        self.script = script
        self.opened = []
        self.calls = 0

    def opener(self, token):
        @asynccontextmanager
        async def session():
            self.opened.append(token)
            yield self

        return session()

    async def call(self, name, arguments):
        self.calls += 1
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return {"data": step, "message": None}


def scripted_instamart(script):
    # Instamart over a scripted session; returns it with the session, the waits and renewals
    scripted = ScriptedSession(script)
    waits = []
    renewals = []

    async def get_token():
        return "token-0"

    async def renew_token():
        renewals.append(1)
        return f"token-{len(renewals)}"

    async def sleep(seconds):
        waits.append(seconds)

    im = Instamart(scripted.opener, get_token, renew_token, sleep=sleep)
    return im, scripted, waits, renewals


@pytest.mark.anyio
async def test_outage_is_retried_with_backoff():
    im, scripted, waits, _ = scripted_instamart(
        [SwiggyUnavailableError("503"), SwiggyUnavailableError("503"), {"ok": 1}]
    )
    async with im:
        assert (await im.call("get_cart"))["data"] == {"ok": 1}
    assert scripted.calls == 3
    assert 0.5 <= waits[0] < waits[1] <= 1.3


@pytest.mark.anyio
async def test_gives_up_after_four_attempts():
    im, scripted, _, _ = scripted_instamart([SwiggyUnavailableError("503")] * 5)
    async with im:
        with pytest.raises(SwiggyUnavailableError):
            await im.call("get_orders")
    assert scripted.calls == 4


@pytest.mark.anyio
async def test_rate_limit_waits_retry_after():
    im, _, waits, _ = scripted_instamart([SwiggyRateLimitError("slow", retry_after=3), {}])
    async with im:
        await im.call("search_products", {"query": "milk"})
    assert waits == [3]


@pytest.mark.anyio
async def test_login_refreshed_once_then_reconnected():
    im, scripted, _, renewals = scripted_instamart([SwiggyAuthError("401"), {"ok": 1}])
    async with im:
        assert (await im.call("get_addresses"))["data"] == {"ok": 1}
    assert scripted.opened == ["token-0", "token-1"]
    assert len(renewals) == 1

    im, _, _, _ = scripted_instamart([SwiggyAuthError("401"), SwiggyAuthError("401")])
    async with im:
        with pytest.raises(SwiggyAuthError):
            await im.call("get_addresses")


@pytest.mark.anyio
async def test_forbidden_is_not_a_login_problem():
    # A 403 keeps the login: no renewal, no retry, and no "log in again"
    im, scripted, _, renewals = scripted_instamart([SwiggyForbiddenError("403"), {"ok": 1}])
    async with im:
        with pytest.raises(SwiggyForbiddenError):
            await im.call("get_addresses")
    assert renewals == []
    assert scripted.opened == ["token-0"]
    assert "logging in again will not help" in classify(MCPError(-32603, "x"), 403, None).args[0]


@pytest.mark.anyio
async def test_refusals_are_not_retried():
    im, scripted, _, _ = scripted_instamart([SwiggyToolError("Out of stock"), {}])
    async with im:
        with pytest.raises(SwiggyToolError):
            await im.call("update_cart", {"items": []})
    assert scripted.calls == 1


@pytest.mark.anyio
async def test_checkout_is_never_retried():
    im, scripted, _, _ = scripted_instamart([SwiggyUnavailableError("timeout"), {}])
    async with im:
        with pytest.raises(ValueError, match="not safe to retry"):
            await im.call("checkout", {})
        with pytest.raises(SwiggyUnavailableError):
            await im.call_once("checkout", {})
    assert scripted.calls == 1


@pytest.mark.anyio
async def test_must_be_opened():
    im, _, _, _ = scripted_instamart([])
    with pytest.raises(RuntimeError):
        await im.call("get_cart")
