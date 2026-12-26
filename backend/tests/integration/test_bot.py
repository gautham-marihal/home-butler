from datetime import timedelta
from types import SimpleNamespace

import pytest

from home_butler.agent.model import AgentNotReadyError
from home_butler.api.deps import get_swiggy, get_zepto
from home_butler.bot import chat, members
from home_butler.core.errors import NotReadyError
from home_butler.db.models import Household, Member, TelegramInvite
from home_butler.households import service as households
from home_butler.inputs.speech import SPEAK_LIMIT
from home_butler.pantry import items
from home_butler.swiggy.tools import FORBIDDEN_MESSAGE, SwiggyForbiddenError
from home_butler.zepto.tools import FORBIDDEN_MESSAGE as ZEPTO_FORBIDDEN
from home_butler.zepto.tools import ZeptoForbiddenError
from tests.agent_fakes import FakeModel, last_output, say, use
from tests.api.test_agent_api import order_script, zepto_home, zepto_order_script
from tests.api.test_swiggy_api import ready_home, swiggy_order
from tests.conftest import NOW
from tests.swiggy_fakes import fake_swiggy, stock_pasta
from tests.unit.test_telegram_app import FakeBot
from tests.zepto_fakes import WORK_ID, fake_zepto, product_details, saved_address

# The bot's logic (bot/chat.py and bot/members.py) without Telegram itself.
# Telegram user ids, chat ids, names and the bot's username are test inputs.
# The model is the scripted FakeModel and Swiggy the fakes in tests/swiggy_fakes.py.

ADMIN = 1001  # test Telegram user id of the bot's owner
SISTER = 1002
STRANGER = 1003
GROUP = -5001  # test group chat id
BOT = "test_butler_bot"

pytestmark = pytest.mark.anyio


# --------------------------------------------------
# 1. HELPERS
# --------------------------------------------------


def make_deps(script=(), gateway=None, heard="", seen=None):
    # heard: what the fake transcriber "hears" in any voice note (test input)
    # seen: what the fake photo reader "reads" in any photo (test input)
    model = FakeModel(script)
    deps = {
        "get_model": lambda: model,
        "get_transcriber": lambda: fake_transcriber(heard, deps),
        "get_speaker": lambda: fake_speaker(deps),
        "spoken": [],
        "get_photo_reader": lambda: fake_reader(seen, deps),
        "get_frames": fake_frames,
        "transcribed": [],
        "photos": [],
        "gateway": gateway,
        "zepto": None,
        "locks": {},
        "admins": {ADMIN},
        "bot_username": BOT,
    }
    return deps, model


def fake_transcriber(heard, deps):
    async def transcribe(audio, filename):
        deps["transcribed"].append((audio, filename))
        return heard

    return transcribe


def fake_speaker(deps):
    async def speak(text):
        deps["spoken"].append(text)
        return b"test mp3"

    return speak


def fake_reader(seen, deps):
    async def read(images, item_names, hint=""):
        deps["photos"].append((images, item_names, hint))
        return seen

    return read


async def fake_frames(video, duration_s):
    # Two test frames from any video
    return [b"test frame 1", b"test frame 2"]


SHELF = {
    "kind": "shelf",
    "store": None,
    "bought_on": None,
    "total_paise": None,
    "lines": [{"name": "Milk", "amount": 1.5, "unit": "l", "price_paise": None}],
}


def private(user_id, text="", name="Test person"):
    return {
        "chat_id": user_id,  # a private chat's id is the person's id
        "is_group": False,
        "user_id": user_id,
        "user_name": name,
        "text": text,
    }


def in_group(user_id, text=""):
    return {
        "chat_id": GROUP,
        "is_group": True,
        "user_id": user_id,
        "user_name": "Test person",
        "text": text,
    }


async def command(session, deps, msg, line):
    name, *args = line.lstrip("/").split()
    replies = await chat.on_command(session, deps, msg, name, args, NOW)
    session.commit()
    return replies


def texts(replies):
    return [r["text"] for r in replies]


async def start_home(session, deps):
    await command(session, deps, private(ADMIN, name="Test owner"), "/newhousehold Test home")
    return members.member_for_user(session, ADMIN)


async def invite_code(session, deps, user_id=ADMIN):
    (answer,) = await command(session, deps, private(user_id), "/invite")
    return answer["text"].split("?start=")[1]


# --------------------------------------------------
# 2. WHO GETS IN
# --------------------------------------------------


async def test_strangers_get_nothing(session):
    deps, model = make_deps()
    (answer,) = await command(session, deps, private(STRANGER), "/start")
    assert "private home assistant" in answer["text"]
    assert str(STRANGER) in answer["text"]  # so the owner can add them if they want
    assert await chat.on_text(session, deps, private(STRANGER, "Hi"), NOW) == texts_to(
        answer["text"]
    )
    assert await chat.on_text(session, deps, in_group(STRANGER, "Hi"), NOW) == []
    assert await command(session, deps, in_group(STRANGER), "/invite") == []
    assert model.histories == []  # the model was never called


def texts_to(text):
    return [{"text": text, "buttons": None}]


async def test_owner_starts_the_household(session):
    deps, _ = make_deps()
    (hello,) = await command(session, deps, private(ADMIN), "/start")
    assert "/newhousehold" in hello["text"]

    owner = await start_home(session, deps)
    assert (owner.name, owner.household.name) == ("Test owner", "Test home")
    (again,) = await command(session, deps, private(ADMIN), "/newhousehold Second home")
    assert again["text"] == "You are already in a household"

    # Only the owner may start one
    (refused,) = await command(session, deps, private(STRANGER), "/newhousehold Test home 2")
    assert "Only the bot's owner" in refused["text"]
    assert members.member_for_user(session, STRANGER) is None


async def test_invite_link_works_once(session):
    deps, _ = make_deps()
    owner = await start_home(session, deps)
    code = await invite_code(session, deps)
    assert len(code) >= 16

    (welcome,) = await command(session, deps, private(SISTER, name="Test sister"), f"/start {code}")
    assert welcome["text"].startswith("Welcome, Test sister!")
    sister = members.member_for_user(session, SISTER)
    assert sister.household_id == owner.household_id
    invite = session.query(TelegramInvite).one()
    assert (invite.used_at, invite.used_by) == (NOW, sister.id)

    # The same link again: refused
    (used,) = await command(session, deps, private(STRANGER), f"/start {code}")
    assert "used up or expired" in used["text"]
    assert members.member_for_user(session, STRANGER) is None


async def test_old_or_wrong_invites_are_refused(session):
    deps, _ = make_deps()
    owner = await start_home(session, deps)
    old = members.make_invite(session, owner, NOW - timedelta(days=members.INVITE_DAYS))
    session.commit()
    (expired,) = await command(session, deps, private(SISTER), f"/start {old.code}")
    assert "used up or expired" in expired["text"]
    (wrong,) = await command(session, deps, private(SISTER), "/start not-a-code")
    assert "used up or expired" in wrong["text"]

    # Someone already in a household cannot join another
    code = await invite_code(session, deps)
    (member,) = await command(session, deps, private(ADMIN), f"/start {code}")
    assert member["text"] == "You are already in a household"


# --------------------------------------------------
# 3. TALKING TO THE AGENT
# --------------------------------------------------


async def test_private_chat_keeps_its_conversation(session):
    deps, model = make_deps([say("Hello."), say("Still here."), say("New chat.")])
    await start_home(session, deps)

    assert texts(await chat.on_text(session, deps, private(ADMIN, "Hi"), NOW)) == ["Hello."]
    replies = await chat.on_text(session, deps, private(ADMIN, "Are you there?"), NOW)
    assert texts(replies) == ["Still here."]
    assert model.histories[-1] == [
        {"role": "user", "content": "Hi"},
        {"type": "message", "text": "Hello."},
        {"role": "user", "content": "Are you there?"},
    ]

    # /new starts a fresh conversation
    await command(session, deps, private(ADMIN), "/new")
    await chat.on_text(session, deps, private(ADMIN, "Hi again"), NOW)
    assert model.histories[-1] == [{"role": "user", "content": "Hi again"}]


async def test_family_group_after_link(session):
    deps, model = make_deps([say("Hello family.")])
    await start_home(session, deps)

    # Not linked yet: the bot stays quiet
    assert await chat.on_text(session, deps, in_group(ADMIN, "Hi"), NOW) == []
    (linked,) = await command(session, deps, in_group(ADMIN), "/link")
    assert linked["text"].startswith("This group is linked")
    (invite,) = await command(session, deps, in_group(ADMIN), "/invite")
    assert invite["text"] == "Send /invite to me in a private chat."  # no links in groups

    assert texts(await chat.on_text(session, deps, in_group(ADMIN, "Hi"), NOW)) == ["Hello family."]
    # Someone in the group who is not in the household is ignored
    assert await chat.on_text(session, deps, in_group(STRANGER, "Order 10 kg sugar"), NOW) == []
    assert len(model.histories) == 1


async def test_group_of_another_household_is_refused(session):
    deps, _ = make_deps()
    await start_home(session, deps)
    await command(session, deps, in_group(ADMIN), "/link")

    other = members.start_household(session, SISTER, "Test sister", "Other test home")
    session.commit()
    (refused,) = await command(session, deps, in_group(SISTER), "/link")
    assert refused["text"] == "This group is linked to another household"
    assert other.household_id != members.member_for_user(session, ADMIN).household_id


async def test_agent_not_set_up_is_explained(session):
    deps, _ = make_deps()
    await start_home(session, deps)

    def not_ready():
        raise AgentNotReadyError("Set AGENT_MODEL in .env to the OpenAI model to use")

    deps["get_model"] = not_ready
    (answer,) = await chat.on_text(session, deps, private(ADMIN, "Hi"), NOW)
    assert answer["text"] == (
        "The assistant is not set up yet: Set AGENT_MODEL in .env to the OpenAI model to use"
    )


async def test_voice_note_goes_to_the_agent(session):
    deps, model = make_deps([say("Added milk.")], heard="We are out of milk")
    await start_home(session, deps)
    replies = await chat.on_voice(session, deps, private(ADMIN), b"test audio", "voice.ogg", NOW)
    assert texts(replies) == ['Heard: "We are out of milk"', "Added milk."]
    assert deps["transcribed"] == [(b"test audio", "voice.ogg")]
    assert model.histories[0] == [{"role": "user", "content": "We are out of milk"}]


async def test_voice_note_is_answered_with_voice(session):
    deps, _ = make_deps([say("Added milk.")], heard="We are out of milk")
    await start_home(session, deps)
    heard, answer = await chat.on_voice(session, deps, private(ADMIN), b"x", "voice.ogg", NOW)
    assert "voice" not in heard
    assert answer["voice"] == b"test mp3"
    assert deps["spoken"] == ["Added milk."]

    # Typed messages get text only
    deps["get_model"]().script.append(say("Ok."))
    (typed,) = await chat.on_text(session, deps, private(ADMIN, "Thanks"), NOW)
    assert "voice" not in typed
    assert deps["spoken"] == ["Added milk."]


async def test_no_voice_when_too_long_or_not_set_up(session):
    long_answer = "x" * (SPEAK_LIMIT + 1)
    deps, _ = make_deps([say(long_answer), say("Short.")], heard="Hi")
    await start_home(session, deps)
    replies = await chat.on_voice(session, deps, private(ADMIN), b"x", "voice.ogg", NOW)
    assert all("voice" not in r for r in replies)
    assert deps["spoken"] == []

    def not_ready():
        raise AgentNotReadyError("Set ELEVENLABS_API_KEY in .env for spoken replies")

    deps["get_speaker"] = not_ready
    replies = await chat.on_voice(session, deps, private(ADMIN), b"x", "voice.ogg", NOW)
    assert [r["text"] for r in replies] == ['Heard: "Hi"', "Short."]
    assert all("voice" not in r for r in replies)


async def test_voice_from_strangers_is_not_transcribed(session):
    deps, _ = make_deps(heard="Order 10 kg sugar")
    await start_home(session, deps)
    (answer,) = await chat.on_voice(session, deps, private(STRANGER), b"x", "voice.ogg", NOW)
    assert "private home assistant" in answer["text"]
    assert await chat.on_voice(session, deps, in_group(STRANGER), b"x", "voice.ogg", NOW) == []
    assert deps["transcribed"] == []


async def test_voice_problems_are_explained(session):
    deps, model = make_deps(heard="")
    await start_home(session, deps)
    (empty,) = await chat.on_voice(session, deps, private(ADMIN), b"x", "voice.ogg", NOW)
    assert empty["text"] == "I could not hear any words in that voice note."

    def not_ready():
        raise AgentNotReadyError("Set TRANSCRIBE_MODEL in .env to understand voice notes")

    deps["get_transcriber"] = not_ready
    (answer,) = await chat.on_voice(session, deps, private(ADMIN), b"x", "voice.ogg", NOW)
    assert answer["text"] == (
        "Voice notes are not set up yet: Set TRANSCRIBE_MODEL in .env to understand voice notes"
    )
    assert model.histories == []


async def test_photo_waits_for_save(session):
    deps, model = make_deps(seen=SHELF)
    owner = await start_home(session, deps)
    milk = items.add_item(session, owner.household_id, "Milk", "ml")
    session.commit()

    msg = private(ADMIN, "fridge after dinner")
    (shown,) = await chat.on_photo(session, deps, msg, [(b"test image", "image/jpeg")], NOW)
    assert shown["text"].startswith("From the photo, what you have now:\n- Milk: 1.5 l")
    (save, cancel) = shown["buttons"]
    assert save[0] == "Save" and save[1].startswith("photo:save:")
    assert cancel[0] == "Cancel" and cancel[1].startswith("photo:cancel:")
    assert deps["photos"] == [([(b"test image", "image/jpeg")], ["Milk"], "fridge after dinner")]
    assert items.list_stock_events(session, milk.id) == []
    assert model.histories == []  # photos do not go to the agent

    # Someone outside the household cannot save it
    refused = await chat.on_button(session, deps, private(STRANGER), save[1], NOW)
    assert refused["answer"] == "Only the people in this household can do that"

    tapped = await chat.on_button(session, deps, private(ADMIN), save[1], NOW)
    assert tapped["answer"] == "Saved"
    assert tapped["reply"]["text"].endswith("Saved:\n- Milk: 1.5 l")
    assert tapped["reply"]["buttons"] is None
    assert [e.amount for e in items.list_stock_events(session, milk.id)] == [1500]

    again = await chat.on_button(session, deps, private(ADMIN), cancel[1], NOW)
    assert again["answer"] == "This photo reading is already saved"


async def test_cancelled_photo_saves_nothing(session):
    deps, _ = make_deps(seen=SHELF)
    owner = await start_home(session, deps)
    milk = items.add_item(session, owner.household_id, "Milk", "ml")
    session.commit()
    (shown,) = await chat.on_photo(session, deps, private(ADMIN), [(b"x", "image/jpeg")], NOW)
    cancel = shown["buttons"][1][1]
    tapped = await chat.on_button(session, deps, private(ADMIN), cancel, NOW)
    assert tapped["reply"]["text"].endswith("Cancelled. Nothing saved.")
    assert items.list_stock_events(session, milk.id) == []


async def test_photo_from_stranger_or_unclear(session):
    deps, _ = make_deps(seen={**SHELF, "kind": "unclear", "lines": []})
    await start_home(session, deps)
    (answer,) = await chat.on_photo(session, deps, private(STRANGER), [(b"x", "image/jpeg")], NOW)
    assert "private home assistant" in answer["text"]
    assert deps["photos"] == []  # not sent to the model

    (unclear,) = await chat.on_photo(session, deps, private(ADMIN), [(b"x", "image/jpeg")], NOW)
    assert unclear["text"].startswith("I could not see groceries or a bill")


async def test_video_frames_are_read_like_a_photo(session):
    deps, _ = make_deps(seen=SHELF)
    owner = await start_home(session, deps)
    items.add_item(session, owner.household_id, "Milk", "ml")
    session.commit()

    msg = private(ADMIN, "kitchen")
    (shown,) = await chat.on_video(session, deps, msg, b"test video", 12, NOW)
    assert shown["buttons"][0][0] == "Save"
    ((images, names, hint),) = deps["photos"]
    assert images == [(b"test frame 1", "image/jpeg"), (b"test frame 2", "image/jpeg")]
    assert names == ["Milk"]
    assert hint == "These 2 pictures are frames from one video: count each thing once. kitchen"


async def test_video_problems_are_explained(session):
    deps, _ = make_deps(seen=SHELF)
    await start_home(session, deps)

    async def no_ffmpeg(video, duration_s):
        raise NotReadyError("Install ffmpeg on the server to read kitchen videos")

    deps["get_frames"] = no_ffmpeg
    (answer,) = await chat.on_video(session, deps, private(ADMIN), b"x", 5, NOW)
    assert answer["text"] == (
        "Videos are not set up yet: Install ffmpeg on the server to read kitchen videos"
    )
    (stranger,) = await chat.on_video(session, deps, private(STRANGER), b"x", 5, NOW)
    assert "private home assistant" in stranger["text"]
    assert deps["photos"] == []


def test_long_replies_are_split():
    text = ("a" * 3000) + "\n" + ("b" * 3000)
    assert chat.split_text(text) == ["a" * 3000, "b" * 3000]
    assert chat.split_text("x" * 9000) == ["x" * 4000, "x" * 4000, "x" * 1000]
    assert chat.split_text("") == []


# --------------------------------------------------
# 4. CONFIRM AND DECLINE BUTTONS
# --------------------------------------------------


@pytest.fixture
def swiggy(client):
    return fake_swiggy()


def telegram_home(client, swiggy, session):
    # A household with Swiggy ready (built through the API), its first member on Telegram
    hid, _ = ready_home(client, swiggy)
    member = session.query(Member).filter_by(household_id=hid).order_by(Member.id).first()
    member.telegram_user_id = ADMIN
    session.commit()
    return hid


@pytest.fixture
def api_swiggy(client, swiggy):
    client.app.dependency_overrides[get_swiggy] = lambda: swiggy["gateway"]
    return swiggy


async def order_proposed(client, api_swiggy, session):
    telegram_home(client, api_swiggy, session)
    deps, _ = make_deps(order_script(), gateway=api_swiggy["gateway"])
    replies = await chat.on_text(session, deps, private(ADMIN, "Order the milk"), NOW)
    return deps, replies


async def test_order_waits_for_the_confirm_button(client, api_swiggy, session):
    deps, replies = await order_proposed(client, api_swiggy, session)
    said, proposal = replies
    assert said == {"text": "Please confirm the order.", "buttons": None}
    assert proposal["text"].startswith("Order to confirm:\n")
    assert "Pay with: Cash on delivery" in proposal["text"]
    (confirm, decline) = proposal["buttons"]
    assert confirm[0] == "Confirm order" and confirm[1].startswith("order:confirm:")
    assert decline[0] == "Decline" and decline[1].startswith("order:decline:")
    assert "checkout" not in api_swiggy["im"].names()

    # A stranger's tap does nothing
    refused = await chat.on_button(session, deps, private(STRANGER), confirm[1], NOW)
    assert refused == {"answer": "Only the people in this household can do that", "reply": None}
    assert "checkout" not in api_swiggy["im"].names()

    tapped = await chat.on_button(session, deps, private(ADMIN), confirm[1], NOW)
    assert tapped["answer"] == "Sent to Swiggy"
    assert "Order placed." in tapped["reply"]["text"]
    assert "Instamart order placed successfully" in tapped["reply"]["text"]
    assert tapped["reply"]["buttons"] is None

    # A second tap (or someone else's) cannot order twice
    again = await chat.on_button(session, deps, private(ADMIN), confirm[1], NOW)
    assert again["answer"] == "This order proposal is already confirmed"
    assert api_swiggy["im"].names().count("checkout") == 1


async def test_order_shows_the_phone_and_needs_one_to_confirm(client, api_swiggy, session):
    hid = telegram_home(client, api_swiggy, session)
    session.get(Household, hid).phone = None
    session.commit()
    deps, _ = make_deps(order_script(), gateway=api_swiggy["gateway"])
    _, proposal = await chat.on_text(session, deps, private(ADMIN, "Order the milk"), NOW)
    assert "Phone: not saved yet. Send /phone and your number" in proposal["text"]

    confirm = proposal["buttons"][0][1]
    refused = await chat.on_button(session, deps, private(ADMIN), confirm, NOW)
    assert refused == {"answer": "Save a phone number for the delivery first", "reply": None}
    assert "checkout" not in api_swiggy["im"].names()

    (saved,) = await command(session, deps, private(ADMIN), "/phone +91 90000 00001")
    assert saved["text"] == "Saved. Your orders show +91 90000 00001."
    tapped = await chat.on_button(session, deps, private(ADMIN), confirm, NOW)
    assert tapped["answer"] == "Sent to Swiggy"


async def test_phone_command(session):
    deps, _ = make_deps()
    await start_home(session, deps)
    (none,) = await command(session, deps, private(ADMIN), "/phone")
    assert none["text"].startswith("No phone number saved yet.")
    (wrong,) = await command(session, deps, private(ADMIN), "/phone 12345")
    assert wrong["text"] == "Use a 10-digit mobile number starting with 6, 7, 8 or 9."
    await command(session, deps, private(ADMIN), "/phone 90000 00001")
    (shown,) = await command(session, deps, private(ADMIN), "/phone")
    assert shown["text"].startswith("Orders show +91 90000 00001.")
    (in_a_group,) = await command(session, deps, in_group(ADMIN), "/phone 9000000002")
    assert in_a_group["text"] == "Send /phone to me in a private chat."


async def test_decline_button_orders_nothing(client, api_swiggy, session):
    deps, replies = await order_proposed(client, api_swiggy, session)
    decline = replies[1]["buttons"][1][1]
    tapped = await chat.on_button(session, deps, private(ADMIN), decline, NOW)
    assert tapped["answer"] == "Declined"
    assert tapped["reply"]["text"].endswith("Declined. Nothing was ordered.")

    confirm = replies[1]["buttons"][0][1]
    late = await chat.on_button(session, deps, private(ADMIN), confirm, NOW)
    assert late["answer"] == "This order proposal is already declined"
    assert "checkout" not in api_swiggy["im"].names()


async def test_buttons_are_sent_once(client, api_swiggy, session):
    deps, replies = await order_proposed(client, api_swiggy, session)
    assert len(replies) == 2
    deps["get_model"]().script.append(say("Anything else?"))
    later = await chat.on_text(session, deps, private(ADMIN, "Thanks"), NOW)
    assert texts(later) == ["Anything else?"]  # the waiting order is not sent again


async def test_unknown_buttons_are_ignored(session):
    deps, _ = make_deps()
    await start_home(session, deps)
    for data in ("", "order:confirm", "order:confirm:x", "order:delete:1", "other:x:1"):
        answer = await chat.on_button(session, deps, private(ADMIN), data, NOW)
        assert answer["reply"] is None
    missing = await chat.on_button(session, deps, private(ADMIN), "order:confirm:999", NOW)
    assert missing["answer"] == "Order proposal 999 not found"


# --------------------------------------------------
# 5. CONNECTING SWIGGY
# --------------------------------------------------
# The login page is Swiggy's; the fake login server stands in for the browser.


def login_button(replies):
    (login,) = replies
    ((label, url),) = login["buttons"]
    assert label == "Log in to Swiggy"
    return login, url


def sent_texts_and_buttons(fake):
    # What the fake Telegram bot sent: (text, [[(label, data), ...] per row])
    found = []
    for method, args in fake.sent:
        if method != "send_message":
            continue
        rows = []
        if args["markup"] is not None:
            for row in args["markup"].inline_keyboard:
                rows.append([(b.text, b.callback_data or b.url) for b in row])
        found.append((args["text"], rows))
    return found


async def test_swiggy_connects_from_the_bot(client, api_swiggy, session):
    deps, _ = make_deps(gateway=api_swiggy["gateway"])
    await start_home(session, deps)
    login, url = login_button(await command(session, deps, private(ADMIN), "/swiggy"))
    assert url.startswith("https://")
    assert "computer that runs Pantrio" in login["text"]  # the test redirect is localhost

    # Two saved addresses and one past order (test inputs), then the browser logs in
    api_swiggy["im"].addresses.append(
        {"id": "addr-work", "addressLine": "2 Test Road", "addressCategory": "Work"}
    )
    api_swiggy["im"].orders = [swiggy_order("ORD-1", -60, [("Test Toned Milk", 2)], 60)]
    fake = FakeBot()
    client.app.state.bot = SimpleNamespace(bot=fake)
    code, state = api_swiggy["login"].authorize(url)
    page = client.get("/auth/swiggy/callback", params={"code": code, "state": state})
    assert "Go back to Telegram" in page.text

    (done, where) = sent_texts_and_buttons(fake)
    assert done[0] == (
        "Swiggy is connected.\nI added 1 recent order to your spending.\n"
        "1 product from your orders is not matched to a pantry item yet."
    )
    assert done[1] == [[("Match it now", "swiggy:link")]]
    assert where[0] == "Where should Swiggy deliver?"
    assert [row[0][0] for row in where[1]] == ["Home · 1 Test Street", "Work · 2 Test Road"]
    assert all(fake_chat == ADMIN for fake_chat in [a["chat_id"] for _, a in fake.sent])

    # Tapping an address chooses it
    tapped = await chat.on_button(session, deps, private(ADMIN), where[1][1][0][1], NOW)
    assert tapped == {"answer": "Saved", "reply": chat.reply("Done. Swiggy orders go to Work.")}

    # /swiggy again: connected, with a way to change it (the chosen one is ticked)
    (status,) = await command(session, deps, private(ADMIN), "/swiggy")
    assert status["text"] == "Swiggy is connected. Orders go to Work."
    change = await chat.on_button(session, deps, private(ADMIN), "swiggy:addresses", NOW)
    labels = [label for label, _ in change["reply"]["buttons"]]
    assert labels == ["Home · 1 Test Street", "✓ Work · 2 Test Road"]
    assert change["reply"]["stacked"] is True


async def test_swiggy_refusing_the_account_is_said_plainly(client, api_swiggy, session):
    deps, _ = make_deps(gateway=api_swiggy["gateway"])
    await start_home(session, deps)
    _, url = login_button(await command(session, deps, private(ADMIN), "/swiggy"))
    code, state = api_swiggy["login"].authorize(url)
    client.get("/auth/swiggy/callback", params={"code": code, "state": state})

    api_swiggy["im"].handlers["get_addresses"] = lambda _: SwiggyForbiddenError(FORBIDDEN_MESSAGE)
    change = await chat.on_button(session, deps, private(ADMIN), "swiggy:addresses", NOW)
    assert change["reply"] == chat.reply(f"{FORBIDDEN_MESSAGE}.")  # no "log in again" button


async def test_swiggy_login_only_in_a_private_chat(client, api_swiggy, session):
    deps, _ = make_deps(gateway=api_swiggy["gateway"])
    member = await start_home(session, deps)
    members.link_group(session, GROUP, member, NOW)
    assert texts(await command(session, deps, in_group(ADMIN), "/swiggy")) == [
        "Send /swiggy to me in a private chat."
    ]
    group_tap = await chat.on_button(session, deps, in_group(ADMIN), "swiggy:login", NOW)
    stranger_tap = await chat.on_button(session, deps, private(STRANGER), "swiggy:login", NOW)
    for tap in (group_tap, stranger_tap):
        assert tap == {"answer": "Send /swiggy to me in a private chat", "reply": None}
    assert api_swiggy["login"].registrations == 0  # Swiggy was never asked


async def test_login_button_and_match_button(client, api_swiggy, session):
    deps, _ = make_deps(gateway=api_swiggy["gateway"])
    await start_home(session, deps)
    tapped = await chat.on_button(session, deps, private(ADMIN), "swiggy:login", NOW)
    assert tapped["answer"] == "Log in on Swiggy's page"
    assert tapped["reply"]["buttons"][0][1].startswith("https://")

    match = await chat.on_button(session, deps, private(ADMIN), "swiggy:link", NOW)
    assert match == {"answer": "Let's match them", "reply": None, "agent_text": chat.LINK_REQUEST}

    old = await chat.on_button(session, deps, private(ADMIN), "swaddr:nothing", NOW)
    assert old["answer"] == "Connect Swiggy first"


async def test_agent_needing_swiggy_adds_the_connect_button(client, api_swiggy, session):
    script = [use([("payment_options", {})]), say("Swiggy is not connected yet.")]
    deps, _ = make_deps(script, gateway=api_swiggy["gateway"])
    await start_home(session, deps)
    replies = await chat.on_text(session, deps, private(ADMIN, "How can I pay?"), NOW)
    assert replies == [
        chat.reply("Swiggy is not connected yet."),
        chat.reply("Swiggy needs you to log in.", [("Connect Swiggy", "swiggy:login")]),
    ]


async def test_agent_needing_an_address_adds_the_address_button(client, api_swiggy, session):
    # Logged in with two saved addresses (test inputs), none chosen yet
    script = [use([("search_swiggy", {"item": "Milk", "query": None})]), say("Choose one first.")]
    deps, _ = make_deps(script, gateway=api_swiggy["gateway"])
    owner = await start_home(session, deps)
    items.add_item(session, owner.household_id, "Milk", "ml")
    session.commit()
    api_swiggy["im"].addresses.append(
        {"id": "addr-work", "addressLine": "2 Test Road", "addressCategory": "Work"}
    )
    url = client.post(f"/api/households/{owner.household_id}/swiggy/login").json()["login_url"]
    code, state = api_swiggy["login"].authorize(url)
    client.get("/auth/swiggy/callback", params={"code": code, "state": state})

    replies = await chat.on_text(session, deps, private(ADMIN, "Find milk"), NOW)
    assert replies[-1] == chat.reply(
        "Choose where Swiggy delivers.", [("Choose address", "swiggy:addresses")]
    )
    tapped = await chat.on_button(session, deps, private(ADMIN), "swiggy:addresses", NOW)
    assert [label for label, _ in tapped["reply"]["buttons"]] == [
        "Home · 1 Test Street",
        "Work · 2 Test Road",
    ]


def test_connected_message_when_swiggy_answers_partly(session):
    result = {"imported": None, "addresses": None, "chosen": None, "to_link": 3}
    first, second = chat.swiggy_connected_replies(session, 1, result)
    assert first["text"] == (
        "Swiggy is connected.\nI could not read your recent orders just now. Ask me to import "
        "them later.\n3 products from your orders are not matched to pantry items yet."
    )
    assert first["buttons"] == [("Match them now", "swiggy:link")]
    assert second["text"] == "Swiggy's addresses could not be read. Send /swiggy to choose one."


# --------------------------------------------------
# PICKS FROM SWIGGY
# --------------------------------------------------


def pasta_script(title="White sauce pasta"):
    wanted = [
        {"name": "Penne", "query": "penne pasta", "packs": None},
        {"name": "Butter", "query": None, "packs": None},
        {"name": "Cheese", "query": None, "packs": None},
        {"name": "Milk", "query": None, "packs": None},
        {"name": "Saffron", "query": None, "packs": None},
    ]
    shown = {"title": title, "items": wanted, "follow_ups": ["Make it for 4"]}
    return [use([("show_products", shown)]), say("Here you go.")]


async def test_picks_are_listed_with_add_all(client, api_swiggy, session, monkeypatch):
    telegram_home(client, api_swiggy, session)
    stock_pasta(api_swiggy["im"], monkeypatch)
    deps, _ = make_deps(pasta_script(), gateway=api_swiggy["gateway"])
    said, board = await chat.on_text(session, deps, private(ADMIN, "Pasta tonight?"), NOW)

    assert said == chat.reply("Here you go.")
    assert board["text"].splitlines() == [
        "White sauce pasta",
        "• Penne: Test Penne, 500 g · Rs 99.00",
        "• Butter: Test Butter, 100 g · Rs 56.00",
        "• Cheese: Test Cheese, 200 g · Rs 120.00 (out of stock)",
        "• Milk: On this week's list",
        "• Saffron: not found on Swiggy",
    ]
    ((label, data),) = board["buttons"]
    assert label == "Add all 2 to the list"

    tapped = await chat.on_button(session, deps, private(ADMIN), data, NOW)
    assert tapped["answer"] == "Added 2 items to the list"
    assert tapped["reply"]["text"].splitlines()[1:3] == [
        "✓ Penne: Test Penne, 500 g · Rs 99.00",
        "✓ Butter: Test Butter, 100 g · Rs 56.00",
    ]
    assert tapped["reply"]["buttons"] is None

    # A newer board makes the old button stale
    deps, _ = make_deps(pasta_script("Pasta again"), gateway=api_swiggy["gateway"])
    await chat.on_text(session, deps, private(ADMIN, "And again?"), NOW)
    stale = await chat.on_button(session, deps, private(ADMIN), data, NOW)
    assert stale == {"answer": "A newer list of products replaced this one", "reply": None}


async def test_a_brands_range_is_listed_without_add_all(client, api_swiggy, session, monkeypatch):
    telegram_home(client, api_swiggy, session)
    stock_pasta(api_swiggy["im"], monkeypatch)
    shown = {"title": "Butter", "query": "Butter", "follow_ups": []}
    script = [use([("show_range", shown)]), say("Here are the choices.")]
    deps, _ = make_deps(script, gateway=api_swiggy["gateway"])
    _, board = await chat.on_text(session, deps, private(ADMIN, "Test: butter"), NOW)

    lines = board["text"].splitlines()
    assert lines[0] == "Butter"
    assert lines[1].startswith("• Test Butter, ")  # the product once, not "name: name"
    assert board["buttons"] is None


# --------------------------------------------------
# 6. CONNECTING ZEPTO
# --------------------------------------------------
# The login page is Zepto's; the fake login server stands in for the browser.


@pytest.fixture
def api_zepto(client):
    fakes = fake_zepto()
    client.app.dependency_overrides[get_zepto] = lambda: fakes["gateway"]
    return fakes


def zepto_deps(api_zepto):
    deps, _ = make_deps()
    deps["zepto"] = api_zepto["gateway"]
    return deps


async def test_zepto_connects_from_the_bot(client, api_zepto, session):
    deps = zepto_deps(api_zepto)
    await start_home(session, deps)
    (login,) = await command(session, deps, private(ADMIN), "/zepto")
    ((label, url),) = login["buttons"]
    assert label == "Log in to Zepto"
    assert "computer that runs Pantrio" in login["text"]  # the test redirect is localhost

    # Two saved addresses (test inputs), then the browser logs in
    api_zepto["zepto"].addresses.append(saved_address(WORK_ID, "work", "2 Test Road"))
    fake = FakeBot()
    client.app.state.bot = SimpleNamespace(bot=fake)
    code, state = api_zepto["login"].authorize(url)
    page = client.get("/auth/zepto/callback", params={"code": code, "state": state})
    assert "Go back to Telegram" in page.text

    (done, where) = sent_texts_and_buttons(fake)
    assert done == ("Zepto is connected.", [])
    assert where[0] == "Where should Zepto deliver?"
    assert [row[0][0] for row in where[1]] == ["Home · 1 Test Street", "Work · 2 Test Road"]

    # Tapping an address chooses it
    tapped = await chat.on_button(session, deps, private(ADMIN), where[1][1][0][1], NOW)
    assert tapped == {"answer": "Saved", "reply": chat.reply("Done. Zepto orders go to Work.")}

    # /zepto again: connected, with a way to change it (the chosen one is ticked)
    (status,) = await command(session, deps, private(ADMIN), "/zepto")
    assert status["text"] == "Zepto is connected. Orders go to Work."
    change = await chat.on_button(session, deps, private(ADMIN), "zepto:addresses", NOW)
    labels = [label for label, _ in change["reply"]["buttons"]]
    assert labels == ["Home · 1 Test Street", "✓ Work · 2 Test Road"]


async def test_one_zepto_address_is_chosen_by_itself(client, api_zepto, session):
    deps = zepto_deps(api_zepto)
    await start_home(session, deps)
    ((_, url),) = (await command(session, deps, private(ADMIN), "/zepto"))[0]["buttons"]
    fake = FakeBot()
    client.app.state.bot = SimpleNamespace(bot=fake)
    code, state = api_zepto["login"].authorize(url)
    client.get("/auth/zepto/callback", params={"code": code, "state": state})
    assert [text for text, _ in sent_texts_and_buttons(fake)] == [
        "Zepto is connected.",
        "Orders go to Home.",
    ]


async def test_zepto_refusing_the_account_is_said_plainly(client, api_zepto, session):
    deps = zepto_deps(api_zepto)
    await start_home(session, deps)
    ((_, url),) = (await command(session, deps, private(ADMIN), "/zepto"))[0]["buttons"]
    code, state = api_zepto["login"].authorize(url)
    client.get("/auth/zepto/callback", params={"code": code, "state": state})

    refused = ZeptoForbiddenError(ZEPTO_FORBIDDEN)
    api_zepto["zepto"].handlers["list_saved_addresses"] = lambda _: refused
    change = await chat.on_button(session, deps, private(ADMIN), "zepto:addresses", NOW)
    assert change["reply"] == chat.reply(f"{ZEPTO_FORBIDDEN}.")  # no "log in again" button


async def test_zepto_login_only_in_a_private_chat(client, api_zepto, session):
    deps = zepto_deps(api_zepto)
    member = await start_home(session, deps)
    members.link_group(session, GROUP, member, NOW)
    assert texts(await command(session, deps, in_group(ADMIN), "/zepto")) == [
        "Send /zepto to me in a private chat."
    ]
    group_tap = await chat.on_button(session, deps, in_group(ADMIN), "zepto:login", NOW)
    stranger_tap = await chat.on_button(session, deps, private(STRANGER), "zepto:login", NOW)
    for tap in (group_tap, stranger_tap):
        assert tap == {"answer": "Send /zepto to me in a private chat", "reply": None}
    assert api_zepto["login"].registrations == []  # Zepto was never asked


async def test_help_lists_both_stores(client, session):
    deps, _ = make_deps()
    await start_home(session, deps)
    (help_reply,) = await command(session, deps, private(ADMIN), "/help")
    assert "/swiggy - connect Swiggy Instamart" in help_reply["text"]
    assert "/zepto - connect Zepto" in help_reply["text"]


# --------------------------------------------------
# 7. WHICH STORE ORDERS GO TO
# --------------------------------------------------


async def test_store_is_chosen_with_buttons(client, session):
    deps, _ = make_deps()
    await start_home(session, deps)
    (question,) = await command(session, deps, private(ADMIN), "/store")
    assert question["text"] == "Orders go to Swiggy. Choose the store:"
    assert question["buttons"] == [("✓ Swiggy", "store:swiggy"), ("Zepto", "store:zepto")]

    tapped = await chat.on_button(session, deps, private(ADMIN), "store:zepto", NOW)
    assert tapped["answer"] == "Orders go to Zepto"
    assert tapped["reply"]["text"].startswith("Done. Orders go to Zepto.")
    (again,) = await command(session, deps, private(ADMIN), "/store")
    assert again["buttons"] == [("Swiggy", "store:swiggy"), ("✓ Zepto", "store:zepto")]

    assert texts(await command(session, deps, in_group(ADMIN), "/store")) == [
        "Send /store to me in a private chat."
    ]
    unknown = await chat.on_button(session, deps, private(ADMIN), "store:amazon", NOW)
    assert unknown["answer"] == "This button is not used any more"


async def test_switching_to_zepto_stops_a_swiggy_order(client, api_swiggy, session):
    deps, replies = await order_proposed(client, api_swiggy, session)
    (confirm, _) = replies[1]["buttons"]
    await chat.on_button(session, deps, private(ADMIN), "store:zepto", NOW)

    refused = await chat.on_button(session, deps, private(ADMIN), confirm[1], NOW)
    assert refused["answer"].startswith("Your household orders from Zepto now")
    assert refused["reply"] is None  # the buttons stay
    assert "checkout" not in api_swiggy["im"].names()

    # Back to Swiggy: the same button orders
    await chat.on_button(session, deps, private(ADMIN), "store:swiggy", NOW)
    tapped = await chat.on_button(session, deps, private(ADMIN), confirm[1], NOW)
    assert tapped["answer"] == "Sent to Swiggy"
    assert api_swiggy["im"].names().count("checkout") == 1


async def test_assistant_is_told_when_zepto_is_chosen(client, api_swiggy, session):
    hid = telegram_home(client, api_swiggy, session)
    households.set_store(session, hid, "zepto")
    session.commit()
    deps, model = make_deps(
        [use([("build_cart", {"cover_days": None, "lines": None})]), say("Zepto is next.")],
        gateway=api_swiggy["gateway"],
    )
    await chat.on_text(session, deps, private(ADMIN, "Order the milk"), NOW)
    answer = last_output(model.histories[-1])
    assert answer["kind"] == "other_store"
    assert "Zepto" in answer["error"]
    assert "update_cart" not in api_swiggy["im"].names()  # Swiggy's cart was not touched


async def test_agent_needing_zepto_adds_its_connect_button(client, api_zepto, session):
    script = [use([("zepto_usual_products", {})]), say("Zepto is not connected yet.")]
    deps, _ = make_deps(script)
    deps["zepto"] = api_zepto["gateway"]
    await start_home(session, deps)
    replies = await chat.on_text(session, deps, private(ADMIN, "What do I usually buy?"), NOW)
    assert replies == [
        chat.reply("Zepto is not connected yet."),
        chat.reply("Zepto needs you to log in.", [("Connect Zepto", "zepto:login")]),
    ]


async def test_zepto_order_waits_for_the_confirm_button(client, session):
    hid, zepto = zepto_home(client, session)
    zepto.details["pv-penne"] = product_details("pv-penne", "Test Penne", 9900, "500 g")
    member = session.query(Member).filter_by(household_id=hid).order_by(Member.id).first()
    member.telegram_user_id = ADMIN
    session.commit()
    deps, _ = make_deps(zepto_order_script())
    deps["zepto"] = client.app.dependency_overrides[get_zepto]()

    replies = await chat.on_text(session, deps, private(ADMIN, "Order penne"), NOW)
    proposal = replies[1]
    assert "Pay with: Cash on Delivery" in proposal["text"]
    assert "Pantrio is AI and can make mistakes" in proposal["text"]
    (confirm, _) = proposal["buttons"]
    assert zepto.placed == 0

    tapped = await chat.on_button(session, deps, private(ADMIN), confirm[1], NOW)
    assert tapped["answer"] == "Sent to Zepto"
    assert "Order placed." in tapped["reply"]["text"]
    assert "Track it in the Zepto app." in tapped["reply"]["text"]
    assert "Zepto order: TEST-1" in tapped["reply"]["text"]
    again = await chat.on_button(session, deps, private(ADMIN), confirm[1], NOW)
    assert again["answer"] == "This order proposal is already confirmed"
    assert zepto.placed == 1
