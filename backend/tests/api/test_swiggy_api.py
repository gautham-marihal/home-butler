"""The Swiggy flow through the API, with Swiggy replaced by the fakes in tests/swiggy_fakes.py.

All Swiggy data here (ids, products, prices, tokens) is test input.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import anyio
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from home_butler.api.deps import get_now, get_swiggy
from home_butler.core.errors import ConflictError
from home_butler.db.models import CheckoutStatus
from home_butler.swiggy import checkout as checkout_service
from home_butler.swiggy.gateway import SwiggyGateway
from home_butler.swiggy.tools import SwiggyAuthError, SwiggyToolError, SwiggyUnavailableError
from tests.conftest import NOW, TODAY
from tests.swiggy_fakes import (
    ADDRESS_ID,
    PAYMENT_OPTIONS,
    FakeInstamart,
    FakeLoginServer,
    make_gateway,
)

J = dict[str, Any]


@dataclass
class Swiggy:
    login: FakeLoginServer
    im: FakeInstamart
    gateway: SwiggyGateway


@pytest.fixture
def swiggy(client: TestClient) -> Swiggy:
    login, im = FakeLoginServer(), FakeInstamart()
    gateway = make_gateway(login, im)
    app = client.app
    assert isinstance(app, FastAPI)
    app.dependency_overrides[get_swiggy] = lambda: gateway
    return Swiggy(login, im, gateway)


def make_home(client: TestClient) -> int:
    hid: int = client.post("/api/households", json={"name": "Test home"}).json()["id"]
    client.patch(f"/api/households/{hid}", json={"order_every_days": 7})
    for name in ("A", "B"):
        client.post(f"/api/households/{hid}/members", json={"name": name})
    return hid


def connect(client: TestClient, swiggy: Swiggy, hid: int) -> None:
    url = client.post(f"/api/households/{hid}/swiggy/login").json()["login_url"]
    code, state = swiggy.login.authorize(url)
    page = client.get("/auth/swiggy/callback", params={"code": code, "state": state})
    assert page.status_code == 200, page.text
    assert "Swiggy is connected" in page.text


def milk_in_plan(client: TestClient, hid: int) -> int:
    """Milk with a starting rate and no stock: the plan orders a week of it (3.5 l)."""
    item = client.post(f"/api/households/{hid}/items", json={"name": "Milk", "unit": "ml"}).json()
    client.put(
        f"/api/items/{item['id']}/pack-lasts",
        json={"pack_amount": 1, "unit": "l", "lasts_days": 2},
    )
    client.post(
        f"/api/items/{item['id']}/stock-events",
        json={"kind": "reading", "day": TODAY.isoformat(), "amount": 0, "unit": "ml"},
    )
    item_id: int = item["id"]
    return item_id


def ready_home(client: TestClient, swiggy: Swiggy) -> tuple[int, int]:
    """Connected, address chosen, milk linked to a Swiggy product."""
    hid = make_home(client)
    connect(client, swiggy, hid)
    client.get(f"/api/households/{hid}/swiggy/addresses")  # one address: chosen for us
    milk = milk_in_plan(client, hid)
    linked = client.put(
        f"/api/items/{milk}/swiggy-products",
        json={
            "name": "Test Toned Milk",
            "pack_amount": 500,
            "pack_unit": "ml",
            "spin_id": "spin-milk-500",
            "sku_id": "sku-milk-500",
        },
    )
    assert linked.status_code == 200, linked.text
    return hid, milk


def review(client: TestClient, hid: int, **body: Any) -> J:
    response = client.post(f"/api/households/{hid}/swiggy/cart", json=body)
    assert response.status_code == 200, response.text
    result: J = response.json()
    return result


def place(client: TestClient, hid: int, checkout_id: int, choice: str, **extra: Any) -> Any:
    return client.post(
        f"/api/households/{hid}/swiggy/checkouts/{checkout_id}/place",
        json={"payment_choice": choice, "confirmed": True, **extra},
    )


class TestLogin:
    def test_connect_status_and_disconnect(self, client: TestClient, swiggy: Swiggy) -> None:
        hid = make_home(client)
        assert client.get(f"/api/households/{hid}/swiggy").json()["connected"] is False

        connect(client, swiggy, hid)
        status = client.get(f"/api/households/{hid}/swiggy").json()
        assert status["connected"] is True
        assert swiggy.login.registrations == 1

        # A second login reuses the registered client.
        connect(client, swiggy, hid)
        assert swiggy.login.registrations == 1

        assert client.delete(f"/api/households/{hid}/swiggy").status_code == 204
        assert swiggy.login.logouts == 1
        assert client.get(f"/api/households/{hid}/swiggy").json()["connected"] is False

    def test_callback_refuses_unknown_state_and_errors(
        self, client: TestClient, swiggy: Swiggy
    ) -> None:
        bad_state = client.get("/auth/swiggy/callback", params={"code": "x", "state": "nope"})
        assert bad_state.status_code == 400
        cancelled = client.get("/auth/swiggy/callback", params={"error": "access_denied"})
        assert cancelled.status_code == 400
        assert "access_denied" in cancelled.text

    def test_a_state_works_once(self, client: TestClient, swiggy: Swiggy) -> None:
        hid = make_home(client)
        url = client.post(f"/api/households/{hid}/swiggy/login").json()["login_url"]
        code, state = swiggy.login.authorize(url)
        assert client.get("/auth/swiggy/callback", params={"code": code, "state": state}).is_success
        again = client.get("/auth/swiggy/callback", params={"code": code, "state": state})
        assert again.status_code == 400

    def test_swiggy_calls_need_a_login(self, client: TestClient, swiggy: Swiggy) -> None:
        hid = make_home(client)
        response = client.get(f"/api/households/{hid}/swiggy/addresses")
        assert response.status_code == 409
        assert "Connect Swiggy" in response.json()["detail"]


class TestAddressAndProducts:
    def test_addresses_and_choice(self, client: TestClient, swiggy: Swiggy) -> None:
        hid = make_home(client)
        connect(client, swiggy, hid)
        swiggy.im.addresses.append(
            {"id": "addr-work", "addressLine": "2 Test Road", "addressCategory": "Work"}
        )
        listed = client.get(f"/api/households/{hid}/swiggy/addresses").json()
        assert [a["id"] for a in listed["addresses"]] == [ADDRESS_ID, "addr-work"]
        assert listed["chosen_id"] is None  # more than one: the household chooses

        unknown = client.put(f"/api/households/{hid}/swiggy/address", json={"address_id": "zz"})
        assert unknown.status_code == 404
        chosen = client.put(
            f"/api/households/{hid}/swiggy/address", json={"address_id": "addr-work"}
        ).json()
        assert (chosen["address_id"], chosen["address_label"]) == ("addr-work", "Work")

    def test_search_reads_pack_sizes(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, milk = ready_home(client, swiggy)
        found = client.get(f"/api/items/{milk}/swiggy/search").json()
        by_spin = {f["spin_id"]: f for f in found}
        assert by_spin["spin-milk-500"]["pack_amount"] == 500
        assert by_spin["spin-milk-500"]["pack_unit"] == "ml"
        assert by_spin["spin-milk-500"]["price"] == "30.00"
        assert by_spin["spin-rice-5"]["pack_amount"] == 5000
        assert swiggy.im.calls[-1] == (
            "search_products",
            {"query": "Milk", "addressId": ADDRESS_ID},
        )

        go_to = client.get(f"/api/households/{hid}/swiggy/go-to-items")
        assert go_to.status_code == 200

    def test_links(self, client: TestClient, swiggy: Swiggy) -> None:
        _, milk = ready_home(client, swiggy)
        products = client.get(f"/api/items/{milk}/swiggy-products").json()
        assert [(p["name"], p["preferred"], p["pack_amount"]) for p in products] == [
            ("Test Toned Milk", True, 500)
        ]
        wrong_unit = client.put(
            f"/api/items/{milk}/swiggy-products",
            json={"name": "Odd milk", "pack_amount": 1, "pack_unit": "kg"},
        )
        assert wrong_unit.status_code == 422
        half_ids = client.put(
            f"/api/items/{milk}/swiggy-products",
            json={"name": "Odd milk", "pack_amount": 1, "pack_unit": "l", "spin_id": "s"},
        )
        assert half_ids.status_code == 422
        assert client.delete(f"/api/swiggy-products/{products[0]['id']}").status_code == 204
        assert client.get(f"/api/items/{milk}/swiggy-products").json() == []


class TestOrdering:
    def test_cart_from_plan_then_cash_order(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, milk = ready_home(client, swiggy)
        cart = review(client, hid)
        assert cart["lines"][0]["quantity"] == 7  # 3.5 l in 500 ml packs
        assert cart["lines"][0]["item_id"] == milk
        assert (cart["to_pay"], cart["total"]) == ("₹210.00", "210.00")
        assert swiggy.im.calls[-2][1]["items"] == [
            {"spinId": "spin-milk-500", "skuId": "sku-milk-500", "quantity": 7}
        ]

        choices = client.get(f"/api/households/{hid}/swiggy/payment-options").json()
        assert {c["id"] for c in choices} == {
            "upi_app:gpay://upi/",
            "upi_qr:PayWithQR",
            "cash:Cash",
        }  # Swiggy Money is not offered here

        placed = place(client, hid, cart["checkout_id"], "cash:Cash")
        assert placed.status_code == 200, placed.text
        order = placed.json()
        assert order["status"] == "placed"
        assert order["order_ids"] == ["ORD-1"]
        assert order["message"] == "Instamart order placed successfully"  # Swiggy's words
        assert ("checkout", {"addressId": ADDRESS_ID, "paymentMethod": "Cash"}) in swiggy.im.calls

        # The order is in spending and the milk is restocked.
        purchases = client.get(f"/api/households/{hid}/purchases").json()
        assert purchases[0]["external_id"] == "ORD-1"
        assert purchases[0]["total"] == "210.00"
        assert purchases[0]["lines"][0]["amount"] == 3500
        events = client.get(f"/api/items/{milk}/stock-events").json()
        assert any(e["kind"] == "restock" and e["amount"] == 3500 for e in events)

        # The same review cannot be ordered twice.
        again = place(client, hid, cart["checkout_id"], "cash:Cash")
        assert again.status_code == 409
        assert swiggy.im.names().count("checkout") == 1

    def test_no_order_without_confirmation(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        refused = place(client, hid, cart["checkout_id"], "cash:Cash", confirmed=False)
        assert refused.status_code == 422
        assert "checkout" not in swiggy.im.names()

    def test_changed_cart_is_not_ordered(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        swiggy.im.cart[0]["quantity"] = 9  # changed in the Swiggy app after the review
        refused = place(client, hid, cart["checkout_id"], "cash:Cash")
        assert refused.status_code == 409
        assert "review it again" in refused.json()["detail"]
        assert "checkout" not in swiggy.im.names()
        stored = client.get(f"/api/households/{hid}/swiggy/checkouts/{cart['checkout_id']}")
        assert stored.json()["status"] == "superseded"

    def test_only_offered_payment_methods(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        refused = place(client, hid, cart["checkout_id"], "swiggy_money:SwiggyPay")
        assert refused.status_code == 409
        assert "checkout" not in swiggy.im.names()

    def test_new_review_supersedes_old(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, _ = ready_home(client, swiggy)
        first = review(client, hid)
        review(client, hid)
        assert place(client, hid, first["checkout_id"], "cash:Cash").status_code == 409

    def test_lost_answer_is_never_resent(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        swiggy.im.handlers["checkout"] = lambda _: SwiggyUnavailableError("timed out")

        unknown = place(client, hid, cart["checkout_id"], "cash:Cash").json()
        assert unknown["status"] == "unknown"
        assert "recent Swiggy orders" in unknown["message"]
        assert swiggy.im.names().count("checkout") == 1  # no retry

        blocked = client.post(f"/api/households/{hid}/swiggy/cart", json={})
        assert blocked.status_code == 409  # nothing new until the household settles it

        settled = client.post(
            f"/api/households/{hid}/swiggy/checkouts/{cart['checkout_id']}/settle",
            json={"placed": False},
        ).json()
        assert settled["status"] == "failed"
        assert review(client, hid)["checkout_id"] is not None

    def test_swiggy_refusal_fails_cleanly(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        swiggy.im.handlers["checkout"] = lambda _: SwiggyToolError("Minimum order not met")
        failed = place(client, hid, cart["checkout_id"], "cash:Cash").json()
        assert (failed["status"], failed["message"]) == ("failed", "Minimum order not met")

    def test_upi_payment_then_tracking(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        waiting = place(client, hid, cart["checkout_id"], "upi_qr:PayWithQR").json()
        assert waiting["status"] == "awaiting_payment"
        assert waiting["payment_url"] == "https://pay.test/bridge/1"
        assert (
            "checkout",
            {"addressId": ADDRESS_ID, "paymentMethod": "UPI", "generateUPIQR": True},
        ) in swiggy.im.calls

        pay = f"/api/households/{hid}/swiggy/checkouts/{cart['checkout_id']}/payment"
        swiggy.im.payment_statuses = [
            {
                "paasId": "PAAS-1",
                "status": "pending",
                "terminal": False,
                "isTerminalSuccess": False,
                "isTerminalFailure": False,
            },
            {
                "paasId": "PAAS-1",
                "status": "success",
                "terminal": True,
                "isTerminalSuccess": True,
                "isTerminalFailure": False,
            },
        ]
        assert client.post(pay).json()["status"] == "awaiting_payment"
        paid = client.post(pay).json()
        assert paid["status"] == "placed"
        assert (
            "confirm_order",
            {"orderId": "ORD-UPI-1", "paasId": "PAAS-1", "transactionId": "TXN-1"},
        ) in swiggy.im.calls
        assert paid["purchase_id"] is not None

        tracking = client.get(
            f"/api/households/{hid}/swiggy/checkouts/{cart['checkout_id']}/delivery"
        ).json()
        assert tracking[0]["eta_text"] == "10 mins"
        assert tracking[0]["live_eta_available"] is True

    def test_upi_auto_confirmed_and_failed(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        place(client, hid, cart["checkout_id"], "upi_app:gpay://upi/")
        swiggy.im.payment_statuses = [
            {
                "paasId": "PAAS-1",
                "status": "success",
                "terminal": True,
                "isTerminalSuccess": True,
                "isTerminalFailure": False,
                "confirmed": True,
            },
        ]
        pay = f"/api/households/{hid}/swiggy/checkouts/{cart['checkout_id']}/payment"
        assert client.post(pay).json()["status"] == "placed"
        assert "confirm_order" not in swiggy.im.names()  # Swiggy already confirmed it

        # The paid milk covers the plan now, so the second cart is given explicitly.
        milk_line = {"spin_id": "spin-milk-500", "sku_id": "sku-milk-500", "quantity": 1}
        second = review(client, hid, lines=[milk_line])
        place(client, hid, second["checkout_id"], "upi_app:gpay://upi/")
        swiggy.im.payment_statuses = [
            {
                "paasId": "PAAS-1",
                "status": "failed",
                "terminal": True,
                "isTerminalSuccess": False,
                "isTerminalFailure": True,
            },
        ]
        pay = f"/api/households/{hid}/swiggy/checkouts/{second['checkout_id']}/payment"
        assert client.post(pay).json()["status"] == "failed"

    def test_unlinked_plan_items_are_listed(self, client: TestClient, swiggy: Swiggy) -> None:
        hid = make_home(client)
        connect(client, swiggy, hid)
        client.get(f"/api/households/{hid}/swiggy/addresses")
        milk_in_plan(client, hid)
        cart = review(client, hid)
        assert cart["checkout_id"] is None
        assert cart["not_linked"] == ["Milk"]
        assert "update_cart" not in swiggy.im.names()

    def test_cart_from_given_lines(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(
            client, hid, lines=[{"spin_id": "spin-rice-5", "sku_id": "sku-rice-5", "quantity": 1}]
        )
        assert [line["name"] for line in cart["lines"]] == ["Test Basmati Rice"]
        assert cart["lines"][0]["item_id"] is None  # not linked to a pantry item


class TestOrderingEdges:
    def test_login_expiry_at_checkout_places_nothing(
        self, client: TestClient, swiggy: Swiggy
    ) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        swiggy.im.handlers["checkout"] = lambda _: SwiggyAuthError("401")
        failed = place(client, hid, cart["checkout_id"], "cash:Cash").json()
        assert failed["status"] == "failed"
        assert "log in" in failed["message"]
        assert swiggy.im.names().count("checkout") == 1

    def test_multi_store_answer(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        swiggy.im.handlers["checkout"] = lambda _: (
            {
                "orders": [{"orderId": "S1", "status": "PLACED"}, {"error": "Store closed"}],
                "orderCount": 2,
                "successCount": 1,
                "failureCount": 1,
                "allSucceeded": False,
                "paymentMethod": "Cash",
            },
            "Instamart order placed successfully",
        )
        placed = place(client, hid, cart["checkout_id"], "cash:Cash").json()
        assert (placed["status"], placed["order_ids"]) == ("placed", ["S1"])
        assert "Some stores failed" in placed["message"]
        assert placed["purchase_id"] is None  # each store's order comes in with the import

    def test_payment_cap_confirms_once_then_unknown(
        self, client: TestClient, swiggy: Swiggy
    ) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        place(client, hid, cart["checkout_id"], "upi_qr:PayWithQR")
        app = client.app
        assert isinstance(app, FastAPI)
        app.dependency_overrides[get_now] = lambda: NOW + timedelta(minutes=3)  # cap is 2 min
        swiggy.im.payment_statuses = [
            {
                "paasId": "PAAS-1",
                "status": "pending",
                "terminal": False,
                "isTerminalSuccess": False,
                "isTerminalFailure": False,
            },
        ]
        swiggy.im.handlers["confirm_order"] = lambda a: {
            "orderId": a["orderId"],
            "result": "pending",
        }
        pay = f"/api/households/{hid}/swiggy/checkouts/{cart['checkout_id']}/payment"
        settled = client.post(pay).json()
        assert settled["status"] == "unknown"
        assert swiggy.im.names().count("confirm_order") == 1

        not_waiting = client.post(pay)
        assert not_waiting.status_code == 409

        placed = client.post(
            f"/api/households/{hid}/swiggy/checkouts/{cart['checkout_id']}/settle",
            json={"placed": True},
        ).json()
        assert placed["status"] == "placed"
        assert placed["order_ids"] == ["ORD-UPI-1"]  # Swiggy named it before the answer was lost
        assert placed["purchase_id"] is not None
        again = client.post(
            f"/api/households/{hid}/swiggy/checkouts/{cart['checkout_id']}/settle",
            json={"placed": True},
        )
        assert again.status_code == 409

    def test_double_tap_sends_one_order(
        self, client: TestClient, swiggy: Swiggy, session_factory: sessionmaker[Session]
    ) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        outcomes: list[object] = []

        async def tap() -> None:
            with session_factory() as session:
                try:
                    done = await checkout_service.place_order(
                        session,
                        swiggy.gateway,
                        hid,
                        cart["checkout_id"],
                        payment_choice="cash:Cash",
                        confirmed=True,
                        now=NOW,
                    )
                    outcomes.append(done.checkout.status)
                except ConflictError as exc:
                    outcomes.append(exc)

        async def two_taps() -> None:
            async with anyio.create_task_group() as taps:
                taps.start_soon(tap)
                taps.start_soon(tap)

        anyio.run(two_taps)
        assert swiggy.im.names().count("checkout") == 1
        assert CheckoutStatus.PLACED in outcomes
        assert sum(isinstance(o, ConflictError) for o in outcomes) == 1

    def test_claim_is_one_step(
        self, client: TestClient, swiggy: Swiggy, session_factory: sessionmaker[Session]
    ) -> None:
        """Two places that both saw the reviewed cart (another worker, the bot): one wins."""
        hid, _ = ready_home(client, swiggy)
        cid = review(client, hid)["checkout_id"]
        with session_factory() as first, session_factory() as second:
            mine = checkout_service.household_checkout(first, hid, cid)
            theirs = checkout_service.household_checkout(second, hid, cid)
            checkout_service._claim(first, mine, NOW)
            with pytest.raises(ConflictError, match="already being ordered"):
                checkout_service._claim(second, theirs, NOW)
        assert client.get(f"/api/households/{hid}/swiggy/checkouts/{cid}").json()["status"] == (
            "placing"
        )

    def test_nothing_sent_means_the_cart_can_be_ordered_again(
        self, client: TestClient, swiggy: Swiggy
    ) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        swiggy.im.handlers["get_payment_options"] = lambda _: SwiggyToolError("Try later")
        assert place(client, hid, cart["checkout_id"], "cash:Cash").status_code == 409
        stored = client.get(f"/api/households/{hid}/swiggy/checkouts/{cart['checkout_id']}")
        assert stored.json()["status"] == "reviewed"  # nothing went out
        swiggy.im.handlers["get_payment_options"] = lambda _: PAYMENT_OPTIONS
        assert place(client, hid, cart["checkout_id"], "cash:Cash").json()["status"] == "placed"

    def test_item_deleted_after_review_still_records_the_order(
        self, client: TestClient, swiggy: Swiggy
    ) -> None:
        hid, milk = ready_home(client, swiggy)
        cart = review(client, hid)
        assert client.delete(f"/api/items/{milk}").status_code == 204
        placed = place(client, hid, cart["checkout_id"], "cash:Cash")
        assert placed.status_code == 200, placed.text
        assert placed.json()["status"] == "placed"
        purchase = client.get(f"/api/households/{hid}/purchases").json()[0]
        assert purchase["external_id"] == "ORD-1"
        assert purchase["lines"][0]["item_id"] is None

    def test_unreadable_answer_is_unknown(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        swiggy.im.handlers["checkout"] = lambda _: {"status": "PENDING_PAYMENT"}  # no order id
        unknown = place(client, hid, cart["checkout_id"], "cash:Cash")
        assert unknown.status_code == 200, unknown.text
        assert unknown.json()["status"] == "unknown"
        assert swiggy.im.names().count("checkout") == 1

    def test_closing_failure_after_the_order_is_not_an_error(
        self, client: TestClient, swiggy: Swiggy
    ) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        swiggy.im.fail_on_close = True
        placed = place(client, hid, cart["checkout_id"], "cash:Cash")
        assert placed.status_code == 200, placed.text
        assert placed.json()["status"] == "placed"

    def test_checkouts_belong_to_their_household(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, _ = ready_home(client, swiggy)
        cart = review(client, hid)
        other = make_home(client)
        assert (
            client.get(
                f"/api/households/{other}/swiggy/checkouts/{cart['checkout_id']}"
            ).status_code
            == 404
        )
        assert place(client, other, cart["checkout_id"], "cash:Cash").status_code == 409


def swiggy_order(order_id: str, minutes: int, items: list[tuple[str, int]], total: float) -> J:
    """A test order in get_orders' shape, made `minutes` after the test's NOW."""
    return {
        "orderId": order_id,
        "status": "DELIVERED",
        "createdAt": (NOW + timedelta(minutes=minutes)).isoformat(),
        "itemCount": len(items),
        "totalAmount": total,
        "orderType": "INSTAMART",
        "isActive": False,
        "currentStatus": "DELIVERED",
        "historyStatus": "DELIVERED",
        "items": [{"name": name, "quantity": quantity} for name, quantity in items],
    }


def lost_attempt(client: TestClient, swiggy: Swiggy, hid: int, **body: Any) -> int:
    """A reviewed cart whose checkout answer is lost: UNKNOWN."""
    cart = review(client, hid, **body)
    swiggy.im.handlers["checkout"] = lambda _: SwiggyUnavailableError("timed out")
    assert place(client, hid, cart["checkout_id"], "cash:Cash").json()["status"] == "unknown"
    checkout_id: int = cart["checkout_id"]
    return checkout_id


class TestLostAnswer:
    def test_lookup_then_settle_records_the_order(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, milk = ready_home(client, swiggy)
        cid = lost_attempt(client, swiggy, hid)  # 7 x Test Toned Milk, Rs 210
        swiggy.im.orders = [
            swiggy_order("MATCH-1", 1, [("Test Toned Milk", 7)], 210),
            swiggy_order("OTHER-1", -5, [("Test Basmati Rice", 1)], 480),
            swiggy_order("OLD-1", -120, [("Test Toned Milk", 7)], 210),  # outside the window
        ]
        base = f"/api/households/{hid}/swiggy/checkouts/{cid}"

        found = client.get(f"{base}/possible-orders").json()
        assert [(f["order_id"], f["likely"]) for f in found] == [
            ("MATCH-1", True),
            ("OTHER-1", False),
        ]
        match = found[0]
        assert (match["minutes_apart"], match["total"], match["status_text"]) == (
            1,
            "210.00",
            "DELIVERED",
        )
        assert (match["same_total"], match["same_items"], match["same_order_id"]) == (
            True,
            True,
            False,
        )
        assert match["lines"] == [{"name": "Test Toned Milk", "quantity": 7.0}]
        assert swiggy.im.names().count("checkout") == 1  # looking never re-sends

        settled = client.post(f"{base}/settle", json={"placed": True, "order_id": "MATCH-1"})
        assert settled.status_code == 200, settled.text
        assert (settled.json()["status"], settled.json()["order_ids"]) == ("placed", ["MATCH-1"])
        purchase = client.get(f"/api/households/{hid}/purchases").json()[0]
        assert (purchase["external_id"], purchase["bought_on"]) == ("MATCH-1", TODAY.isoformat())
        events = client.get(f"/api/items/{milk}/stock-events").json()
        assert any(e["kind"] == "restock" and e["amount"] == 3500 for e in events)

        summary = client.post(f"/api/households/{hid}/swiggy/import-orders").json()
        assert (summary["imported"], summary["already_recorded"]) == (2, 1)  # no double count
        assert client.get(f"{base}/possible-orders").status_code == 409  # already settled

    def test_imported_first_then_settled(self, client: TestClient, swiggy: Swiggy) -> None:
        hid, _ = ready_home(client, swiggy)
        cid = lost_attempt(client, swiggy, hid)
        swiggy.im.orders = [swiggy_order("MATCH-2", 0, [("Test Toned Milk", 7)], 210)]
        client.post(f"/api/households/{hid}/swiggy/import-orders")
        imported = client.get(f"/api/households/{hid}/purchases").json()

        settled = client.post(
            f"/api/households/{hid}/swiggy/checkouts/{cid}/settle",
            json={"placed": True, "order_id": "MATCH-2"},
        ).json()
        assert settled["purchase_id"] == imported[0]["id"]  # linked, not recorded twice
        assert len(client.get(f"/api/households/{hid}/purchases").json()) == 1

    def test_orders_of_other_attempts_are_not_offered(
        self, client: TestClient, swiggy: Swiggy
    ) -> None:
        hid, _ = ready_home(client, swiggy)
        first = review(client, hid)
        assert place(client, hid, first["checkout_id"], "cash:Cash").json()["order_ids"] == [
            "ORD-1"
        ]
        rice = [{"spin_id": "spin-rice-5", "sku_id": "sku-rice-5", "quantity": 1}]
        cid = lost_attempt(client, swiggy, hid, lines=rice)
        swiggy.im.orders = [
            swiggy_order("ORD-1", 0, [("Test Toned Milk", 7)], 210),
            swiggy_order("RICE-1", 2, [("Test Basmati Rice", 1)], 480),
        ]
        base = f"/api/households/{hid}/swiggy/checkouts/{cid}"

        found = client.get(f"{base}/possible-orders").json()
        assert [(f["order_id"], f["likely"]) for f in found] == [("RICE-1", True)]

        taken = client.post(f"{base}/settle", json={"placed": True, "order_id": "ORD-1"})
        assert taken.status_code == 409
        mixed = client.post(f"{base}/settle", json={"placed": False, "order_id": "RICE-1"})
        assert mixed.status_code == 422
        assert client.get(f"{base}").json()["status"] == "unknown"  # still open


class TestOrderHistory:
    def test_import_then_link_restocks_past_orders(
        self, client: TestClient, swiggy: Swiggy
    ) -> None:
        hid = make_home(client)
        connect(client, swiggy, hid)
        swiggy.im.orders = [
            {
                "orderId": "OLD-1",
                "status": "DELIVERED",
                "createdAt": "2026-12-10T08:00:00Z",
                "itemCount": 1,
                "totalAmount": 120,
                "orderType": "INSTAMART",
                "isActive": False,
                "currentStatus": "DELIVERED",
                "historyStatus": "DELIVERED",
                "items": [{"name": "Test Toned Milk", "quantity": 4}],
                "billDetails": {
                    "itemTotal": 120,
                    "deliveryFee": 0,
                    "packagingFee": 0,
                    "grandTotal": 125,
                },
            },
            {
                "orderId": "NOW-1",
                "status": "ON_THE_WAY",
                "createdAt": "2026-12-15T04:00:00Z",
                "itemCount": 1,
                "totalAmount": 60,
                "orderType": "INSTAMART",
                "isActive": True,
                "currentStatus": "ON_THE_WAY",
                "historyStatus": "ACTIVE",
                "items": [],
            },
            {
                "orderId": "CXL-1",
                "status": "CANCELLED",
                "createdAt": "2026-12-12T04:00:00Z",
                "itemCount": 1,
                "totalAmount": 60,
                "orderType": "INSTAMART",
                "isActive": False,
                "currentStatus": "CANCELLED",
                "historyStatus": "CANCELLED",
                "items": [],
            },
        ]
        summary = client.post(f"/api/households/{hid}/swiggy/import-orders").json()
        assert (summary["imported"], summary["still_active"], summary["cancelled"]) == (1, 1, 1)
        assert summary["unlinked_names"] == ["Test Toned Milk"]

        purchase = client.get(f"/api/households/{hid}/purchases").json()[0]
        assert (purchase["bought_on"], purchase["total"]) == ("2026-12-10", "125.00")
        assert purchase["lines"][0]["price"] is None  # Swiggy gives only the total
        unlinked = client.get(f"/api/households/{hid}/swiggy/unlinked").json()
        assert unlinked == [{"name": "Test Toned Milk", "lines": 1, "packs": 4.0}]

        milk = client.post(
            f"/api/households/{hid}/items", json={"name": "Milk", "unit": "ml"}
        ).json()
        linked = client.put(
            f"/api/items/{milk['id']}/swiggy-products",
            json={"name": "test toned  milk", "pack_amount": 0.5, "pack_unit": "l"},
        ).json()
        assert linked["restocked_lines"] == 1
        events = client.get(f"/api/items/{milk['id']}/stock-events").json()
        assert [(e["kind"], e["day"], e["amount"]) for e in events] == [
            ("restock", "2026-12-10", 2000)
        ]
        assert client.get(f"/api/households/{hid}/swiggy/unlinked").json() == []

        again = client.post(f"/api/households/{hid}/swiggy/import-orders").json()
        assert (again["imported"], again["already_recorded"]) == (0, 1)

    def test_spending_counts_unpriced_lines_as_other(
        self, client: TestClient, swiggy: Swiggy
    ) -> None:
        hid = make_home(client)
        connect(client, swiggy, hid)
        swiggy.im.orders = [
            {
                "orderId": "OLD-2",
                "status": "DELIVERED",
                "createdAt": "2026-12-14T08:00:00Z",
                "itemCount": 1,
                "totalAmount": 99.5,
                "orderType": "INSTAMART",
                "isActive": False,
                "currentStatus": "DELIVERED",
                "historyStatus": "DELIVERED",
                "items": [{"name": "Test Basmati Rice", "quantity": 1}],
            },
        ]
        client.post(f"/api/households/{hid}/swiggy/import-orders")
        week = client.get(f"/api/households/{hid}/spending", params={"weeks": 1}).json()[0]
        assert week["total"] == "99.50"
        assert week["by_category"] == {"Other": "99.50"}


class TestSwiggyErrors:
    def test_login_expiry_asks_to_log_in_again(self, client: TestClient, swiggy: Swiggy) -> None:
        hid = make_home(client)
        connect(client, swiggy, hid)
        swiggy.login.fail_refresh = True
        swiggy.im.handlers["get_addresses"] = lambda _: SwiggyAuthError("expired")
        response = client.get(f"/api/households/{hid}/swiggy/addresses")
        assert response.status_code == 409
        assert response.json()["error"] == "swiggy_login_needed"

    def test_renewed_login_survives_a_failed_request(
        self, client: TestClient, swiggy: Swiggy
    ) -> None:
        hid = make_home(client)
        connect(client, swiggy, hid)
        app = client.app
        assert isinstance(app, FastAPI)
        app.dependency_overrides[get_now] = lambda: NOW + timedelta(days=5, seconds=-30)
        addresses = swiggy.im.handlers["get_addresses"]
        swiggy.im.handlers["get_addresses"] = lambda _: SwiggyToolError("Not serviceable")
        refused = client.get(f"/api/households/{hid}/swiggy/addresses")
        assert refused.status_code == 409  # the login was renewed, then Swiggy refused
        assert swiggy.login.issued == 2

        swiggy.im.handlers["get_addresses"] = addresses
        assert client.get(f"/api/households/{hid}/swiggy/addresses").status_code == 200
        assert swiggy.login.issued == 2  # the renewed login was kept

    def test_refusal_and_outage_codes(self, client: TestClient, swiggy: Swiggy) -> None:
        hid = make_home(client)
        connect(client, swiggy, hid)
        swiggy.im.handlers["get_addresses"] = lambda _: SwiggyToolError("Not serviceable")
        refused = client.get(f"/api/households/{hid}/swiggy/addresses")
        assert (refused.status_code, refused.json()["error"]) == (409, "swiggy_refused")
