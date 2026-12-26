import base64
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from home_butler.api import app as app_module
from home_butler.api.deps import get_swiggy, get_transcriber, get_zepto
from home_butler.api.routes import web as web_routes
from home_butler.api.routes.web import get_bot_token, optional_speaker
from home_butler.bot import chat
from home_butler.core.config import Settings
from home_butler.db.models import Member, TelegramChat
from home_butler.web import auth
from tests.agent_fakes import say, use
from tests.api.test_agent_api import order_script, use_model, zepto_home, zepto_order_script
from tests.api.test_swiggy_api import make_home, milk_in_plan, ready_home, swiggy_order
from tests.conftest import NOW
from tests.integration.test_bot import make_deps, private
from tests.swiggy_fakes import fake_swiggy, stock_pasta
from tests.unit.test_web_auth import TOKEN, signed_init_data
from tests.zepto_fakes import WORK_ID, fake_zepto, product_details, saved_address

# The web app's API (/web/...): signing in, the list, talking, ordering and the dashboard.
# Telegram user ids, the bot token and the bot's username are test inputs; the model is the
# scripted FakeModel and Swiggy the fakes in tests/swiggy_fakes.py.

OWNER = 1001  # test Telegram user ids
NEIGHBOUR = 1002
STRANGER = 1003
BOT = "test_butler_bot"


# --------------------------------------------------
# 1. HELPERS
# --------------------------------------------------


@pytest.fixture
def web(client):
    # The app as the web page sees it: a bot token, a running bot and the fake Swiggy
    fakes = fake_swiggy()
    client.app.dependency_overrides[get_bot_token] = lambda: TOKEN
    client.app.dependency_overrides[get_swiggy] = lambda: fakes["gateway"]
    client.app.state.bot_username = BOT
    return fakes


def on_telegram(session, hid, user_id):
    # The household's first member uses this Telegram account
    member = session.query(Member).filter_by(household_id=hid).order_by(Member.id).first()
    member.telegram_user_id = user_id
    session.commit()
    return member


def bearer(user_id):
    return {"Authorization": f"Bearer {auth.make_session(TOKEN, user_id)}"}


def home_on_telegram(client, session, user_id=OWNER):
    hid = make_home(client)
    on_telegram(session, hid, user_id)
    return hid


def post_ok(client, url, user_id=OWNER, headers=None, **kwargs):
    response = client.post(url, headers={**bearer(user_id), **(headers or {})}, **kwargs)
    assert response.status_code == 200, response.text
    return response.json()


# --------------------------------------------------
# 2. SIGNING IN
# --------------------------------------------------


@pytest.mark.anyio
async def test_browser_login_through_the_bot(client, web, session):
    home_on_telegram(client, session)
    started = client.post("/web/login/start").json()
    code = started["code"]
    assert started["link"] == f"https://t.me/{BOT}?start=login_{code}"
    assert client.post("/web/login/check", json={"code": code}).json() == {"status": "waiting"}

    # In the bot: /start login_<code> asks first, the button logs in
    deps, _ = make_deps()
    (question,) = await chat.on_command(
        session, deps, private(OWNER), "start", [f"login_{code}"], NOW
    )
    assert "Log in to Pantrio on the web?" in question["text"]
    ((label, data),) = question["buttons"]
    assert label == "Log in on the web" and len(data.encode()) <= 64  # Telegram's limit
    tapped = await chat.on_button(session, deps, private(OWNER), data, NOW)
    session.commit()
    assert tapped["answer"] == "Logged in"

    done = client.post("/web/login/check", json={"code": code}).json()
    assert (done["status"], done["name"]) == ("done", "A")
    me = client.get("/web/me", headers={"Authorization": f"Bearer {done['token']}"})
    assert me.json() == {
        "name": "A",
        "household": "Test home",
        "bot_username": BOT,
        "store": "swiggy",
    }

    # The code works once only
    assert client.post("/web/login/check", json={"code": code}).json() == {"status": "expired"}
    again = await chat.on_button(session, deps, private(OWNER), data, NOW)
    assert "used up or expired" in again["answer"]


@pytest.mark.anyio
async def test_strangers_cannot_approve_a_login(client, web, session):
    home_on_telegram(client, session)
    code = client.post("/web/login/start").json()["code"]
    deps, _ = make_deps()
    (answer,) = await chat.on_command(
        session, deps, private(STRANGER), "start", [f"login_{code}"], NOW
    )
    assert answer["buttons"] is None
    refused = await chat.on_button(session, deps, private(STRANGER), f"weblogin:{code}", NOW)
    assert "Only people in a household" in refused["answer"]
    assert client.post("/web/login/check", json={"code": code}).json() == {"status": "waiting"}


def test_login_codes_expire(client, web, session):
    home_on_telegram(client, session)
    code = client.post("/web/login/start").json()["code"]
    later = NOW + timedelta(minutes=auth.LOGIN_MINUTES)
    with pytest.raises(Exception, match="used up or expired"):
        auth.approve_login(session, code, OWNER, later)
    assert client.post("/web/login/check", json={"code": "unknown"}).json() == {"status": "expired"}


def test_login_starts_are_limited_per_caller(client, web, session):
    # Each start saves a code, so one caller cannot flood the table
    home_on_telegram(client, session)
    for _ in range(web_routes.LOGIN_STARTS):
        assert client.post("/web/login/start").status_code == 200
    blocked = client.post("/web/login/start")
    assert blocked.status_code == 429
    assert "Too many logins" in blocked.json()["detail"]
    other = client.post("/web/login/start", headers={"Cf-Connecting-Ip": "203.0.113.5"})
    assert other.status_code == 200  # another caller through the tunnel (test address)

    starts = {}
    for _ in range(web_routes.LOGIN_STARTS):
        web_routes.count_login_start(starts, "x", NOW)
    later = NOW + web_routes.LOGIN_WINDOW
    web_routes.count_login_start(starts, "x", later)  # the old ones ran out
    assert starts == {"x": [later]}


def test_browser_login_needs_the_running_bot(client, web):
    client.app.state.bot_username = None
    response = client.post("/web/login/start")
    assert response.status_code == 409
    assert "bot is not running" in response.json()["detail"]


def test_mini_app_login(client, web, session):
    home_on_telegram(client, session)
    data = signed_init_data(TOKEN, OWNER, NOW - timedelta(minutes=1))
    signed = client.post("/web/login/telegram", json={"init_data": data})
    assert signed.status_code == 200, signed.text
    assert signed.json()["name"] == "A"

    # Genuine data from someone who is not in a household: no session
    data = signed_init_data(TOKEN, STRANGER, NOW)
    refused = client.post("/web/login/telegram", json={"init_data": data})
    assert (refused.status_code, refused.json()["error"]) == (401, "sign_in")

    forged = signed_init_data("999:test-wrong-token", OWNER, NOW)
    assert client.post("/web/login/telegram", json={"init_data": forged}).status_code == 401


def test_pages_need_a_session(client, web, session):
    home_on_telegram(client, session)
    for headers in ({}, {"Authorization": "Bearer nonsense"}, {"Authorization": "Basic x"}):
        response = client.get("/web/list", headers=headers)
        assert (response.status_code, response.json()["error"]) == (401, "sign_in")

    # Someone removed from the household loses access at once
    client.get("/web/me", headers=bearer(OWNER)).raise_for_status()
    member = session.query(Member).filter_by(telegram_user_id=OWNER).one()
    member.telegram_user_id = None
    session.commit()
    assert client.get("/web/me", headers=bearer(OWNER)).status_code == 401


def test_web_app_needs_the_bot_token(client, monkeypatch):
    client.app.dependency_overrides.pop(get_bot_token, None)
    settings = Settings(_env_file=None, telegram_bot_token=None)
    monkeypatch.setattr(web_routes, "get_settings", lambda: settings)
    response = client.post("/web/login/start")
    assert response.status_code == 409
    assert "TELEGRAM_BOT_TOKEN" in response.json()["detail"]


# --------------------------------------------------
# 3. LIST, DASHBOARD AND OTHER HOUSEHOLDS
# --------------------------------------------------


def test_list_and_dashboard_show_the_plan(client, web, session):
    hid = home_on_telegram(client, session)
    milk_in_plan(client, hid)

    shown = client.get("/web/list", headers=bearer(OWNER)).json()
    assert shown["source"] == "plan"
    (group,) = shown["groups"]
    line = group["lines"][0]
    # A week of milk is 3.5 l; the plan rounds it up to whole 1 l packs
    assert (line["name"], line["detail"], line["quantity"]) == ("Milk", "4 l", 4)

    board = client.get("/web/dashboard", headers=bearer(OWNER)).json()
    assert board["household"] == "Test home"
    assert len(board["weeks"]) == 8
    (milk,) = board["pantry"]
    assert (milk["name"], milk["stock"]) == ("Milk", "0 ml")


def test_other_households_stay_hidden(client, web, session):
    home_on_telegram(client, session)
    theirs = home_on_telegram(client, session, NEIGHBOUR)
    client.patch(f"/api/households/{theirs}", json={"name": "Neighbour home"})
    milk_in_plan(client, theirs)

    assert client.get("/web/list", headers=bearer(OWNER)).json()["groups"] == []
    board = client.get("/web/dashboard", headers=bearer(OWNER)).json()
    assert (board["household"], board["pantry"]) == ("Test home", [])


def test_cart_shows_only_while_an_order_waits(client, web, session):
    hid, _ = ready_home(client, web)
    on_telegram(session, hid, OWNER)

    # A cart reviewed but never proposed stays out of the list: the plan may change after it
    client.post(f"/api/households/{hid}/swiggy/cart", json={}).raise_for_status()
    shown = client.get("/web/list", headers=bearer(OWNER)).json()
    assert (shown["source"], shown["proposals"]) == ("plan", [])

    use_model(client, order_script())
    (proposal,) = post_ok(client, "/web/messages", json={"text": "Order the milk"})["proposals"]

    # Opening the page again still shows the cart and the order waiting for an OK
    shown = client.get("/web/list", headers=bearer(OWNER)).json()
    assert (shown["source"], shown["total_paise"]) == ("cart", 21000)
    assert shown["proposals"] == [proposal]
    (group,) = shown["groups"]
    assert group["lines"][0]["quantity"] == 7

    # Declined: back to the plan
    post_ok(client, f"/web/proposals/{proposal['id']}/decline")
    shown = client.get("/web/list", headers=bearer(OWNER)).json()
    assert (shown["source"], shown["proposals"]) == ("plan", [])


def test_orders_proposed_in_another_chat_show_too(client, web, session):
    hid, _ = ready_home(client, web)
    on_telegram(session, hid, OWNER)
    use_model(client, order_script())
    sent = client.post(f"/api/households/{hid}/agent/messages", json={"text": "Order it"})
    (proposal,) = sent.json()["proposals"]

    shown = client.get("/web/list", headers=bearer(OWNER)).json()
    assert [p["id"] for p in shown["proposals"]] == [proposal["id"]]
    # ...and only to this household
    home_on_telegram(client, session, NEIGHBOUR)
    assert client.get("/web/list", headers=bearer(NEIGHBOUR)).json()["proposals"] == []


# --------------------------------------------------
# 4. TALKING AND ORDERING
# --------------------------------------------------


def test_typed_message_shares_the_private_chat(client, web, session):
    hid = home_on_telegram(client, session)
    model = use_model(client, [say("Noted."), say("Still here.")])
    first = post_ok(client, "/web/messages", json={"text": "We have no milk"})
    assert (first["reply"], first["proposals"]) == ("Noted.", [])
    assert first["list"]["source"] == "plan"

    # The person's private chat with the bot (its chat id is their user id)
    chat_row = session.query(TelegramChat).filter_by(chat_id=OWNER).one()
    assert chat_row.household_id == hid and chat_row.conversation_id is not None
    post_ok(client, "/web/messages", json={"text": "Hello again"})
    assert len(model.histories[1]) > 1  # the same conversation went on


def fake_voice(client, heard, spoken):
    async def transcribe(audio, filename):
        heard.append((audio, filename))
        return "Add two litres of milk"

    async def speak(text):
        spoken.append(text)
        return b"test mp3"

    client.app.dependency_overrides[get_transcriber] = lambda: transcribe
    client.app.dependency_overrides[optional_speaker] = lambda: speak


def test_voice_in_voice_out(client, web, session):
    home_on_telegram(client, session)
    use_model(client, [say("Added milk.")])
    heard, spoken = [], []
    fake_voice(client, heard, spoken)

    answer = post_ok(
        client,
        "/web/voice",
        content=b"test audio",
        headers={"Content-Type": "audio/ogg; codecs=opus"},
    )
    assert heard == [(b"test audio", "voice.ogg")]
    assert answer["heard"] == "Add two litres of milk"
    assert answer["reply"] == "Added milk."
    assert spoken == ["Added milk."]
    assert base64.b64decode(answer["audio"]) == b"test mp3"


def test_voice_without_speaker_or_audio(client, web, session):
    home_on_telegram(client, session)
    use_model(client, [say("Added milk.")])
    fake_voice(client, [], [])
    client.app.dependency_overrides[optional_speaker] = lambda: None
    answer = post_ok(client, "/web/voice", content=b"test audio")
    assert answer["audio"] is None

    empty = client.post("/web/voice", content=b"", headers=bearer(OWNER))
    assert empty.status_code == 422


def test_order_from_the_web_needs_the_confirm(client, web, session):
    hid, _ = ready_home(client, web)
    on_telegram(session, hid, OWNER)
    use_model(client, order_script())
    answer = post_ok(client, "/web/messages", json={"text": "Order the milk"})
    (proposal,) = answer["proposals"]
    assert "Pay with: Cash on delivery" in proposal["summary"]
    assert "checkout" not in web["im"].names()

    # Someone from another household cannot confirm it
    home_on_telegram(client, session, NEIGHBOUR)
    url = f"/web/proposals/{proposal['id']}/confirm"
    assert client.post(url, headers=bearer(NEIGHBOUR)).status_code == 404
    assert "checkout" not in web["im"].names()

    placed = post_ok(client, url)
    assert (placed["proposal_status"], placed["status"]) == ("confirmed", "placed")
    assert placed["message"] == "Instamart order placed successfully"
    assert client.post(url, headers=bearer(OWNER)).status_code == 409
    assert web["im"].names().count("checkout") == 1


def test_order_preview_and_phone_from_the_web(client, web, session):
    hid, _ = ready_home(client, web)
    on_telegram(session, hid, OWNER)
    use_model(client, order_script())
    (proposal,) = post_ok(client, "/web/messages", json={"text": "Order the milk"})["proposals"]
    url = f"/web/proposals/{proposal['id']}/preview"

    shown = get_ok(client, url)
    assert (shown["store"], shown["payment"], shown["total_paise"]) == (
        "swiggy",
        "Cash on delivery",
        21000,
    )
    (milk,) = shown["items"]
    assert (milk["name"], milk["size"], milk["packs"]) == ("Test Toned Milk", "500 ml", 7)
    assert milk["total_paise"] == milk["each_paise"] * 7
    assert shown["bill"] == [
        {"label": "Item total", "paise": None, "text": "₹210.00", "kind": "fee"}
    ]
    # Swiggy gives no account name; the address is read now, the phone is the saved one
    assert shown["contact"] == {
        "name": None,
        "phone": "+91 90000 00001",
        "address_label": "Home",
        "address_line": "1 Test Street",
        "read_failed": False,
    }
    assert "checkout" not in web["im"].names()

    home_on_telegram(client, session, NEIGHBOUR)
    assert client.get(url, headers=bearer(NEIGHBOUR)).status_code == 404
    assert client.get(url).status_code == 401

    wrong = client.put("/web/phone", json={"phone": "12345"}, headers=bearer(OWNER))
    assert wrong.status_code == 422
    assert "10-digit mobile number" in wrong.text
    saved = client.put("/web/phone", json={"phone": "+91 90000-00002"}, headers=bearer(OWNER))
    assert saved.json() == {"phone": "+91 90000 00002"}
    assert get_ok(client, url)["contact"]["phone"] == "+91 90000 00002"
    assert client.put("/web/phone", json={"phone": "9000000003"}).status_code == 401


def test_zepto_order_preview_from_the_web(client, web, session):
    hid, zepto = zepto_home(client, session)
    zepto.details["pv-penne"] = product_details("pv-penne", "Test Penne", 9900, "500 g")
    on_telegram(session, hid, OWNER)
    use_model(client, zepto_order_script())
    (proposal,) = post_ok(client, "/web/messages", json={"text": "Order penne"})["proposals"]

    shown = get_ok(client, f"/web/proposals/{proposal['id']}/preview")
    assert (shown["store_name"], shown["payment"], shown["packs"]) == (
        "Zepto",
        "Cash on Delivery",
        2,
    )
    labels = [row["label"] for row in shown["bill"]]
    assert labels == ["Items", "Discount", "Delivery fee", "Packaging fee"]
    assert shown["total_paise"] is not None
    assert shown["contact"]["name"] == "Test"
    assert shown["contact"]["address_line"].startswith("1 Test Street")
    assert zepto.placed == 0


def test_decline_from_the_web(client, web, session):
    hid, _ = ready_home(client, web)
    on_telegram(session, hid, OWNER)
    use_model(client, order_script())
    (proposal,) = post_ok(client, "/web/messages", json={"text": "Order it"})["proposals"]
    declined = post_ok(client, f"/web/proposals/{proposal['id']}/decline")
    assert declined == {"proposal_status": "declined"}
    assert "checkout" not in web["im"].names()


# --------------------------------------------------
# 5. CONNECTING SWIGGY FROM THE PAGE
# --------------------------------------------------


def get_ok(client, url, user_id=OWNER):
    response = client.get(url, headers=bearer(user_id))
    assert response.status_code == 200, response.text
    return response.json()


def test_swiggy_connects_from_the_page(client, web, session):
    home_on_telegram(client, session)
    assert get_ok(client, "/web/swiggy") == {
        "connected": False,
        "login_expires_at": None,
        "address_label": None,
        "address_chosen": False,
        "works_only_here": True,  # the test redirect is localhost
        "to_link": 0,
    }

    # One saved address and one past order (test inputs); the browser logs in on Swiggy
    web["im"].orders = [swiggy_order("ORD-1", -60, [("Test Toned Milk", 2)], 60)]
    url = post_ok(client, "/web/swiggy/login")["login_url"]
    code, state = web["login"].authorize(url)
    page = client.get("/auth/swiggy/callback", params={"code": code, "state": state})
    assert "go back to Pantrio" in page.text

    status = get_ok(client, "/web/swiggy")
    assert status["connected"] is True
    assert (status["address_chosen"], status["address_label"]) == (True, "Home")  # the only one
    assert status["to_link"] == 1  # the order's product is not matched to an item yet

    # A second address to choose from
    web["im"].addresses.append(
        {"id": "addr-work", "addressLine": "2 Test Road", "addressCategory": "Work"}
    )
    listed = get_ok(client, "/web/swiggy/addresses")
    assert [a["label"] for a in listed["addresses"]] == ["Home", "Work"]
    unknown = client.put("/web/swiggy/address", json={"address_id": "zz"}, headers=bearer(OWNER))
    assert unknown.status_code == 404
    chosen = client.put(
        "/web/swiggy/address", json={"address_id": "addr-work"}, headers=bearer(OWNER)
    )
    assert chosen.json()["address_label"] == "Work"


def test_swiggy_routes_need_a_session(client, web, session):
    home_on_telegram(client, session)
    assert client.get("/web/swiggy").status_code == 401
    assert client.post("/web/swiggy/login").status_code == 401
    assert client.get("/web/swiggy/addresses", headers=bearer(STRANGER)).status_code == 401


@pytest.fixture
def web_zepto(client, web):
    # The fake Zepto next to the fake Swiggy
    fakes = fake_zepto()
    client.app.dependency_overrides[get_zepto] = lambda: fakes["gateway"]
    return fakes


def test_zepto_connects_from_the_page(client, web_zepto, session):
    home_on_telegram(client, session)
    assert get_ok(client, "/web/zepto") == {
        "connected": False,
        "login_expires_at": None,
        "address_label": None,
        "address_chosen": False,
        "works_only_here": True,  # the test redirect is localhost
        "orders_imported": 0,
    }

    # Two saved addresses (test inputs); the browser logs in on Zepto
    web_zepto["zepto"].addresses.append(saved_address(WORK_ID, "work", "2 Test Road"))
    url = post_ok(client, "/web/zepto/login")["login_url"]
    code, state = web_zepto["login"].authorize(url)
    page = client.get("/auth/zepto/callback", params={"code": code, "state": state})
    assert "go back to Pantrio" in page.text

    status = get_ok(client, "/web/zepto")
    assert (status["connected"], status["address_chosen"]) == (True, False)

    listed = get_ok(client, "/web/zepto/addresses")
    assert [a["label"] for a in listed["addresses"]] == ["Home", "Work"]
    unknown = client.put("/web/zepto/address", json={"address_id": "zz"}, headers=bearer(OWNER))
    assert unknown.status_code == 404
    chosen = client.put("/web/zepto/address", json={"address_id": WORK_ID}, headers=bearer(OWNER))
    assert (chosen.json()["address_chosen"], chosen.json()["address_label"]) == (True, "Work")


def test_store_choice(client, web, session):
    home_on_telegram(client, session)
    assert get_ok(client, "/web/me")["store"] == "swiggy"  # what existing households keep
    chosen = client.put("/web/store", json={"store": "zepto"}, headers=bearer(OWNER))
    assert chosen.json() == {"store": "zepto"}
    assert get_ok(client, "/web/me")["store"] == "zepto"

    unknown = client.put("/web/store", json={"store": "amazon"}, headers=bearer(OWNER))
    assert unknown.status_code == 422
    assert client.put("/web/store", json={"store": "swiggy"}).status_code == 401


def test_zepto_routes_need_a_session(client, web_zepto, session):
    home_on_telegram(client, session)
    assert client.get("/web/zepto").status_code == 401
    assert client.post("/web/zepto/login").status_code == 401
    assert client.get("/web/zepto/addresses", headers=bearer(STRANGER)).status_code == 401


def test_reply_says_when_swiggy_needs_a_login(client, web, session):
    home_on_telegram(client, session)
    use_model(client, [use([("payment_options", {})]), say("Swiggy is not connected yet.")])
    turn = post_ok(client, "/web/messages", json={"text": "How can I pay?"})
    assert turn["swiggy_setup_needed"] is True

    use_model(client, [say("Hello.")])
    assert post_ok(client, "/web/messages", json={"text": "Hi"})["swiggy_setup_needed"] is False


def test_reply_says_when_zepto_needs_a_login(client, web, web_zepto, session):
    home_on_telegram(client, session)
    use_model(client, [use([("zepto_usual_products", {})]), say("Zepto is not connected yet.")])
    turn = post_ok(client, "/web/messages", json={"text": "What do I usually buy?"})
    assert turn["zepto_setup_needed"] is True
    assert turn["swiggy_setup_needed"] is False


# --------------------------------------------------
# 6. SWIGGY PICKS ON THE BOARD
# --------------------------------------------------

PASTA_SCRIPT = [
    use(
        [
            (
                "show_products",
                {
                    "title": "White sauce pasta",
                    "items": [
                        {"name": "Penne", "query": "penne pasta", "packs": None},
                        {"name": "Butter", "query": None, "packs": None},
                        {"name": "Cheese", "query": None, "packs": None},
                    ],
                    "follow_ups": [
                        "Make it for 4",
                        " Make it  for 4 ",
                        "A suggestion far too long to fit on a button",
                        "Cheaper picks",
                        "Skip the cheese",
                        "One too many",
                    ],
                },
            )
        ]
    ),
    say("I picked Penne and Butter. Cheese is out of stock."),
]


def pasta_turn(client, web, session, monkeypatch):
    hid, _ = ready_home(client, web)
    on_telegram(session, hid, OWNER)
    stock_pasta(web["im"], monkeypatch)
    use_model(client, list(PASTA_SCRIPT))
    return hid, post_ok(client, "/web/messages", json={"text": "What do I need for pasta?"})


def test_reply_puts_picks_on_the_board(client, web, session, monkeypatch):
    _, turn = pasta_turn(client, web, session, monkeypatch)
    assert turn["picks_shown"] is True
    assert turn["follow_ups"] == ["Make it for 4", "Cheaper picks", "Skip the cheese"]
    board = turn["list"]["board"]
    assert board["title"] == "White sauce pasta"
    penne, butter, cheese = board["picks"]
    assert (penne["wanted"], penne["name"], penne["price_paise"]) == ("Penne", "Test Penne", 9900)
    assert penne["image_url"].startswith("https://media-assets.swiggy.com/")
    assert (penne["state"], penne["status"]) == ("to_buy", "suggested")
    assert cheese["in_stock"] is False

    # Opening the page again shows the same board; a reply without picks keeps it
    assert client.get("/web/list", headers=bearer(OWNER)).json()["board"] == board
    use_model(client, [say("Hello.")])
    hello = post_ok(client, "/web/messages", json={"text": "Hi"})
    assert (hello["picks_shown"], hello["follow_ups"]) == (False, [])
    assert hello["list"]["board"] == board


def test_add_remove_and_close_from_the_page(client, web, session, monkeypatch):
    _, turn = pasta_turn(client, web, session, monkeypatch)
    penne, butter, cheese = turn["list"]["board"]["picks"]

    shown = post_ok(client, "/web/picks/add-all")
    groups = {g["category"]: g["lines"] for g in shown["groups"]}
    added = groups["For White sauce pasta"]
    assert [(line["name"], line["pick_id"]) for line in added] == [
        ("Test Penne", penne["id"]),
        ("Test Butter", butter["id"]),
    ]
    assert added[0]["image_url"] == penne["image_url"]
    planned = [
        line for name, lines in groups.items() if name != "For White sauce pasta" for line in lines
    ]
    assert [(line["name"], line["pick_id"]) for line in planned] == [("Milk", None)]

    refused = client.post(f"/web/picks/{cheese['id']}/add", headers=bearer(OWNER))
    assert refused.status_code == 422
    assert "out of stock" in refused.json()["detail"]

    removed = client.delete(f"/web/picks/{penne['id']}", headers=bearer(OWNER)).json()
    statuses = [p["status"] for p in removed["board"]["picks"]]
    assert statuses == ["suggested", "added", "suggested"]
    again = post_ok(client, f"/web/picks/{penne['id']}/add")
    assert [p["status"] for p in again["board"]["picks"]][0] == "added"

    # More than one pack of the same product, shown on the board and the list
    url = f"/web/picks/{penne['id']}/packs"
    more = client.put(url, json={"packs": 3}, headers=bearer(OWNER))
    assert more.status_code == 200, more.text
    assert more.json()["board"]["picks"][0]["quantity"] == 3
    assert more.json()["store_name"] == "Swiggy"
    lines = [line for g in more.json()["groups"] for line in g["lines"]]
    (line,) = [line for line in lines if line["pick_id"] == penne["id"]]
    assert line["quantity"] == 3
    assert line["price_paise"] == 3 * penne["price_paise"]
    assert client.put(url, json={"packs": 0}, headers=bearer(OWNER)).status_code == 422

    closed = post_ok(client, "/web/board/close")
    assert closed["board"] is None
    names = [line["name"] for g in closed["groups"] for line in g["lines"]]
    assert "Test Butter" in names and "Test Penne" in names


def test_picks_are_only_the_households_own(client, web, session, monkeypatch):
    _, turn = pasta_turn(client, web, session, monkeypatch)
    pick = turn["list"]["board"]["picks"][0]["id"]
    home_on_telegram(client, session, NEIGHBOUR)
    assert client.post(f"/web/picks/{pick}/add", headers=bearer(NEIGHBOUR)).status_code == 404
    assert client.delete(f"/web/picks/{pick}", headers=bearer(NEIGHBOUR)).status_code == 404
    packs = client.put(f"/web/picks/{pick}/packs", json={"packs": 2}, headers=bearer(NEIGHBOUR))
    assert packs.status_code == 404
    assert client.get("/web/list", headers=bearer(NEIGHBOUR)).json()["board"] is None
    assert client.post("/web/picks/add-all").status_code == 401


# --------------------------------------------------
# 7. WHAT THE TUNNEL CAN REACH
# --------------------------------------------------


def test_admin_api_is_local_only(client, web, session):
    hid = home_on_telegram(client, session)
    assert client.get(f"/api/households/{hid}").status_code == 200
    for header in ("Cf-Connecting-Ip", "X-Forwarded-For"):
        tunnel = {header: "203.0.113.7"}  # a test address from the documentation range
        assert client.get(f"/api/households/{hid}", headers=tunnel).status_code == 404
        assert client.get("/docs", headers=tunnel).status_code == 404
        assert client.get("/openapi.json", headers=tunnel).status_code == 404
        # The web app itself is open through the tunnel
        through = client.get("/web/me", headers={**tunnel, **bearer(OWNER)})
        assert through.status_code == 200


def test_built_web_app_is_served(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<p>test page</p>", encoding="utf-8")
    settings = Settings(_env_file=None, frontend_dist=str(tmp_path))
    monkeypatch.setattr(app_module, "get_settings", lambda: settings)
    with TestClient(app_module.create_app()) as c:
        assert "test page" in c.get("/app/").text
        moved = c.get("/", follow_redirects=False)
        assert (moved.status_code, moved.headers["location"]) == (307, "/app/")


def test_zepto_order_from_the_web(client, web, session):
    hid, zepto = zepto_home(client, session)
    zepto.details["pv-penne"] = product_details("pv-penne", "Test Penne", 9900, "500 g")
    on_telegram(session, hid, OWNER)
    use_model(client, zepto_order_script())
    answer = post_ok(client, "/web/messages", json={"text": "Order penne"})
    (proposal,) = answer["proposals"]
    assert proposal["store"] == "zepto"
    assert (answer["list"]["source"], answer["list"]["cart_store_name"]) == ("cart", "Zepto")
    assert zepto.placed == 0

    url = f"/web/proposals/{proposal['id']}/confirm"
    placed = post_ok(client, url)
    assert (placed["store"], placed["status"], placed["payment_url"]) == ("zepto", "placed", None)
    assert placed["message"].endswith("Track it in the Zepto app.")
    assert client.post(url, headers=bearer(OWNER)).status_code == 409
    assert zepto.placed == 1


def test_zepto_past_orders_from_the_page(client, web, session):
    hid, zepto = zepto_home(client, session)
    on_telegram(session, hid, OWNER)
    zepto.add_past_order("o-1", "2026-12-14T05:00:00Z", [("Test Penne 500 g", 2, 19800)])

    summary = post_ok(client, "/web/zepto/import-orders")
    assert (summary["imported"], summary["unlinked_names"]) == (1, ["Test Penne 500 g"])
    assert get_ok(client, "/web/zepto")["orders_imported"] == 1
    assert client.post("/web/zepto/import-orders").status_code == 401
