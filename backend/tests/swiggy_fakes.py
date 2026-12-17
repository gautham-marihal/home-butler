"""Stand-ins for Swiggy's login server and Instamart MCP server, for tests only.

Answers follow the output schemas in Swiggy's Builders docs. Every id, name, price and token
below is a test input, not real Swiggy data.
"""

import base64
import hashlib
import json
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, urlsplit

import anyio
import httpx2
from cryptography.fernet import Fernet

from home_butler.swiggy.gateway import SwiggyGateway
from home_butler.swiggy.tools import ToolResult, ToolSession

MCP_URL = "https://mcp.test/im"
ISSUER = "https://mcp.test/auth"
REDIRECT_URI = "http://localhost:8000/auth/swiggy/callback"
ADDRESS_ID = "addr-home"

# Test catalogue: spin id -> product.
PRODUCTS: dict[str, dict[str, Any]] = {
    "spin-milk-500": {
        "skuId": "sku-milk-500",
        "itemName": "Test Toned Milk",
        "itemVariant": "500 ml",
        "mrp": 32.0,
        "price": 30.0,
    },
    "spin-rice-5": {
        "skuId": "sku-rice-5",
        "itemName": "Test Basmati Rice",
        "itemVariant": "5 kg",
        "mrp": 520.0,
        "price": 480.0,
    },
}


def fake_token(user_id: str, n: int) -> str:
    """A token shaped like a JWT, with Swiggy's `user_id` claim."""

    def part(obj: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()

    return f"{part({'alg': 'none'})}.{part({'user_id': user_id, 'n': n})}.sig"


class FakeLoginServer:
    """Swiggy's OAuth endpoints: discovery, registration, PKCE code exchange, refresh, logout."""

    def __init__(self) -> None:
        self.user_id = "user-1"
        self.registrations = 0
        self.issued = 0
        self.challenges: dict[str, str] = {}  # code -> PKCE challenge
        self.refresh_tokens: set[str] = set()
        self.logouts = 0
        self.fail_refresh = False

    def authorize(self, login_url: str) -> tuple[str, str]:
        """What the household's browser does: log in, get sent back with a code."""
        query = parse_qs(urlsplit(login_url).query)
        code = f"code-{len(self.challenges) + 1}"
        self.challenges[code] = query["code_challenge"][0]
        return code, query["state"][0]

    def _tokens(self) -> dict[str, Any]:
        self.issued += 1
        access = fake_token(self.user_id, self.issued)
        refresh = f"refresh-{self.issued}"
        self.refresh_tokens = {refresh}  # rotation: the old one stops working
        return {"access_token": access, "refresh_token": refresh, "expires_in": 432000}

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path == "/.well-known/oauth-protected-resource":
            return httpx2.Response(200, json={"authorization_servers": [ISSUER]})
        if path == "/.well-known/oauth-authorization-server/auth":
            return httpx2.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": f"{ISSUER}/token",
                    "registration_endpoint": f"{ISSUER}/register",
                },
            )
        if path == "/auth/register":
            self.registrations += 1
            body = json.loads(request.content)
            assert body["redirect_uris"] == [REDIRECT_URI]
            return httpx2.Response(201, json={"client_id": "client-1"})
        if path == "/auth/token":
            return self._token(json.loads(request.content))
        if path == "/auth/logout":
            self.logouts += 1
            return httpx2.Response(204)
        return httpx2.Response(404)

    def _token(self, body: dict[str, Any]) -> httpx2.Response:
        if body["grant_type"] == "authorization_code":
            challenge = self.challenges.pop(body["code"], None)
            digest = hashlib.sha256(body["code_verifier"].encode()).digest()
            expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
            if challenge != expected or body["redirect_uri"] != REDIRECT_URI:
                return httpx2.Response(400, json={"error": "invalid_grant"})
            return httpx2.Response(200, json=self._tokens())
        if self.fail_refresh or body["refresh_token"] not in self.refresh_tokens:
            return httpx2.Response(400, json={"error": "invalid_grant"})
        return httpx2.Response(200, json=self._tokens())


Handler = Callable[[dict[str, Any]], Any]


class FakeInstamart:
    """Swiggy's Instamart tools, with a cart that keeps its state between calls."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.tokens: list[str] = []
        self.cart: list[dict[str, Any]] = []
        self.orders: list[dict[str, Any]] = []
        self.payment_statuses: list[dict[str, Any]] = []
        self.fail_on_close = False  # closing the connection breaks, as a network drop can
        self.addresses = [
            {"id": ADDRESS_ID, "addressLine": "1 Test Street", "addressCategory": "Home"},
        ]
        self.handlers: dict[str, Handler] = {
            "get_addresses": self._addresses,
            "search_products": self._search,
            "your_go_to_items": self._search,
            "update_cart": self._update_cart,
            "get_cart": lambda _: self._cart(),
            "get_payment_options": lambda _: PAYMENT_OPTIONS,
            "checkout": self._checkout,
            "check_payment_status": lambda _: self.payment_statuses.pop(0),
            "confirm_order": lambda a: {"orderId": a["orderId"], "result": "success"},
            "get_orders": lambda _: {"orders": self.orders, "hasMore": False},
            "get_delivery_status": lambda a: {
                "orderId": a["orderId"],
                "deliveryBy": 1765790400000,
                "serverNow": 1765789800000,
                "etaText": "10 mins",
                "delivered": False,
                "pollIntervalSec": 10,
            },
        }

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def opener(self, token: str) -> AbstractAsyncContextManager[ToolSession]:
        @asynccontextmanager
        async def session() -> AsyncIterator[ToolSession]:
            self.tokens.append(token)
            yield _Session(self)
            if self.fail_on_close:
                raise ConnectionError("connection dropped while closing")

        return session()

    def _addresses(self, _: dict[str, Any]) -> dict[str, Any]:
        return {
            "addresses": self.addresses,
            "pagination": {
                "page": 1,
                "pageSize": 10,
                "total": len(self.addresses),
                "totalPages": 1,
                "hasMore": False,
            },
            "resolution": {
                "defaultAddressId": self.addresses[0]["id"] if self.addresses else None,
                "resolutionSource": "ranked_saved_address",
                "needsUserClarification": len(self.addresses) > 1,
                "candidateAddressIds": [a["id"] for a in self.addresses],
            },
        }

    def _search(self, _: dict[str, Any]) -> dict[str, Any]:
        return {
            "nextOffset": "",
            "products": [
                {
                    "displayName": p["itemName"],
                    "brand": "Test Brand",
                    "inStock": True,
                    "isAvail": True,
                    "productId": f"prod-{spin}",
                    "parentProductId": f"parent-{spin}",
                    "variations": [
                        {
                            "spinId": spin,
                            "skuId": p["skuId"],
                            "quantityDescription": p["itemVariant"],
                            "displayName": p["itemName"],
                            "brandName": "Test Brand",
                            "price": {"mrp": p["mrp"], "offerPrice": p["price"]},
                            "isInStockAndAvailable": True,
                        }
                    ],
                }
                for spin, p in PRODUCTS.items()
            ],
        }

    def _update_cart(self, args: dict[str, Any]) -> dict[str, Any]:
        assert args["selectedAddressId"] == ADDRESS_ID
        assert args["items"], "update_cart needs at least one item"
        self.cart = [dict(item) for item in args["items"]]
        return self._cart()

    def _cart(self) -> dict[str, Any]:
        items = []
        total = 0.0
        for line in self.cart:
            product = PRODUCTS[line["spinId"]]
            total += product["price"] * line["quantity"]
            items.append(
                {
                    "spinId": line["spinId"],
                    "skuId": product["skuId"],
                    "productId": f"prod-{line['spinId']}",
                    "itemName": product["itemName"],
                    "itemVariant": product["itemVariant"],
                    "quantity": line["quantity"],
                    "isInStockAndAvailable": True,
                    "mrp": product["mrp"],
                    "discountedFinalPrice": product["price"],
                }
            )
        return {
            "selectedAddress": ADDRESS_ID,
            "cartTotalAmount": f"{total:.2f}",
            "items": items,
            "billBreakdown": {
                "lineItems": [{"label": "Item total", "value": f"₹{total:.2f}"}],
                "toPay": {"label": "To pay", "value": f"₹{total:.2f}"},
            },
        }

    def _checkout(self, args: dict[str, Any]) -> Any:
        assert args["addressId"] == ADDRESS_ID
        if args.get("paymentMethod") == "UPI":
            return {
                "orderId": "ORD-UPI-1",
                "transactionId": "TXN-1",
                "paasId": "PAAS-1",
                "upiIntentUrl": "upi://pay?test",
                "bridgeUrl": "https://pay.test/bridge/1",
                "isQrFlow": bool(args.get("generateUPIQR")),
                "pollingIntervalInMs": 3000,
                "maxTimeToPollForInMs": 120000,
                "paymentMethod": "UPI",
                "status": "PENDING_PAYMENT",
            }
        return (
            {"orderId": "ORD-1", "status": "PLACED", "paymentMethod": args["paymentMethod"]},
            "Instamart order placed successfully",
        )


PAYMENT_OPTIONS: dict[str, Any] = {
    "platforms": {
        "mobile": {
            "groupName": "UPI",
            "methods": [{"id": "gpay://upi/", "displayName": "Google Pay", "kind": "intent"}],
        },
        "desktop": {
            "groupName": "UPI",
            "methods": [{"id": "PayWithQR", "displayName": "Scan QR", "kind": "qr"}],
        },
    },
    "cod": {"available": True, "id": "Cash", "displayName": "Cash on delivery"},
    "swiggyMoney": {"available": False, "id": "SwiggyPay", "displayName": "Swiggy Money"},
    "agenticPaymentEligible": True,
    "allMethods": [],
    "placeOrderToolName": "checkout",
}


class _Session:
    def __init__(self, fake: FakeInstamart) -> None:
        self._fake = fake

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        await anyio.lowlevel.checkpoint()  # a real call waits on the network: others may run
        self._fake.calls.append((name, arguments))
        answer = self._fake.handlers[name](arguments)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, tuple):
            return ToolResult(answer[0], answer[1])
        return ToolResult(answer, None)


def make_gateway(login: FakeLoginServer, instamart: FakeInstamart) -> SwiggyGateway:
    return SwiggyGateway(
        mcp_url=MCP_URL,
        redirect_uri=REDIRECT_URI,
        encryption_key=Fernet.generate_key().decode(),
        opener=instamart.opener,
        http_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(login.handle)),
    )
