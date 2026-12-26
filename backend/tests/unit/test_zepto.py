from contextlib import asynccontextmanager
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from mcp import MCPError
from mcp_types import CallToolResult, TextContent

from home_butler.pantry.units import BaseUnit
from home_butler.zepto import oauth
from home_butler.zepto.addresses import address_from, addresses_in
from home_butler.zepto.cart import cart_items, fingerprint, product_facts
from home_butler.zepto.catalog import (
    card_image,
    past_products,
    product_choices,
    section_choices,
)
from home_butler.zepto.checkout import (
    cod_offered,
    drop_zone_slots,
    history_orders,
    preview_text,
    words_of,
)
from home_butler.zepto.connect import address_key, address_text
from home_butler.zepto.tools import (
    ERROR_LENGTH,
    FORBIDDEN_MESSAGE,
    ZeptoAuthError,
    ZeptoConnection,
    ZeptoForbiddenError,
    ZeptoRateLimitError,
    ZeptoToolError,
    ZeptoUnavailableError,
    classify,
    read_tool_result,
)
from tests.zepto_fakes import (
    AUTH,
    HOME_ID,
    MCP_URL,
    REDIRECT_URI,
    RESOURCE,
    SCOPES,
    FakeLoginServer,
    past_items_text,
    payment_words,
    preview_data,
    product_details,
    saved_address,
    zepto_product,
)

# Zepto pieces that need no database: result reading, error sorting, discovery, retry
# rules and address parsing. Every Zepto value here is a test input shaped like Zepto's
# real answers.

NOW = datetime(2026, 12, 26, tzinfo=UTC)

# --------------------------------------------------
# 1. READING TOOL RESULTS
# --------------------------------------------------


def test_structured_content_is_the_data():
    result = CallToolResult(
        content=[TextContent(type="text", text="Found 1 saved address")],
        structured_content={"addresses": [{"id": "a1"}], "count": 1},
    )
    assert read_tool_result(result) == {
        "data": {"addresses": [{"id": "a1"}], "count": 1},
        "message": "Found 1 saved address",
    }


def test_json_text_is_the_data():
    result = CallToolResult(content=[TextContent(type="text", text='{"items": []}')])
    assert read_tool_result(result) == {"data": {"items": []}, "message": None}


def test_words_only_answer_keeps_the_words():
    # get_past_order_items and get_user_details answer in words only
    words = "Found 2 unique products from past orders:\n\n1. Test Milk (ordered in 1 order)"
    result = CallToolResult(content=[TextContent(type="text", text=words)])
    assert read_tool_result(result) == {"data": None, "message": words}


def test_empty_answer_is_an_outage():
    with pytest.raises(ZeptoUnavailableError, match="empty"):
        read_tool_result(CallToolResult(content=[]))


def test_errors_carry_zeptos_message():
    text = "Error: Your cart is empty. Please add items using update_cart first."
    result = CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)
    with pytest.raises(ZeptoToolError, match="Your cart is empty"):
        read_tool_result(result)


def test_long_errors_are_cut_to_one_short_line():
    # A refusal could repeat a long text (the real preview's text carries the address):
    # only a short line reaches the household and the assistant. Test words.
    text = "Error: Test refusal.\n\n" + "Test detail line. " * 40
    result = CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)
    with pytest.raises(ZeptoToolError) as caught:
        read_tool_result(result)
    message = str(caught.value)
    assert message.startswith("Error: Test refusal. Test detail line.")
    assert len(message) == ERROR_LENGTH and message.endswith("…")
    assert "\n" not in message


def test_success_false_is_a_refusal():
    result = CallToolResult(
        content=[], structured_content={"success": False, "error": {"message": "No store"}}
    )
    with pytest.raises(ZeptoToolError, match="No store"):
        read_tool_result(result)


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, ZeptoAuthError),
        (403, ZeptoForbiddenError),  # the login is fine, Zepto says no
        (429, ZeptoRateLimitError),
        (400, ZeptoToolError),
        (503, ZeptoUnavailableError),
        (None, ZeptoUnavailableError),
    ],
)
def test_classify(status, expected):
    assert isinstance(classify(MCPError(-32603, "x"), status, 7.0), expected)


def test_rate_limit_keeps_retry_after():
    assert classify(MCPError(-32603, "x"), 429, 7.0).retry_after == 7.0


# --------------------------------------------------
# 2. LOGIN SERVER
# --------------------------------------------------


def fake_http(login):
    return httpx2.AsyncClient(transport=httpx2.MockTransport(login.handle))


@pytest.mark.anyio
async def test_discovery_reads_endpoints_scopes_and_resource():
    async with fake_http(FakeLoginServer()) as http:
        server = await oauth.discover(http, MCP_URL)
    assert server["token_endpoint"] == f"{AUTH}/token"
    assert server["revocation_endpoint"] == f"{AUTH}/revoke"
    assert server["scope"] == " ".join(SCOPES)
    assert server["resource"] == RESOURCE


@pytest.mark.anyio
async def test_discovery_without_server():
    def handler(request):
        return httpx2.Response(200, json={"authorization_servers": []})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as http:
        with pytest.raises(oauth.OAuthError, match="no authorization server"):
            await oauth.discover(http, MCP_URL)


@pytest.mark.anyio
async def test_login_link_asks_for_the_scopes_and_the_resource():
    login = FakeLoginServer()
    async with fake_http(login) as http:
        server = await oauth.discover(http, MCP_URL)
        client_id = await oauth.register_client(http, server, REDIRECT_URI)
    url = oauth.authorization_url(server, client_id, REDIRECT_URI, "challenge", "state-1")
    query = parse_qs(urlsplit(url).query)
    assert query["scope"] == [" ".join(SCOPES)]
    assert query["resource"] == [RESOURCE]
    assert query["code_challenge_method"] == ["S256"]
    assert login.registrations[0]["token_endpoint_auth_method"] == "none"
    assert login.registrations[0]["scope"] == " ".join(SCOPES)


@pytest.mark.anyio
async def test_token_calls_are_form_encoded():
    login = FakeLoginServer()
    login.refresh_tokens = {"refresh-0"}
    async with fake_http(login) as http:
        server = await oauth.discover(http, MCP_URL)
        tokens = await oauth.refresh(http, server, "refresh-0", "client-1", NOW)
        with pytest.raises(oauth.OAuthError) as caught:
            await oauth.refresh(http, server, "refresh-0", "client-1", NOW)  # rotated
    assert tokens["refresh_token"] == "refresh-1"
    assert (tokens["expires_at"] - NOW).days == 7
    assert login.token_bodies[0]["resource"] == RESOURCE
    assert caught.value.error == "invalid_grant"


@pytest.mark.anyio
async def test_revoke_skips_a_server_without_it():
    async with fake_http(FakeLoginServer()) as http:
        await oauth.revoke(http, {"revocation_endpoint": None}, "token", "client-1")


# --------------------------------------------------
# 3. ADDRESSES
# --------------------------------------------------


def test_address_from_zeptos_shape():
    raw = saved_address(HOME_ID, "home", "1 Test Street")
    assert address_from(raw) == {"id": HOME_ID, "label": "Home", "line": "1 Test Street"}
    assert address_from({"label": "home"}) is None  # no id: cannot be chosen


def test_addresses_in_skips_unusable_answers():
    assert addresses_in({"addresses": [saved_address(HOME_ID, "home", "x"), "bad"]})[0]["id"]
    assert addresses_in({"addresses": "not a list"}) == []
    assert addresses_in(None) == []


def test_address_keys_and_text():
    assert len(address_key(HOME_ID)) == 16
    assert address_key(HOME_ID) != address_key("other")
    assert address_text({"label": "Home", "line": "1 Test Street"}) == "Home · 1 Test Street"
    assert address_text({"label": None, "line": ""}) == "Saved address"


# --------------------------------------------------
# 4. RETRY RULES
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


def scripted_zepto(script):
    # A connection over a scripted session; returns it with the session, waits and renewals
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

    zepto = ZeptoConnection(scripted.opener, get_token, renew_token, sleep=sleep)
    return zepto, scripted, waits, renewals


@pytest.mark.anyio
async def test_outage_is_retried_with_backoff():
    zepto, scripted, waits, _ = scripted_zepto(
        [ZeptoUnavailableError("503"), ZeptoUnavailableError("503"), {"ok": 1}]
    )
    async with zepto:
        assert (await zepto.call("view_cart"))["data"] == {"ok": 1}
    assert scripted.calls == 3
    assert 0.5 <= waits[0] < waits[1] <= 1.3


@pytest.mark.anyio
async def test_gives_up_after_four_attempts():
    zepto, scripted, _, _ = scripted_zepto([ZeptoUnavailableError("503")] * 5)
    async with zepto:
        with pytest.raises(ZeptoUnavailableError):
            await zepto.call("list_order_history")
    assert scripted.calls == 4


@pytest.mark.anyio
async def test_rate_limit_waits_retry_after():
    zepto, _, waits, _ = scripted_zepto([ZeptoRateLimitError("slow", retry_after=3), {}])
    async with zepto:
        await zepto.call("search_products", {"query": "milk"})
    assert waits == [3]


@pytest.mark.anyio
async def test_login_refreshed_once_then_reconnected():
    zepto, scripted, _, renewals = scripted_zepto([ZeptoAuthError("401"), {"ok": 1}])
    async with zepto:
        assert (await zepto.call("list_saved_addresses"))["data"] == {"ok": 1}
    assert scripted.opened == ["token-0", "token-1"]
    assert len(renewals) == 1

    zepto, _, _, _ = scripted_zepto([ZeptoAuthError("401"), ZeptoAuthError("401")])
    async with zepto:
        with pytest.raises(ZeptoAuthError):
            await zepto.call("list_saved_addresses")


@pytest.mark.anyio
async def test_forbidden_is_not_a_login_problem():
    # A 403 keeps the login: no renewal, no retry, and no "log in again"
    zepto, scripted, _, renewals = scripted_zepto([ZeptoForbiddenError("403"), {"ok": 1}])
    async with zepto:
        with pytest.raises(ZeptoForbiddenError):
            await zepto.call("list_saved_addresses")
    assert renewals == []
    assert scripted.opened == ["token-0"]
    assert "logging in again will not help" in FORBIDDEN_MESSAGE


@pytest.mark.anyio
async def test_refusals_are_not_retried():
    zepto, scripted, _, _ = scripted_zepto([ZeptoToolError("Out of stock"), {}])
    async with zepto:
        with pytest.raises(ZeptoToolError):
            await zepto.call("update_cart", {"cartItems": []})
    assert scripted.calls == 1


@pytest.mark.anyio
async def test_orders_are_never_retried():
    zepto, scripted, _, _ = scripted_zepto([ZeptoUnavailableError("timeout"), {}])
    async with zepto:
        with pytest.raises(ValueError, match="not safe to retry"):
            await zepto.call("create_order", {})
        with pytest.raises(ZeptoUnavailableError):
            await zepto.call_once("create_order", {})
    assert scripted.calls == 1


@pytest.mark.anyio
async def test_must_be_opened():
    zepto, _, _, _ = scripted_zepto([])
    with pytest.raises(RuntimeError):
        await zepto.call("view_cart")


@pytest.mark.anyio
async def test_store_is_chosen_again_after_a_renewed_login():
    # Zepto keeps the store per session: a new session after a renewal chooses it again
    zepto, scripted, _, renewals = scripted_zepto(
        [{"chosen": 1}, ZeptoAuthError("401"), {"chosen": 2}, {"ok": 1}]
    )
    chosen = []

    async def choose_store(connection):
        chosen.append((await connection.invoke("select_saved_address", {}))["data"])

    zepto.on_open = choose_store
    async with zepto:
        assert (await zepto.call("search_products", {"query": "milk"}))["data"] == {"ok": 1}
    assert chosen == [{"chosen": 1}, {"chosen": 2}]
    assert scripted.opened == ["token-0", "token-1"]
    assert len(renewals) == 1


# --------------------------------------------------
# 5. PRODUCTS
# --------------------------------------------------
# Shapes as Zepto sends them (read-only calls, 2026-12-26); every value is a test input.

VARIANT = "00000000-0000-4000-8000-0000000000a1"


def test_products_in_paise_with_pack_and_stock():
    data = {
        "products": [
            zepto_product(VARIANT, "Test Toned Milk", 2900, "500 ml", mrp=3100),
            zepto_product("v2", "Test Butter Chiplets", 8500, "10 x 10 g", available=0),
            zepto_product("v3", "Test Sponsored Milk", 2500, "1 unit", ad=True),
            {"name": "No id"},
            "not a product",
        ]
    }
    milk, chiplets, sponsored = product_choices(data)
    assert milk["variant_id"] == VARIANT
    assert milk["price_paise"] == 2900  # paise already: ₹29
    assert milk["mrp_paise"] == 3100
    assert (milk["pack_amount"], milk["pack_unit"]) == (500.0, BaseUnit.MILLILITRE)
    assert milk["in_stock"] and not milk["is_ad"]
    assert (chiplets["pack_amount"], chiplets["in_stock"]) == (100.0, False)
    assert sponsored["is_ad"] and sponsored["pack_amount"] is None  # no size we know
    assert product_choices(None) == []
    assert product_choices({"products": None}) == []


def test_bad_prices_are_unknown():
    product = zepto_product("v1", "Test", -1, "1 kg")
    product["mrp"] = "₹30"
    (choice,) = product_choices({"products": [product]})
    assert choice["price_paise"] is None and choice["mrp_paise"] is None


def test_photos_only_from_zeptos_image_server_and_card_sized():
    url = zepto_product("v1", "Test", 100, "1 kg")["imageUrl"]
    small = card_image(url)
    assert small.startswith("https://cdn.zeptonow.com/production/ik-seo/tr:w-400,")
    assert small.endswith("/cms/product_variant/v1/test.jpeg")
    assert "q-100" not in small
    assert (
        card_image("https://cdn.zeptonow.com/plain.jpeg") == "https://cdn.zeptonow.com/plain.jpeg"
    )
    assert card_image("http://cdn.zeptonow.com/a.jpeg") is None
    assert card_image("https://cdn.zeptonow.com.evil.test/a.jpeg") is None
    assert card_image("https://example.test/a.jpeg") is None
    assert card_image(None) is None


def test_sections_match_their_queries():
    data = {
        "sections": [
            {"query": "Test Bread", "products": [zepto_product("b1", "Test Bread", 4000, "400 g")]},
            {"query": "test milk", "products": [zepto_product("m1", "Test Milk", 2900, "500 ml")]},
        ],
        "totalSections": 2,
    }
    milk, bread, saffron = section_choices(data, ["Test Milk", "test bread", "Test Saffron"])
    assert [c["variant_id"] for c in milk] == ["m1"]
    assert [c["variant_id"] for c in bread] == ["b1"]
    assert saffron is None  # not answered, which is not "nothing found"
    # Sections without their query are matched by position
    unnamed = {"sections": [{"products": [zepto_product("x1", "Test X", 100, "1 kg")]}]}
    assert section_choices(unnamed, ["anything"])[0][0]["variant_id"] == "x1"
    assert section_choices(None, ["milk"]) == [None]
    empty = {"sections": [{"query": "milk", "products": []}]}
    assert section_choices(empty, ["milk"]) == [[]]  # answered: nothing found


def test_past_order_products_from_words():
    text = past_items_text(
        [("Test Toned Milk 500 ml", 8, "pv-1"), ("Test Bread (Brown)", 1, "pv-2")]
    )
    assert past_products(text) == [
        {"name": "Test Toned Milk 500 ml", "orders": 8, "variant_id": "pv-1"},
        {"name": "Test Bread (Brown)", "orders": 1, "variant_id": "pv-2"},
    ]
    assert past_products("") == []
    assert past_products(None) == []
    # A product without its id line keeps its name
    assert past_products("1. Test Rice (ordered in 2 orders)") == [
        {"name": "Test Rice", "orders": 2, "variant_id": None}
    ]


# --------------------------------------------------
# CART AND ORDER ANSWERS (shapes we have not seen from the real Zepto yet: read loosely,
# refused rather than guessed)
# --------------------------------------------------


def answer(data=None, message=None):
    return {"data": data, "message": message}


@pytest.mark.parametrize(
    ("result", "offered"),
    [
        (answer({"paymentMethods": [{"type": "COD", "isAvailable": True}]}), True),
        (answer({"paymentMethods": [{"type": "COD", "isAvailable": False}]}), False),
        (answer({"methods": [{"name": "Cash on Delivery", "disabled": True}]}), False),
        (answer({"methods": [{"name": "Cash on delivery"}, {"name": "UPI"}]}), True),
        (answer({"methods": [{"name": "UPI", "isAvailable": True}]}), False),
        (answer(None, "Payment options:\n- UPI\n- Cash on delivery"), True),
        (answer(None, "Cash on delivery is not available for this order"), False),
        (answer(None, "UPI only"), False),
        (answer(None, payment_words(cod=True)), True),
        (answer(None, payment_words(cod=False)), False),  # listed under "Unavailable methods"
    ],
)
def test_cash_on_delivery_offered(result, offered):
    assert cod_offered(result) is offered


def test_drop_zone_slots():
    assert drop_zone_slots(answer({"success": True})) is None
    asked = {"dropZoneRequired": True, "dropZoneConfig": {"slots": ["Test Gate", " "]}}
    assert drop_zone_slots(answer(asked)) == ["Test Gate"]
    as_dicts = {"dropZoneRequired": True, "dropZoneConfig": {"slots": [{"value": "Test Lobby"}]}}
    assert drop_zone_slots(answer(as_dicts)) == ["Test Lobby"]
    with pytest.raises(ZeptoToolError):
        drop_zone_slots(answer({"dropZoneRequired": True, "dropZoneConfig": {}}))


def test_cart_items_refuse_what_they_cannot_read():
    data = {"items": [{"productVariantId": "pv-1", "quantity": 2}], "isEmpty": False}
    assert cart_items(data) == {"pv-1": 2}
    assert cart_items({"items": [], "isEmpty": True, "totalItems": 0}) == {}
    for bad in (
        None,
        {"items": None},
        {"items": [{"quantity": 1}]},
        {"items": [{"productVariantId": "pv-1"}]},
    ):
        with pytest.raises(ZeptoToolError):
            cart_items(bad)


def test_product_facts():
    facts = product_facts(product_details("pv-1", "Test Milk", 2900, "500 ml", limit=0))
    assert facts["price_paise"] == 2900
    assert facts["store_product_id"] == "store-pv-1"
    assert facts["limit"] is None  # not a usable limit
    assert product_facts({"name": "no store id"}) is None
    assert product_facts("words") is None


def test_order_history_and_words():
    data = {"orders": [{"id": "o-1", "code": "TEST-1"}, {"code": "no id"}, "words"], "count": 3}
    assert history_orders(data) == [{"id": "o-1", "code": "TEST-1"}]
    assert history_orders(None) == []
    assert words_of(answer({"message": " Test placed "})) == "Test placed"
    assert words_of(answer(None, "Test words")) == "Test words"
    assert words_of(answer(None, "**Order placed**\nDeliver to: 1 Test Street")) == "Order placed"
    assert words_of(answer({"orderId": "o-1"})) is None


def test_preview_from_zeptos_numbers():
    found = preview_data({"pv-1": 2})
    found["otherFees"] = [{"type": "TEST", "title": "Test Handling Fee", "amount": 1500}]
    assert preview_text(answer(found, "Preview\nAddress: 1 Test Street")) == (
        "To pay Rs 125.00: items Rs 100.00, discount -Rs 5.00, delivery Rs 20.00, "
        "packaging Rs 10.00, test handling fee Rs 15.00"
    )
    assert preview_text(answer(None, "**Preview**\nAddress: 1 Test Street")) == "Preview"


def test_fingerprint_follows_items_and_address():
    one = fingerprint({"pv-1": 1, "pv-2": 2}, "addr-1")
    assert one == fingerprint({"pv-2": 2, "pv-1": 1}, "addr-1")
    assert one != fingerprint({"pv-1": 2, "pv-2": 2}, "addr-1")
    assert one != fingerprint({"pv-1": 1, "pv-2": 2}, "addr-2")
