"""Swiggy pieces that need no database: parsing, result reading, error sorting, retry rules.

Every Swiggy value here is a test input shaped like Swiggy's published schemas.
"""

import base64
import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx2
import pytest
from mcp import MCPError
from mcp_types import CallToolResult, TextContent

from home_butler.db.models import CheckoutStatus, SwiggyCheckout
from home_butler.pantry.units import BaseUnit
from home_butler.swiggy import oauth
from home_butler.swiggy.cart import cart_warnings, fingerprint
from home_butler.swiggy.catalog import money, product_choices
from home_butler.swiggy.checkout import payment_choices
from home_butler.swiggy.history import order_day, order_moment
from home_butler.swiggy.packs import parse_pack
from home_butler.swiggy.recovery import compare
from home_butler.swiggy.tools import (
    Instamart,
    SwiggyAuthError,
    SwiggyRateLimitError,
    SwiggyToolError,
    SwiggyUnavailableError,
    ToolResult,
    ToolSession,
    classify,
    read_tool_result,
)
from tests.swiggy_fakes import PAYMENT_OPTIONS, FakeLoginServer, fake_token


class TestPacks:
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
    def test_sizes(self, text: str, amount: float, unit: BaseUnit) -> None:
        pack = parse_pack(text)
        assert pack is not None
        assert (pack.amount, pack.unit) == (pytest.approx(amount), unit)

    @pytest.mark.parametrize("text", [None, "", "1 unit", "Family pack"])
    def test_unclear_sizes_are_none(self, text: str | None) -> None:
        assert parse_pack(text) is None


def test_money() -> None:
    assert money(30) == 3000
    assert money("₹1,245.50") == 124550
    assert money(None) is None
    assert money("free") is None
    assert money(True) is None


def test_product_choices_skip_variants_without_ids() -> None:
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
    assert (choice.name, choice.pack_amount, choice.price_paise, choice.in_stock) == (
        "Test Curd",
        400,
        4500,
        False,
    )
    assert product_choices({"products": None}) == []


class TestReadToolResult:
    def test_structured_content_is_the_data(self) -> None:
        result = CallToolResult(
            content=[TextContent(type="text", text="Found 1 address")],
            structured_content={"addresses": [{"id": "a1"}]},
        )
        assert read_tool_result(result) == ToolResult(
            {"addresses": [{"id": "a1"}]}, "Found 1 address"
        )

    def test_envelope_in_structured_content(self) -> None:
        result = CallToolResult(
            content=[],
            structured_content={"success": True, "data": {"orderId": "O1"}, "message": "Placed"},
        )
        assert read_tool_result(result) == ToolResult({"orderId": "O1"}, "Placed")

    def test_envelope_in_text_keeps_siblings(self) -> None:
        text = '{"success": true, "data": {"a": 1}, "latitude": 12.9, "message": "ok"}'
        result = CallToolResult(content=[TextContent(type="text", text=text)])
        assert read_tool_result(result) == ToolResult({"latitude": 12.9, "a": 1}, "ok")

    def test_errors_carry_swiggys_message_and_report(self) -> None:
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

    def test_plain_text_error(self) -> None:
        result = CallToolResult(content=[TextContent(type="text", text="Bad")], is_error=True)
        with pytest.raises(SwiggyToolError, match="Bad"):
            read_tool_result(result)

    def test_no_data_at_all(self) -> None:
        result = CallToolResult(content=[TextContent(type="text", text="just prose")])
        with pytest.raises(SwiggyUnavailableError):
            read_tool_result(result)


@pytest.mark.parametrize(
    ("status", "code", "expected"),
    [
        (401, -32603, SwiggyAuthError),
        (None, -32001, SwiggyAuthError),
        (419, -32603, SwiggyAuthError),
        (429, -32603, SwiggyRateLimitError),
        (None, -32000, SwiggyRateLimitError),
        (400, -32603, SwiggyToolError),
        (503, -32603, SwiggyUnavailableError),
        (None, -32603, SwiggyUnavailableError),
    ],
)
def test_classify(status: int | None, code: int, expected: type[Exception]) -> None:
    assert isinstance(classify(MCPError(code, "x"), status, 7.0), expected)


def test_payment_choices_follow_swiggys_offer() -> None:
    choices = {c.id: c for c in payment_choices(PAYMENT_OPTIONS)}
    assert set(choices) == {"upi_app:gpay://upi/", "upi_qr:PayWithQR", "cash:Cash"}
    assert choices["upi_app:gpay://upi/"].checkout_args == {
        "paymentMethod": "UPI",
        "intentApp": "gpay://upi/",
    }
    assert choices["upi_qr:PayWithQR"].checkout_args == {
        "paymentMethod": "UPI",
        "generateUPIQR": True,
    }
    disabled = {"platforms": {"mobile": {"methods": [{"id": "x", "enabled": False}]}}}
    assert payment_choices(disabled) == []
    no_qr = {"platforms": {"desktop": {"methods": [{"id": "SomethingElse"}]}}}
    assert payment_choices(no_qr) == []


def test_fingerprint_follows_items_total_and_address() -> None:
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


def test_cart_warnings() -> None:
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
def test_order_day(created: object, expected: date | None) -> None:
    assert order_day(created, "Asia/Kolkata") == expected


def test_order_moment_without_zone_is_local_time() -> None:
    moment = order_moment("2026-12-15T10:00:00", "Asia/Kolkata")
    assert moment == datetime(2026, 12, 15, 4, 30, tzinfo=UTC)


class TestCompare:
    """How one of Swiggy's orders compares with an order attempt whose answer was lost."""

    SENT = datetime(2026, 12, 15, 4, 30, tzinfo=UTC)  # test input

    def attempt(self, order_ids: list[str] | None = None) -> SwiggyCheckout:
        return SwiggyCheckout(
            household_id=1,
            status=CheckoutStatus.UNKNOWN,
            address_id="addr-test",
            fingerprint="f",
            total_paise=21000,
            lines=[{"name": "Test  Toned Milk", "quantity": 7}],
            order_ids=order_ids,
        )

    def order(self, **extra: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "orderId": "T-1",
            "createdAt": int((self.SENT + timedelta(minutes=4)).timestamp() * 1000),
            "status": "DELIVERED",
            "billDetails": {"grandTotal": 210},
            "items": [{"name": "test toned milk", "quantity": 7}],
        }
        return base | extra

    def test_same_items_and_total_is_likely(self) -> None:
        match = compare(self.order(), self.attempt(), sent_at=self.SENT, timezone="Asia/Kolkata")
        assert match is not None
        assert (match.minutes_apart, match.same_items, match.same_total) == (4, True, True)
        assert match.likely

    def test_differences_are_shown_not_hidden(self) -> None:
        other = self.order(items=[{"name": "test toned milk", "quantity": 6}], status="CANCELLED")
        match = compare(other, self.attempt(), sent_at=self.SENT, timezone="Asia/Kolkata")
        assert match is not None
        assert (match.same_items, match.cancelled, match.likely) == (False, True, False)

    def test_known_order_id_is_likely(self) -> None:
        other = self.order(billDetails={"grandTotal": 999})
        match = compare(other, self.attempt(["T-1"]), sent_at=self.SENT, timezone="Asia/Kolkata")
        assert match is not None
        assert match.likely

    @pytest.mark.parametrize(
        "extra",
        [{"orderId": ""}, {"createdAt": "not a time"}, {"createdAt": "2026-12-15T05:00:00Z"}],
    )
    def test_unusable_or_outside_the_window(self, extra: dict[str, Any]) -> None:
        order = self.order(**extra)
        assert compare(order, self.attempt(), sent_at=self.SENT, timezone="Asia/Kolkata") is None


class TestOAuth:
    def test_pkce_challenge_is_s256_of_verifier(self) -> None:
        verifier, challenge = oauth.pkce_pair()
        digest = hashlib.sha256(verifier.encode()).digest()
        assert challenge == base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        assert 43 <= len(verifier) <= 128

    def test_token_subject(self) -> None:
        assert oauth.token_subject(fake_token("user-9", 1)) == "user-9"
        assert oauth.token_subject("not-a-jwt") is None

    @pytest.mark.anyio
    async def test_discovery_and_errors(self) -> None:
        login = FakeLoginServer()
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(login.handle)) as http:
            server = await oauth.discover(http, "https://mcp.test/im")
            assert server.token_endpoint == "https://mcp.test/auth/token"
            now = datetime(2026, 12, 15, tzinfo=UTC)
            with pytest.raises(oauth.OAuthError) as caught:
                await oauth.refresh(http, server, refresh_token="unknown", now=now)
            assert caught.value.error == "invalid_grant"

    @pytest.mark.anyio
    async def test_discovery_without_server(self) -> None:
        def handler(_: httpx2.Request) -> httpx2.Response:
            return httpx2.Response(200, json={"authorization_servers": []})

        async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as http:
            with pytest.raises(oauth.OAuthError, match="no authorization server"):
                await oauth.discover(http, "https://mcp.test/im")


class _Tokens:
    def __init__(self) -> None:
        self.renewals = 0

    async def current(self) -> str:
        return "token-0"

    async def renewed(self) -> str:
        self.renewals += 1
        return f"token-{self.renewals}"


class _Scripted:
    """A tool session that answers from a script: each entry is a result or an error."""

    def __init__(self, script: list[Any]) -> None:
        self.script = script
        self.opened: list[str] = []
        self.calls = 0

    def opener(self, token: str) -> Any:
        @asynccontextmanager
        async def session() -> AsyncIterator[ToolSession]:
            self.opened.append(token)
            yield self  # type: ignore[misc]

        return session()

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        self.calls += 1
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return ToolResult(step, None)


class TestRetryRules:
    @staticmethod
    def instamart(script: list[Any]) -> tuple[Instamart, _Scripted, list[float], _Tokens]:
        scripted, waits, tokens = _Scripted(script), [], _Tokens()

        async def sleep(seconds: float) -> None:
            waits.append(seconds)

        return Instamart(scripted.opener, tokens, sleep=sleep), scripted, waits, tokens

    @pytest.mark.anyio
    async def test_outage_is_retried_with_backoff(self) -> None:
        im, scripted, waits, _ = self.instamart(
            [SwiggyUnavailableError("503"), SwiggyUnavailableError("503"), {"ok": 1}]
        )
        async with im:
            assert (await im.call("get_cart")).data == {"ok": 1}
        assert scripted.calls == 3
        assert 0.5 <= waits[0] < waits[1] <= 1.3

    @pytest.mark.anyio
    async def test_gives_up_after_four_attempts(self) -> None:
        im, scripted, _, _ = self.instamart([SwiggyUnavailableError("503")] * 5)
        async with im:
            with pytest.raises(SwiggyUnavailableError):
                await im.call("get_orders")
        assert scripted.calls == 4

    @pytest.mark.anyio
    async def test_rate_limit_waits_retry_after(self) -> None:
        im, _, waits, _ = self.instamart([SwiggyRateLimitError("slow", retry_after=3), {}])
        async with im:
            await im.call("search_products", {"query": "milk"})
        assert waits == [3]

    @pytest.mark.anyio
    async def test_login_refreshed_once_then_reconnected(self) -> None:
        im, scripted, _, tokens = self.instamart([SwiggyAuthError("401"), {"ok": 1}])
        async with im:
            assert (await im.call("get_addresses")).data == {"ok": 1}
        assert scripted.opened == ["token-0", "token-1"]
        assert tokens.renewals == 1

        im, _, _, _ = self.instamart([SwiggyAuthError("401"), SwiggyAuthError("401")])
        async with im:
            with pytest.raises(SwiggyAuthError):
                await im.call("get_addresses")

    @pytest.mark.anyio
    async def test_refusals_are_not_retried(self) -> None:
        im, scripted, _, _ = self.instamart([SwiggyToolError("Out of stock"), {}])
        async with im:
            with pytest.raises(SwiggyToolError):
                await im.call("update_cart", {"items": []})
        assert scripted.calls == 1

    @pytest.mark.anyio
    async def test_checkout_is_never_retried(self) -> None:
        im, scripted, _, _ = self.instamart([SwiggyUnavailableError("timeout"), {}])
        async with im:
            with pytest.raises(ValueError, match="not safe to retry"):
                await im.call("checkout", {})
            with pytest.raises(SwiggyUnavailableError):
                await im.call_once("checkout", {})
        assert scripted.calls == 1

    @pytest.mark.anyio
    async def test_must_be_opened(self) -> None:
        im, _, _, _ = self.instamart([])
        with pytest.raises(RuntimeError):
            await im.call("get_cart")
