import pytest

from home_butler.api.deps import get_zepto
from home_butler.zepto import tools
from home_butler.zepto.tools import FORBIDDEN_MESSAGE, ZeptoForbiddenError, ZeptoUnavailableError
from tests.zepto_fakes import HOME_ID, WORK_ID, fake_zepto, saved_address

# Connecting Zepto through the API, with Zepto replaced by the fakes in tests/zepto_fakes.py.
# All Zepto data here (ids, addresses, tokens) is test input.

CALLBACK = "/auth/zepto/callback"


@pytest.fixture
def zepto(client):
    # {"login", "zepto", "gateway"}: the fakes, used by the app instead of the real Zepto
    fakes = fake_zepto()
    client.app.dependency_overrides[get_zepto] = lambda: fakes["gateway"]
    return fakes


@pytest.fixture
def no_waits(monkeypatch):
    # Outages are retried with backoff: no real waiting in tests
    monkeypatch.setattr(tools, "backoff", lambda attempt: 0)


def make_home(client):
    response = client.post("/api/households", json={"name": "Test home"})
    response.raise_for_status()
    return response.json()["id"]


def connect(client, zepto, hid):
    url = client.post(f"/api/households/{hid}/zepto/login").json()["login_url"]
    code, state = zepto["login"].authorize(url)
    page = client.get(CALLBACK, params={"code": code, "state": state})
    assert page.status_code == 200
    assert "Zepto is connected" in page.text


# --------------------------------------------------
# 1. LOGIN
# --------------------------------------------------


def test_connect_status_and_disconnect(client, zepto):
    hid = make_home(client)
    assert client.get(f"/api/households/{hid}/zepto").json()["connected"] is False

    connect(client, zepto, hid)
    status = client.get(f"/api/households/{hid}/zepto").json()
    assert status["connected"] is True
    assert status["address_id"] == HOME_ID  # the only saved address, chosen by itself
    assert status["address_label"] == "Home"

    assert client.delete(f"/api/households/{hid}/zepto").status_code == 204
    assert len(zepto["login"].revoked) == 1
    assert client.get(f"/api/households/{hid}/zepto").json()["connected"] is False


def test_callback_refuses_unknown_state_and_errors(client, zepto):
    bad_state = client.get(CALLBACK, params={"code": "x", "state": "nope"})
    assert bad_state.status_code == 400
    assert "expired or was already used" in bad_state.text
    cancelled = client.get(CALLBACK, params={"error": "access_denied"})
    assert cancelled.status_code == 400
    assert "access_denied" in cancelled.text


def test_a_state_works_once(client, zepto):
    hid = make_home(client)
    url = client.post(f"/api/households/{hid}/zepto/login").json()["login_url"]
    code, state = zepto["login"].authorize(url)
    assert client.get(CALLBACK, params={"code": code, "state": state}).is_success
    assert client.get(CALLBACK, params={"code": code, "state": state}).status_code == 400


def test_login_survives_zepto_failing_afterwards(client, zepto, no_waits):
    hid = make_home(client)
    zepto["zepto"].handlers["list_saved_addresses"] = lambda _: ZeptoUnavailableError("test")
    connect(client, zepto, hid)
    status = client.get(f"/api/households/{hid}/zepto").json()
    assert status["connected"] is True
    assert status["address_id"] is None


def test_zepto_calls_need_a_login(client, zepto):
    hid = make_home(client)
    response = client.get(f"/api/households/{hid}/zepto/addresses")
    assert response.status_code == 409
    assert "Connect Zepto" in response.json()["detail"]


# --------------------------------------------------
# 2. DELIVERY ADDRESS
# --------------------------------------------------


def test_addresses_and_choice(client, zepto):
    hid = make_home(client)
    zepto["zepto"].addresses.append(saved_address(WORK_ID, "work", "2 Test Road"))
    connect(client, zepto, hid)

    listed = client.get(f"/api/households/{hid}/zepto/addresses").json()
    assert listed["chosen_id"] is None
    assert [(a["label"], a["line"]) for a in listed["addresses"]] == [
        ("Home", "1 Test Street"),
        ("Work", "2 Test Road"),
    ]

    unknown = client.put(f"/api/households/{hid}/zepto/address", json={"address_id": "zz"})
    assert unknown.status_code == 404
    chosen = client.put(f"/api/households/{hid}/zepto/address", json={"address_id": WORK_ID})
    assert chosen.json()["address_label"] == "Work"


def test_refusals_and_outages_get_their_own_answers(client, zepto, no_waits):
    hid = make_home(client)
    connect(client, zepto, hid)

    zepto["zepto"].handlers["list_saved_addresses"] = lambda _: ZeptoForbiddenError(
        FORBIDDEN_MESSAGE
    )
    refused = client.get(f"/api/households/{hid}/zepto/addresses")
    assert (refused.status_code, refused.json()["error"]) == (409, "zepto_forbidden")

    zepto["zepto"].handlers["list_saved_addresses"] = lambda _: ZeptoUnavailableError("test")
    down = client.get(f"/api/households/{hid}/zepto/addresses")
    assert (down.status_code, down.json()["error"]) == (502, "zepto_down")


# --------------------------------------------------
# 3. PAST ORDERS INTO SPENDING
# --------------------------------------------------


def test_past_orders_are_imported(client, zepto):
    hid = make_home(client)
    url = f"/api/households/{hid}/zepto/import-orders"
    assert client.post(url).status_code == 409  # not connected yet

    connect(client, zepto, hid)
    fake = zepto["zepto"]
    fake.add_past_order("o-2", "2026-12-14T05:00:00Z", [("Test Bread", 1, 4500)])
    cancelled = [("Test Bread", 2, 8000)]
    fake.add_past_order("o-1", "2026-12-10T05:00:00Z", cancelled, status="CANCELLED")
    summary = client.post(url).json()
    assert summary == {
        "imported": 1,
        "already_recorded": 0,
        "not_delivered": 1,
        "refunded": 0,
        "unreadable": 0,
        "more_waiting": 0,
        "unlinked_names": ["Test Bread"],
    }
    assert client.get(f"/api/households/{hid}/zepto").json()["orders_imported"] == 1
    assert not {"update_cart", "create_order"} & set(fake.names())
