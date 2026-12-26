import base64
import hashlib
import json
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlsplit

import anyio
import httpx2
from cryptography.fernet import Fernet

from home_butler.swiggy.gateway import SwiggyGateway

# Stand-ins for Swiggy's login server and Instamart MCP server, for tests only.
# Answers follow the output schemas in Swiggy's Builders docs. Every id, name, price and token
# below is a test input, not real Swiggy data.

MCP_URL = "https://mcp.test/im"
ISSUER = "https://mcp.test/auth"
REDIRECT_URI = "http://localhost:8000/auth/swiggy/callback"
ADDRESS_ID = "addr-home"

# Test catalogue: spin id -> product
PRODUCTS = {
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

PAYMENT_OPTIONS = {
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


# --------------------------------------------------
# 1. FAKE LOGIN SERVER
# --------------------------------------------------


def base64_part(obj):
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


def fake_token(user_id, n):
    # A token shaped like a JWT, with Swiggy's user_id claim
    return f"{base64_part({'alg': 'none'})}.{base64_part({'user_id': user_id, 'n': n})}.sig"


class FakeLoginServer:
    # Swiggy's OAuth endpoints: discovery, registration, PKCE code exchange, refresh, logout
    def __init__(self):
        self.user_id = "user-1"
        self.registrations = 0
        self.issued = 0
        self.challenges = {}  # code -> PKCE challenge
        self.refresh_tokens = set()
        self.logouts = 0
        self.fail_refresh = False

    def authorize(self, login_url):
        # What the household's browser does: log in, get sent back with a code
        query = parse_qs(urlsplit(login_url).query)
        code = f"code-{len(self.challenges) + 1}"
        self.challenges[code] = query["code_challenge"][0]
        return code, query["state"][0]

    def new_tokens(self):
        self.issued += 1
        access = fake_token(self.user_id, self.issued)
        refresh = f"refresh-{self.issued}"
        self.refresh_tokens = {refresh}  # rotation: the old one stops working
        return {"access_token": access, "refresh_token": refresh, "expires_in": 432000}

    def handle(self, request):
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
            return self.token(json.loads(request.content))
        if path == "/auth/logout":
            self.logouts += 1
            return httpx2.Response(204)
        return httpx2.Response(404)

    def token(self, body):
        if body["grant_type"] == "authorization_code":
            challenge = self.challenges.pop(body["code"], None)
            digest = hashlib.sha256(body["code_verifier"].encode()).digest()
            expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
            if challenge != expected or body["redirect_uri"] != REDIRECT_URI:
                return httpx2.Response(400, json={"error": "invalid_grant"})
            return httpx2.Response(200, json=self.new_tokens())

        if self.fail_refresh or body["refresh_token"] not in self.refresh_tokens:
            return httpx2.Response(400, json={"error": "invalid_grant"})
        return httpx2.Response(200, json=self.new_tokens())


# --------------------------------------------------
# 2. FAKE INSTAMART TOOLS
# --------------------------------------------------


class FakeInstamart:
    # Swiggy's Instamart tools, with a cart that keeps its state between calls.
    # A handler returns the data, (data, message), or an exception to raise.
    def __init__(self):
        self.calls = []
        self.tokens = []
        self.cart = []
        self.orders = []
        self.payment_statuses = []
        self.fail_on_close = False  # closing the connection breaks, as a network drop can
        self.addresses = [
            {"id": ADDRESS_ID, "addressLine": "1 Test Street", "addressCategory": "Home"},
        ]
        self.handlers = {
            "get_addresses": self.list_addresses,
            "search_products": self.search,
            "your_go_to_items": self.search,
            "update_cart": self.update_cart,
            "get_cart": lambda _: self.cart_answer(),
            "get_payment_options": lambda _: PAYMENT_OPTIONS,
            "checkout": self.checkout,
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

    def names(self):
        return [name for name, _ in self.calls]

    def opener(self, token):
        @asynccontextmanager
        async def session():
            self.tokens.append(token)
            yield FakeToolSession(self)
            if self.fail_on_close:
                raise ConnectionError("connection dropped while closing")

        return session()

    def list_addresses(self, args):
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

    def search(self, args):
        products = []
        for spin, p in PRODUCTS.items():
            products.append(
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
            )
        return {"nextOffset": "", "products": products}

    def update_cart(self, args):
        assert args["selectedAddressId"] == ADDRESS_ID
        assert args["items"], "update_cart needs at least one item"
        self.cart = [dict(item) for item in args["items"]]
        return self.cart_answer()

    def cart_answer(self):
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

    def checkout(self, args):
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


class FakeToolSession:
    def __init__(self, fake):
        self.fake = fake

    async def call(self, name, arguments):
        await anyio.lowlevel.checkpoint()  # a real call waits on the network: others may run
        self.fake.calls.append((name, arguments))
        answer = self.fake.handlers[name](arguments)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, tuple):
            return {"data": answer[0], "message": answer[1]}
        return {"data": answer, "message": None}


# --------------------------------------------------
# 3. A CATALOGUE FOR THE BOARD OF PICKS
# --------------------------------------------------
# Search answers by query, for show_products. Names, prices and photo addresses are test
# inputs; the photo host is Swiggy's, so the resizing can be checked.

TEST_IMAGES = "https://media-assets.swiggy.com/swiggy/image/upload/test/"


def fake_product(spin, name, size, price, in_stock=True):
    return {
        "displayName": name,
        "brand": "Test Brand",
        "inStock": in_stock,
        "isAvail": True,
        "productId": f"prod-{spin}",
        "parentProductId": f"parent-{spin}",
        "variations": [
            {
                "spinId": spin,
                "skuId": f"sku-{spin}",
                "quantityDescription": size,
                "displayName": name,
                "brandName": "Test Brand",
                "price": {"mrp": price, "offerPrice": price},
                "isInStockAndAvailable": in_stock,
                "imageUrl": f"{TEST_IMAGES}{spin}.png",
            }
        ],
    }


PASTA_SEARCHES = {
    "penne pasta": [
        fake_product("spin-penne-out", "Test Penne Sold Out", "500 g", 95.0, in_stock=False),
        fake_product("spin-penne-500", "Test Penne", "500 g", 99.0),
    ],
    "butter": [fake_product("spin-butter-100", "Test Butter", "100 g", 56.0)],
    "milk": [fake_product("spin-milk-500", "Test Toned Milk", "500 ml", 30.0)],
    "cheese": [fake_product("spin-cheese-200", "Test Cheese", "200 g", 120.0, in_stock=False)],
    "saffron": [],
}

# The same products in the cart's catalogue, so they can go into a test cart
PASTA_CART = {
    "spin-penne-500": {
        "skuId": "sku-spin-penne-500",
        "itemName": "Test Penne",
        "itemVariant": "500 g",
        "mrp": 99.0,
        "price": 99.0,
    },
    "spin-butter-100": {
        "skuId": "sku-spin-butter-100",
        "itemName": "Test Butter",
        "itemVariant": "100 g",
        "mrp": 56.0,
        "price": 56.0,
    },
}


def search_by_query(searches):
    # A search_products handler answering from searches (query -> products)
    def search(args):
        return {"nextOffset": "", "products": searches.get(args["query"].lower(), [])}

    return search


def stock_pasta(im, monkeypatch):
    # The fake Instamart searches and sells the pasta products
    im.handlers["search_products"] = search_by_query(PASTA_SEARCHES)
    for spin, product in PASTA_CART.items():
        monkeypatch.setitem(PRODUCTS, spin, product)


# --------------------------------------------------
# 4. GATEWAY WITH THE FAKES
# --------------------------------------------------


def make_gateway(login, instamart):
    return SwiggyGateway(
        mcp_url=MCP_URL,
        redirect_uri=REDIRECT_URI,
        encryption_key=Fernet.generate_key().decode(),
        opener=instamart.opener,
        http_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(login.handle)),
    )


def fake_swiggy():
    # A fake login server, fake Instamart, and a gateway that uses both
    login = FakeLoginServer()
    im = FakeInstamart()
    return {"login": login, "im": im, "gateway": make_gateway(login, im)}
