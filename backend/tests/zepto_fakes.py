import base64
import hashlib
import json
from contextlib import asynccontextmanager
from urllib.parse import parse_qs, urlsplit

import anyio
import httpx2
from cryptography.fernet import Fernet

from home_butler.zepto.gateway import ZeptoGateway
from home_butler.zepto.tools import ZeptoToolError

# Stand-ins for Zepto's login server and MCP server, for tests only.
# Answers have the shapes of Zepto's real answers (read-only calls, 2026-12-26). Every id,
# name, address and token below is a test input, not real Zepto data.

MCP_URL = "https://mcp.test/mcp"
RESOURCE = "https://mcp.test"
AUTH = "https://auth.test"
REDIRECT_URI = "http://localhost:8000/auth/zepto/callback"
SCOPES = ["tools:read", "tools:write", "dev.ucp.shopping.cart:manage"]
HOME_ID = "00000000-0000-4000-8000-000000000001"
WORK_ID = "00000000-0000-4000-8000-000000000002"


def saved_address(address_id, label, line):
    # One saved address, as list_saved_addresses sends it
    return {
        "id": address_id,
        "label": label,
        "addressLine": line,
        "latitude": 12.0,
        "longitude": 77.0,
        "postalCode": "560000",
        "addressLocality": "Test Town",
        "addressRegion": "Test State",
    }


# --------------------------------------------------
# 1. FAKE LOGIN SERVER
# --------------------------------------------------


class FakeLoginServer:
    # Zepto's OAuth endpoints: discovery, registration, PKCE code exchange, refresh, revoke.
    # The token and revoke endpoints read form-encoded bodies, as Zepto's do.
    def __init__(self):
        self.registrations = []  # the registration bodies
        self.issued = 0
        self.challenges = {}  # code -> PKCE challenge
        self.refresh_tokens = set()
        self.token_bodies = []
        self.revoked = []
        self.fail_refresh = False

    def authorize(self, login_url):
        # What the household's browser does: log in, get sent back with a code
        query = parse_qs(urlsplit(login_url).query)
        assert query["resource"] == [RESOURCE]
        assert query["scope"] == [" ".join(SCOPES)]
        code = f"code-{len(self.challenges) + 1}"
        self.challenges[code] = query["code_challenge"][0]
        return code, query["state"][0]

    def new_tokens(self):
        self.issued += 1
        refresh = f"refresh-{self.issued}"
        self.refresh_tokens = {refresh}  # rotation: the old one stops working
        return {
            "access_token": f"access-{self.issued}",
            "refresh_token": refresh,
            "expires_in": 604800,
            "token_type": "Bearer",
            "scope": " ".join(SCOPES),
        }

    def handle(self, request):
        url = str(request.url)
        if url == f"{RESOURCE}/.well-known/oauth-protected-resource":
            return httpx2.Response(
                200,
                json={
                    "resource": RESOURCE,
                    "authorization_servers": [AUTH],
                    "scopes_supported": SCOPES,
                },
            )
        if url == f"{AUTH}/.well-known/oauth-authorization-server":
            return httpx2.Response(
                200,
                json={
                    "issuer": AUTH,
                    "authorization_endpoint": f"{AUTH}/authorize",
                    "token_endpoint": f"{AUTH}/token",
                    "registration_endpoint": f"{AUTH}/register",
                    "revocation_endpoint": f"{AUTH}/revoke",
                },
            )
        if url == f"{AUTH}/register":
            body = json.loads(request.content)
            assert body["redirect_uris"] == [REDIRECT_URI]
            self.registrations.append(body)
            return httpx2.Response(201, json={"client_id": "client-1"})
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if url == f"{AUTH}/token":
            self.token_bodies.append(form)
            return self.token(form)
        if url == f"{AUTH}/revoke":
            self.revoked.append(form)
            return httpx2.Response(200)
        return httpx2.Response(404)

    def token(self, form):
        if form.get("resource") != RESOURCE or form.get("client_id") != "client-1":
            return httpx2.Response(400, json={"error": "invalid_request"})
        if form["grant_type"] == "authorization_code":
            challenge = self.challenges.pop(form["code"], None)
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
            if challenge != expected or form["redirect_uri"] != REDIRECT_URI:
                return httpx2.Response(400, json={"error": "invalid_grant"})
            return httpx2.Response(200, json=self.new_tokens())

        if self.fail_refresh or form["refresh_token"] not in self.refresh_tokens:
            return httpx2.Response(400, json={"error": "invalid_grant"})
        return httpx2.Response(200, json=self.new_tokens())


# --------------------------------------------------
# 2. FAKE ZEPTO TOOLS
# --------------------------------------------------


def zepto_product(variant_id, name, price, pack, available=5, mrp=None, ad=False):
    # One product of a search, as search_products sends it (prices in paise)
    image = (
        "https://cdn.zeptonow.com/production/ik-seo/tr:w-470,ar-2400-2400,pr-true,f-auto,"
        f"q-100,dpr-2/cms/product_variant/{variant_id}/test.jpeg"
    )
    return {
        "id": variant_id,
        "productVariantId": variant_id,
        "variantId": variant_id,
        "storeProductId": f"store-{variant_id}",
        "cartProductId": f"cart-{variant_id}",
        "name": name,
        "price": price,
        "mrp": mrp if mrp is not None else price,
        "imageUrl": image,
        "packSize": pack,
        "availableQuantity": available,
        "isAd": ad,
    }


def past_items_text(products):
    # get_past_order_items in words: [(name, orders, variant_id)]
    lines = [f"Found {len(products)} unique products from past orders:", ""]
    for number, (name, orders, _) in enumerate(products, start=1):
        times = "order" if orders == 1 else "orders"
        lines.append(f"{number}. {name} (ordered in {orders} {times})")
    lines += ["---", "[SYSTEM NOTE: use these exact names as search queries]", ""]
    lines.append("Product Variant IDs:")
    for number, (_, _, variant_id) in enumerate(products, start=1):
        lines.append(f"[{number}] pvid: {variant_id}")
    return "\n".join(lines)


def product_details(variant_id, name, price, pack, in_stock=True, limit=10, mrp=None):
    # get_product_details for one product (prices in paise)
    return {
        "productVariantId": variant_id,
        "storeProductId": f"store-{variant_id}",
        "name": name,
        "sellingPrice": price,
        "mrp": mrp if mrp is not None else price,
        "packSize": pack,
        "isInStock": in_stock,
        "maxAllowedQuantity": limit,
    }


def payment_words(cod=True):
    # get_payment_methods answers in words only (shape seen 2026-12-26; values made up)
    cod_part = [
        "1. **Cash on Delivery** (COD)",
        "   Pay with cash when your order is delivered.",
        "   → Use tool: create_order",
    ]
    online = ["2. **Test Online**", "   → Use tool: create_online_payment_order"]
    lines = ["💳 **Available Payment Methods**", "", "Order Total: ₹100", "Items in Cart: 1", ""]
    if cod:
        lines += cod_part + [""] + online + ["", "Unavailable methods:", "- Test Wallet"]
    else:
        lines += online + ["", "Unavailable methods:"] + cod_part
    lines += ["", "Please ask the user which payment method they prefer."]
    return "\n".join(lines)


def preview_data(items, deliverable=True):
    # create_order with confirmOrder false (shape seen 2026-12-26; values made up)
    sub_total = sum(quantity * 5000 for quantity in items.values())
    return {
        "isPreview": True,
        "items": [{"productVariantId": v, "quantity": q, "price": 5000} for v, q in items.items()],
        "paymentMethod": "COD",
        "toPayAmount": sub_total + 3000 - 500,
        "totalItems": len(items),
        "deliverable": deliverable,
        "requiresConfirmation": True,
        "subTotal": sub_total,
        "deliveryFee": 2000,
        "packagingFee": 1000,
        "taxes": None,
        "discount": 500,
        "otherFees": [],
        "deliveryAddress": {"id": "addr", "label": "home", "addressLine": "1 Test Street"},
    }


HISTORY_PAGE = 8  # Zepto lists 8 orders a page, whatever limit is asked (seen 2026-12-26)


def past_order(order_id, placed, lines, status="DELIVERED", refund=0):
    # One order as list_order_history and get_order_detail give it (shapes seen 2026-12-26).
    # lines: [(name, packs delivered, price paise for those packs)]
    total = sum(price for _, _, price in lines)
    products = []
    for name, packs, price in lines:
        products.append(
            {
                "id": f"line-{order_id}-{len(products)}",  # not the product's variant id
                "productName": name,
                "packsize": "1 pc",
                "quantityOrdered": packs,
                "quantityFulfilled": packs,
                "quantityRejected": 0,
                "unitMRP": price,
                "unitSellingPrice": price,
                "totalFinalSellingPrice": price,
                "totalRefundAmount": 0,
                "status": status,
            }
        )
    summary = {
        "id": order_id,
        "code": f"CODE-{order_id}",
        "formattedStatus": status,
        "itemQuantityCount": sum(packs for _, packs, _ in lines),
        "grandTotalAmount": total,
        "totalRefundAmount": refund,
        "productsNamesAndCounts": [{"name": name, "count": packs} for name, packs, _ in lines],
    }
    detail = {
        "orderId": order_id,
        "id": order_id,
        "code": summary["code"],
        "formattedStatus": status,
        "placedTime": placed,
        "grandTotalAmount": total,
        "totalRefundAmount": refund,
        "userAddressFormatted": "1 Test Street",
        "shipments": [{"status": status, "placedTime": placed, "products": products}],
        "billSummary": {"itemTotal": total, "totalBill": total},
    }
    return summary, detail


class Words(str):
    # A tool answer in words only (get_user_details and get_past_order_items answer so)
    pass


class FakeZepto:
    # Zepto's tools. A handler returns the data, Words(...), or an exception to raise.
    def __init__(self):
        self.calls = []
        self.tokens = []
        self.store_address = None  # what select_saved_address chose in the last session
        self.addresses = [saved_address(HOME_ID, "home", "1 Test Street")]
        self.catalogue = {}  # search words (lower case) -> products
        self.past = []  # [(name, orders, variant_id)]
        # Cart and orders. Placing changes nothing real: it only adds to these lists.
        self.details = {}  # variant id -> get_product_details answer
        self.cart = {}  # variant id -> quantity
        self.cart_limit = {}  # variant id -> the most Zepto keeps in the cart
        self.payments = Words(payment_words())
        self.preview_answer = None  # None: a plain preview; else what create_order(false) sends
        self.drop_zone = None  # slots Zepto asks to choose from, until one is chosen
        self.order_answer = None  # None: placed; an exception: raised once the order is in
        self.orders = []  # order history, newest first
        self.order_details = {}  # order id -> get_order_detail answer
        self.placed = 0
        self.handlers = {
            "list_saved_addresses": self.list_addresses,
            "select_saved_address": self.select_address,
            "search_products": self.search,
            "search_multiple_products": self.search_many,
            "get_past_order_items": lambda _: Words(past_items_text(self.past)),
            "get_user_details": lambda _: Words(
                "User Profile\n------------\nName: Test\nRegistered: Yes"
            ),
            "get_product_details": self.product,
            "update_cart": self.update_cart,
            "view_cart": self.view_cart,
            "get_payment_methods": self.payment_methods,
            "create_order": self.create_order,
            "update_drop_zone": self.update_drop_zone,
            "list_order_history": self.history_page,
            "get_order_detail": self.order_detail,
        }

    def names(self):
        return [name for name, _ in self.calls]

    def opener(self, token):
        @asynccontextmanager
        async def session():
            self.tokens.append(token)
            self.store_address = None  # Zepto keeps the chosen store per session
            yield FakeToolSession(self)

        return session()

    def list_addresses(self, args):
        summary = f"Found {len(self.addresses)} saved addresses"
        return {"summary": summary, "addresses": self.addresses, "count": len(self.addresses)}

    def select_address(self, args):
        if args["addressId"] not in {a["id"] for a in self.addresses}:
            return ZeptoToolError("Address not found")
        self.store_address = args["addressId"]
        return {"success": True, "storeId": "store-1"}

    def found(self, query):
        if self.store_address is None:
            return ZeptoToolError("Select an address first")
        return self.catalogue.get(query.lower(), [])

    def search(self, args):
        products = self.found(args["query"])
        if isinstance(products, Exception):
            return products
        return {"products": products, "query": args["query"], "totalCount": len(products)}

    def search_many(self, args):
        # Like Zepto: at most 5 queries answered, the rest dropped without a word
        sections = []
        for query in args["queries"][:5]:
            products = self.found(query)
            if isinstance(products, Exception):
                return products
            sections.append({"query": query, "products": products, "totalCount": len(products)})
        return {"sections": sections, "totalSections": len(sections)}

    def product(self, args):
        if self.store_address is None:
            return ZeptoToolError("Select an address first")
        found = self.details.get(args["product_variant_id"])
        if found is None:
            return ZeptoToolError("Product not found")
        return found

    def add_past_order(self, order_id, placed, lines, newest=False, **kwargs):
        # Older than those already listed, unless newest (an order made since)
        summary, detail = past_order(order_id, placed, lines, **kwargs)
        self.orders.insert(0 if newest else len(self.orders), summary)
        self.order_details[order_id] = detail

    def history_page(self, args):
        page = int(args.get("pageNumber") or 1)
        shown = self.orders[(page - 1) * HISTORY_PAGE : page * HISTORY_PAGE]
        return {"orders": shown, "count": len(shown)}

    def order_detail(self, args):
        found = self.order_details.get(args["orderId"])
        if found is None:
            return ZeptoToolError("Order not found")
        return found

    def payment_methods(self, args):
        if not self.cart:  # like Zepto: only with something in the cart
            return ZeptoToolError("Your cart is empty. Please add items using update_cart first")
        return self.payments

    def update_cart(self, args):
        assert args["deviceId"], "update_cart needs a deviceId"
        assert args["cartItems"], "update_cart needs at least one item"
        if args.get("replaceCart"):
            self.cart = {}
        for line in args["cartItems"]:
            assert line["storeProductId"] == f"store-{line['productVariantId']}"
            quantity = min(line["quantity"], self.cart_limit.get(line["productVariantId"], 99))
            if quantity > 0:
                self.cart[line["productVariantId"]] = quantity
            else:
                self.cart.pop(line["productVariantId"], None)
        return {"success": True, "cartId": "cart-1"}

    def view_cart(self, args):
        items = []
        for variant_id, quantity in self.cart.items():
            items.append(
                {
                    "productVariantId": variant_id,
                    "storeProductId": f"store-{variant_id}",
                    "quantity": quantity,
                }
            )
        return {"items": items, "isEmpty": not items, "totalItems": len(items)}

    def create_order(self, args):
        assert args["userAddressId"] == self.store_address
        if not self.cart:
            return ZeptoToolError("Your cart is empty")
        if self.drop_zone:
            return {"dropZoneRequired": True, "dropZoneConfig": {"slots": self.drop_zone}}
        if not args.get("confirmOrder"):
            if self.preview_answer is not None:
                return self.preview_answer
            return preview_data(self.cart)
        # The real order: recorded in the fake history, the cart emptied
        self.placed += 1
        code = f"TEST-{self.placed}"
        order = {
            "id": f"order-{self.placed}",
            "code": code,
            "formattedStatus": "Order placed",
            "itemQuantityCount": sum(self.cart.values()),
        }
        self.orders.insert(0, order)
        self.cart = {}
        if self.order_answer is not None:
            return self.order_answer
        return {"success": True, "orderId": order["id"], "message": f"Test order {code} placed"}

    def update_drop_zone(self, args):
        assert args["dropZoneSlot"] in (self.drop_zone or [])
        self.drop_zone = None
        return {"success": True}


class FakeToolSession:
    def __init__(self, fake):
        self.fake = fake

    async def call(self, name, arguments):
        await anyio.lowlevel.checkpoint()  # a real call waits on the network: others may run
        self.fake.calls.append((name, arguments))
        answer = self.fake.handlers[name](arguments)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, Words):
            return {"data": None, "message": str(answer)}
        return {"data": answer, "message": None}


# --------------------------------------------------
# 3. GATEWAY WITH THE FAKES
# --------------------------------------------------


def make_gateway(login, zepto, redirect_uri=REDIRECT_URI):
    return ZeptoGateway(
        mcp_url=MCP_URL,
        redirect_uri=redirect_uri,
        encryption_key=Fernet.generate_key().decode(),
        opener=zepto.opener,
        http_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(login.handle)),
    )


def fake_zepto():
    # A fake login server, fake Zepto, and a gateway that uses both
    login = FakeLoginServer()
    zepto = FakeZepto()
    return {"login": login, "zepto": zepto, "gateway": make_gateway(login, zepto)}
