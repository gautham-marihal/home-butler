import pytest

from home_butler.agent.conversation import MAX_STEPS, OUT_OF_STEPS
from home_butler.agent.model import AgentBusyError, AgentUnavailableError
from home_butler.api.deps import get_agent_model, get_swiggy
from home_butler.swiggy.tools import SwiggyAuthError, SwiggyUnavailableError
from tests.agent_fakes import FakeModel, last_output, outputs, say, use
from tests.api.test_swiggy_api import make_home, ready_home
from tests.conftest import TODAY
from tests.swiggy_fakes import fake_swiggy, stock_pasta

# The agent through the API, with the model replaced by the scripted FakeModel and Swiggy by
# the fakes in tests/swiggy_fakes.py. Every model step, message and Swiggy answer is test input.

CASH = "cash:Cash"


# --------------------------------------------------
# 1. HELPERS
# --------------------------------------------------


@pytest.fixture
def swiggy(client):
    # {"login", "im", "gateway"}: the fakes, used by the app instead of the real Swiggy
    fakes = fake_swiggy()
    client.app.dependency_overrides[get_swiggy] = lambda: fakes["gateway"]
    return fakes


def use_model(client, script):
    model = FakeModel(script)
    client.app.dependency_overrides[get_agent_model] = lambda: model
    return model


def send(client, hid, text, conversation_id=None):
    response = client.post(
        f"/api/households/{hid}/agent/messages",
        json={"text": text, "conversation_id": conversation_id},
    )
    assert response.status_code == 200, response.text
    return response.json()


def run_tools(client, hid, *calls):
    # One turn in which the model makes these calls together; returns what each tool answered
    model = use_model(client, [use(calls), say("Done.")])
    send(client, hid, "Test message")
    return outputs(model.histories[-1])


def add_milk(client, hid):
    item = client.post(f"/api/households/{hid}/items", json={"name": "Milk", "unit": "ml"})
    return item.json()["id"]


def order_script():
    # The model builds the cart, asks for payment options, then proposes cash
    def propose(history):
        checkout_id = outputs(history)[-2]["checkout_id"]  # this turn's cart
        return use([("propose_order", {"checkout_id": checkout_id, "payment_choice": CASH})])

    return [
        use([("build_cart", {"cover_days": None, "lines": None}), ("payment_options", {})]),
        propose,
        say("Please confirm the order."),
    ]


# --------------------------------------------------
# 2. CONVERSATION
# --------------------------------------------------


def test_tool_call_then_reply_is_saved(client):
    hid = make_home(client)
    milk = add_milk(client, hid)
    reading = {"item": "milk", "kind": "reading", "amount": 1, "unit": "l", "day": None}
    model = use_model(client, [use([("record_stock", reading)]), say("Saved: 1 l of milk.")])
    answer = send(client, hid, "We have 1 litre of milk left")
    assert answer["reply"] == "Saved: 1 l of milk."
    assert (answer["cut_short"], answer["proposals"]) == (False, [])

    # The model saw the household's words first, then its call's result
    first, second = model.histories
    assert first == [{"role": "user", "content": "We have 1 litre of milk left"}]
    assert last_output(second) == {
        "recorded": "reading",
        "item": "Milk",
        "amount": 1000,
        "unit": "ml",
    }
    assert f"Today is Tuesday {TODAY.isoformat()} (Asia/Kolkata)." in model.instructions[0]
    events = client.get(f"/api/items/{milk}/stock-events").json()
    assert [(e["kind"], e["amount"], e["day"]) for e in events] == [
        ("reading", 1000, TODAY.isoformat())
    ]

    # The conversation shows the household's words and the reply, not the tool calls
    shown = client.get(
        f"/api/households/{hid}/agent/conversations/{answer['conversation_id']}"
    ).json()
    assert [(m["role"], m["text"]) for m in shown["messages"]] == [
        ("user", "We have 1 litre of milk left"),
        ("assistant", "Saved: 1 l of milk."),
    ]


def test_next_turn_continues_the_conversation(client):
    hid = make_home(client)
    model = use_model(client, [say("Hello."), say("Still here.")])
    first = send(client, hid, "Hi")
    second = send(client, hid, "Are you there?", first["conversation_id"])
    assert second["conversation_id"] == first["conversation_id"]
    assert model.histories[-1] == [
        {"role": "user", "content": "Hi"},
        {"type": "message", "text": "Hello."},
        {"role": "user", "content": "Are you there?"},
    ]


def test_refused_call_is_rolled_back_and_told_to_the_model(client):
    hid = make_home(client)
    rice = {
        "name": "Rice",
        "unit": "bags",  # not a unit we know
        "category": None,
        "per_person": True,
        "shelf_life_days": None,
    }
    ghee = {"item": "ghee", "kind": "reading", "amount": 1, "unit": "kg", "day": None}
    answers = run_tools(
        client,
        hid,
        ("add_item", rice),
        ("record_stock", ghee),
        ("no_such_tool", {}),
        ("get_plan", "{not json"),
        ("spending", {}),  # arguments missing
    )
    assert answers[0]["kind"] == "invalid"
    assert answers[1]["kind"] == "not_found"
    assert "add_item first" in answers[1]["error"]
    assert answers[2] == {"error": "There is no tool called no_such_tool"}
    assert answers[3] == {"error": "The arguments were not a JSON object"}
    assert answers[4]["kind"] == "bad_arguments"
    assert client.get(f"/api/households/{hid}/items").json() == []


def test_future_stock_is_refused(client):
    hid = make_home(client)
    add_milk(client, hid)
    restock = {"item": "Milk", "kind": "restock", "amount": 1, "unit": "l"}
    (answer,) = run_tools(client, hid, ("record_stock", restock | {"day": "2099-01-01"}))
    assert answer["kind"] == "invalid"
    (bad_day,) = run_tools(client, hid, ("record_stock", restock | {"day": "soon"}))
    assert "2026-12-31" in bad_day["error"]


def test_turn_stops_after_max_steps(client):
    hid = make_home(client)
    model = use_model(client, [use([("household_overview", {})])] * MAX_STEPS)
    answer = send(client, hid, "Loop please")
    assert (answer["reply"], answer["cut_short"]) == (OUT_OF_STEPS, True)
    assert len(model.histories) == MAX_STEPS


def test_cut_short_answer_says_so(client):
    hid = make_home(client)
    use_model(client, [say("", cut_short=True)])
    answer = send(client, hid, "Hi")
    assert answer["cut_short"] is True
    assert "cut short" in answer["reply"]


def test_conversation_belongs_to_its_household_and_provider(client):
    hid = make_home(client)
    other = make_home(client)
    model = use_model(client, [say("Hello.")])
    conversation = send(client, hid, "Hi")["conversation_id"]

    elsewhere = client.post(
        f"/api/households/{other}/agent/messages",
        json={"text": "Hi", "conversation_id": conversation},
    )
    assert elsewhere.status_code == 404
    shown = client.get(f"/api/households/{other}/agent/conversations/{conversation}")
    assert shown.status_code == 404

    model.provider = "another"
    switched = client.post(
        f"/api/households/{hid}/agent/messages",
        json={"text": "Hi", "conversation_id": conversation},
    )
    assert switched.status_code == 409
    assert "start a new one" in switched.json()["detail"]


def test_blank_message_is_refused(client):
    hid = make_home(client)
    use_model(client, [])
    response = client.post(f"/api/households/{hid}/agent/messages", json={"text": "   "})
    assert response.status_code == 422


def test_model_problems(client):
    hid = make_home(client)
    not_set_up = client.post(f"/api/households/{hid}/agent/messages", json={"text": "Hi"})
    assert not_set_up.status_code == 409  # conftest: no model in tests

    use_model(client, [AgentBusyError("slow down"), AgentUnavailableError("down")])
    busy = client.post(f"/api/households/{hid}/agent/messages", json={"text": "Hi"})
    assert (busy.status_code, busy.json()["error"]) == (429, "agent_busy")
    down = client.post(f"/api/households/{hid}/agent/messages", json={"text": "Hi"})
    assert (down.status_code, down.json()["error"]) == (502, "agent_down")


# --------------------------------------------------
# 3. HOUSEHOLD, PANTRY AND SPENDING TOOLS
# --------------------------------------------------


def test_settings_headcount_and_overview(client):
    hid = make_home(client)
    settings = {
        "order_every_days": None,
        "buffer_days": 2,
        "weekly_budget_rupees": 1500.5,
        "home_meals_per_day": None,
        "staple": "rice",
        "meals_out_per_week": None,
    }
    guests = {
        "start": "2026-12-20",
        "end": "2026-12-22",
        "people_change": 2,
        "note": "Test guests",
    }
    changed, refused, nothing, added, overview = run_tools(
        client,
        hid,
        ("update_household_settings", settings),
        ("update_household_settings", settings | {"order_every_days": 0}),
        ("update_household_settings", dict.fromkeys(settings)),
        ("add_headcount_change", guests),
        ("household_overview", {}),
    )
    assert changed == {"changed": ["buffer_days", "staple", "weekly_budget_rupees"]}
    assert refused["kind"] == "invalid"
    assert "order_every_days" in refused["error"]
    assert nothing["kind"] == "invalid"
    assert added["people_change"] == 2
    assert overview["people"] == 2
    assert overview["weekly_budget_rupees"] == 1500.5
    assert (overview["buffer_days"], overview["staple"]) == (2, "rice")
    assert overview["guests_or_away"] == [guests]
    assert overview["swiggy_connected"] is False


def test_items_plan_and_spending(client):
    hid = make_home(client)
    posted = client.post(
        f"/api/households/{hid}/purchases",
        json={
            "source": "manual",
            "bought_on": TODAY.isoformat(),
            "total": "120.00",
            "store": "Test store",
        },
    )
    assert posted.status_code == 201, posted.text
    milk = {
        "name": "Milk",
        "unit": "l",
        "category": "Dairy",
        "per_person": True,
        "shelf_life_days": 2,
    }
    added, lasts, reading, plan, spent, bought = run_tools(
        client,
        hid,
        ("add_item", milk),
        ("record_pack_lasts", {"item": "Milk", "pack_amount": 1, "unit": "l", "lasts_days": 2}),
        (
            "record_stock",
            {"item": "Milk", "kind": "reading", "amount": 0, "unit": "ml", "day": None},
        ),
        ("get_plan", {"cover_days": None}),
        ("spending", {"weeks": 2}),
        ("recent_purchases", {"limit": 5}),
    )
    assert added == {"added": "Milk", "measured_in": "ml"}
    assert lasts["starting_use_from"] == "1 l lasts 2 days for 2"
    assert reading["amount"] == 0
    (line,) = plan["items"]
    assert (line["name"], line["stock"], line["use_is_per"]) == ("Milk", 0, "person")
    assert line["order_amount"] is not None and line["order_amount"] > 0
    assert spent["weeks"][0]["total_rupees"] == 120.0
    assert len(spent["weeks"]) == 2
    assert bought["purchases"][0]["store"] == "Test store"


def test_profile_estimates_then_one_ok(client):
    hid = make_home(client)
    client.patch(f"/api/households/{hid}", json={"staple": "rice"})
    client.post(f"/api/households/{hid}/items", json={"name": "Rice", "unit": "kg"})
    client.post(f"/api/households/{hid}/items", json={"name": "Tea", "unit": "g"})
    picks = {
        "items": [
            {"item": "rice", "food_group": "rice"},
            {"item": "Tea", "food_group": "none"},
        ]
    }
    estimated, waiting = run_tools(
        client, hid, ("estimate_from_profile", picks), ("get_plan", {"cover_days": None})
    )
    [rice] = estimated["estimated"]
    assert rice["item"] == "Rice"
    assert "ICMR-NIN My Plate" in rice["basis"]
    assert estimated["skipped"] == [{"item": "Tea", "why": "no published figure for this item"}]
    assert "confirm them all once" in estimated["next"]
    rice_line = [i for i in waiting["items"] if i["name"] == "Rice"][0]
    assert rice_line["awaiting_confirmation"] is True

    (confirmed,) = run_tools(client, hid, ("confirm_profile_estimates", {}))
    assert confirmed == {"confirmed": ["Rice"]}
    pending = client.get(f"/api/households/{hid}/estimates/pending").json()
    assert pending == []


# --------------------------------------------------
# 4. ORDERING: THE AGENT PROPOSES, ONLY THE HOUSEHOLD'S TAP ORDERS
# --------------------------------------------------


def test_agent_proposes_and_only_the_tap_orders(client, swiggy):
    hid, _ = ready_home(client, swiggy)
    model = use_model(client, order_script())
    answer = send(client, hid, "Order the usual, cash")

    cart, options = outputs(model.histories[1])
    assert cart["lines"][0]["quantity"] == 7
    assert cart["to_pay"] == "₹210.00"
    assert {"id": CASH, "label": "Cash on delivery"} in options["options"]
    proposed = last_output(model.histories[2])
    assert "You cannot place the order" in proposed["next"]
    assert "checkout" not in swiggy["im"].names()  # the model alone ordered nothing

    (proposal,) = answer["proposals"]
    assert proposal["status"] == "pending"
    assert proposal["summary"].splitlines() == [
        "7 x Test Toned Milk (500 ml)",
        "Total: Rs 210.00",
        "Deliver to: Home",
        "Pay with: Cash on delivery",
    ]
    shown = client.get(
        f"/api/households/{hid}/agent/conversations/{answer['conversation_id']}"
    ).json()
    assert [p["id"] for p in shown["proposals"]] == [proposal["id"]]

    confirmed = client.post(f"/api/households/{hid}/agent/proposals/{proposal['id']}/confirm")
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["proposal"]["status"] == "confirmed"
    assert body["proposal"]["outcome"] == "Instamart order placed successfully"
    assert (body["checkout"]["status"], body["checkout"]["order_ids"]) == ("placed", ["ORD-1"])

    again = client.post(f"/api/households/{hid}/agent/proposals/{proposal['id']}/confirm")
    assert again.status_code == 409
    assert swiggy["im"].names().count("checkout") == 1

    # The agent hears about the tap at the start of its next turn, once
    model = use_model(client, [say("Your order is placed."), say("Ok.")])
    send(client, hid, "Did it go through?", answer["conversation_id"])
    note, question = model.histories[0][-2:]
    assert note["role"] == "developer"
    assert "confirmed order proposal" in note["content"]
    assert "Order status: placed" in note["content"]
    assert question == {"role": "user", "content": "Did it go through?"}
    send(client, hid, "Thanks", answer["conversation_id"])
    assert sum(i.get("role") == "developer" for i in model.histories[1]) == 1


def test_decline_orders_nothing(client, swiggy):
    hid, _ = ready_home(client, swiggy)
    use_model(client, order_script())
    answer = send(client, hid, "Order it")
    proposal = answer["proposals"][0]["id"]
    declined = client.post(f"/api/households/{hid}/agent/proposals/{proposal}/decline")
    assert declined.json()["status"] == "declined"
    late = client.post(f"/api/households/{hid}/agent/proposals/{proposal}/confirm")
    assert late.status_code == 409
    assert "checkout" not in swiggy["im"].names()

    model = use_model(client, [say("Ok, not ordering.")])
    send(client, hid, "Never mind", answer["conversation_id"])
    assert "declined order proposal" in model.histories[0][-2]["content"]


def test_newer_proposal_replaces_the_older(client, swiggy):
    hid, _ = ready_home(client, swiggy)
    use_model(client, order_script() + order_script())
    first = send(client, hid, "Order it")
    second = send(client, hid, "Order it again", first["conversation_id"])
    old = first["proposals"][0]["id"]
    (newer,) = second["proposals"]  # the old one is not offered any more
    assert newer["id"] != old
    stale = client.post(f"/api/households/{hid}/agent/proposals/{old}/confirm")
    assert stale.status_code == 409
    assert "superseded" in stale.json()["detail"]


def test_new_cart_withdraws_the_proposal(client, swiggy):
    hid, _ = ready_home(client, swiggy)
    use_model(client, order_script())
    answer = send(client, hid, "Order it")
    proposal = answer["proposals"][0]["id"]
    rebuilt = client.post(f"/api/households/{hid}/swiggy/cart", json={})
    assert rebuilt.status_code == 200, rebuilt.text
    shown = client.get(
        f"/api/households/{hid}/agent/conversations/{answer['conversation_id']}"
    ).json()
    assert shown["proposals"] == []
    stale = client.post(f"/api/households/{hid}/agent/proposals/{proposal}/confirm")
    assert stale.status_code == 409
    assert "checkout" not in swiggy["im"].names()


def test_changed_cart_is_not_ordered(client, swiggy):
    hid, _ = ready_home(client, swiggy)
    use_model(client, order_script())
    answer = send(client, hid, "Order it")
    proposal = answer["proposals"][0]["id"]
    swiggy["im"].cart[0]["quantity"] = 9  # changed in the Swiggy app after the review
    refused = client.post(f"/api/households/{hid}/agent/proposals/{proposal}/confirm")
    assert refused.status_code == 409
    assert "checkout" not in swiggy["im"].names()

    model = use_model(client, [say("The cart changed.")])
    send(client, hid, "What happened?", answer["conversation_id"])
    assert "could not be placed" in model.histories[0][-2]["content"]


def test_swiggy_down_before_sending_lets_them_tap_again(client, swiggy):
    hid, _ = ready_home(client, swiggy)
    use_model(client, order_script())
    proposal = send(client, hid, "Order it")["proposals"][0]["id"]
    get_cart = swiggy["im"].handlers["get_cart"]
    swiggy["im"].handlers["get_cart"] = lambda _: SwiggyUnavailableError("test outage")
    down = client.post(f"/api/households/{hid}/agent/proposals/{proposal}/confirm")
    assert down.status_code == 502
    swiggy["im"].handlers["get_cart"] = get_cart
    retried = client.post(f"/api/households/{hid}/agent/proposals/{proposal}/confirm")
    assert retried.status_code == 200, retried.text
    assert swiggy["im"].names().count("checkout") == 1


def test_proposal_needs_an_offered_payment(client, swiggy):
    hid, _ = ready_home(client, swiggy)

    def propose_twice(history):
        checkout_id = last_output(history)["checkout_id"]
        return use(
            [
                # Not offered for this cart
                (
                    "propose_order",
                    {"checkout_id": checkout_id, "payment_choice": "swiggy_money:SwiggyPay"},
                ),
                ("propose_order", {"checkout_id": 999, "payment_choice": CASH}),
            ]
        )

    model = use_model(
        client,
        [
            use([("build_cart", {"cover_days": None, "lines": None})]),
            propose_twice,
            say("Pick another way to pay."),
        ],
    )
    answer = send(client, hid, "Pay with Swiggy Money")
    not_offered, missing = outputs(model.histories[-1])[-2:]
    assert not_offered["kind"] == "conflict"
    assert missing["kind"] == "not_found"
    assert answer["proposals"] == []
    unknown = client.post(f"/api/households/{hid}/agent/proposals/999/decline")
    assert unknown.status_code == 404


# --------------------------------------------------
# 5. OTHER SWIGGY TOOLS
# --------------------------------------------------


def test_swiggy_tools(client, swiggy):
    hid, _ = ready_home(client, swiggy)
    client.post(f"/api/households/{hid}/items", json={"name": "Rice", "unit": "kg"})
    link = {
        "item": "Rice",
        "name": "Test Basmati Rice",
        "pack_amount": 5,
        "pack_unit": "kg",
        "spin_id": "spin-rice-5",
        "sku_id": "sku-rice-5",
    }
    cart_lines = [{"spin_id": "spin-rice-5", "sku_id": "sku-rice-5", "quantity": 1}]
    status, found, linked, cart, imported = run_tools(
        client,
        hid,
        ("swiggy_status", {}),
        ("search_swiggy", {"item": "Rice", "query": None}),
        ("link_swiggy_product", link),
        ("build_cart", {"cover_days": None, "lines": cart_lines}),
        ("import_swiggy_orders", {}),
    )
    assert status == {"connected": True, "delivery_address": "Home", "address_chosen": True}
    assert any(p["spin_id"] == "spin-rice-5" for p in found["products"])
    assert linked["product"] == "Test Basmati Rice"
    assert [(line["name"], line["quantity"]) for line in cart["lines"]] == [
        ("Test Basmati Rice", 1)
    ]
    assert "imported" in imported

    (state,) = run_tools(client, hid, ("order_status", {"checkout_id": cart["checkout_id"]}))
    assert state["status"] == "reviewed"


def test_swiggy_login_expired_is_explained(client, swiggy):
    hid, _ = ready_home(client, swiggy)
    swiggy["im"].handlers["search_products"] = lambda _: SwiggyAuthError("expired")
    (answer,) = run_tools(client, hid, ("search_swiggy", {"item": "Milk", "query": None}))
    assert answer["kind"] == "swiggy_login_needed"


def test_not_connected(client):
    hid = make_home(client)
    (status,) = run_tools(client, hid, ("swiggy_status", {}))
    assert status["connected"] is False


def test_products_for_a_dish_then_added_by_name(client, swiggy, monkeypatch):
    hid, _ = ready_home(client, swiggy)
    stock_pasta(swiggy["im"], monkeypatch)
    wanted = [
        {"name": "Penne", "query": "penne pasta", "packs": None},
        {"name": "Butter", "query": None, "packs": 2},
        {"name": "Cheese", "query": None, "packs": None},
        {"name": "Milk", "query": None, "packs": None},
    ]
    shown, added, plan = run_tools(
        client,
        hid,
        ("show_products", {"title": "White sauce pasta", "items": wanted, "follow_ups": []}),
        ("add_to_list", {"names": ["butter", "Cheese", "Saffron"]}),
        ("get_plan", {"cover_days": None}),
    )
    assert shown["title"] == "White sauce pasta"
    assert [(p["for"], p["state"]) for p in shown["picks"]] == [
        ("Penne", "to_buy"),
        ("Butter", "to_buy"),
        ("Cheese", "to_buy"),
        ("Milk", "on_list"),  # the plan already buys milk
    ]
    assert shown["picks"][0]["price_rupees"] == 99.0
    assert "one or two short sentences" in shown["next"]

    assert added["added"] == ["Test Butter"]
    assert added["not_added"] == [
        {"name": "Cheese", "why": "Test Cheese is out of stock on Swiggy"},
        {"name": "Saffron", "why": "Not on the board; use show_products first"},
    ]
    assert plan["also_added_from_swiggy"] == [{"name": "Test Butter", "size": "100 g", "packs": 2}]

    everything, removed = run_tools(
        client,
        hid,
        ("add_to_list", {"names": None}),
        ("remove_from_list", {"names": ["Test Penne", "Rice"]}),
    )
    assert everything["added"] == ["Test Penne"]  # butter was added already; milk is planned
    assert removed == {"removed": ["Test Penne"], "not_on_list": ["Rice"], "not_removed": []}


def test_products_need_swiggy(client):
    hid = make_home(client)
    (answer,) = run_tools(
        client,
        hid,
        (
            "show_products",
            {
                "title": "Tea",
                "items": [{"name": "Tea", "query": None, "packs": None}],
                "follow_ups": [],
            },
        ),
    )
    assert answer["kind"] == "swiggy_not_connected"
