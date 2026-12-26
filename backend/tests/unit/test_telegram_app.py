from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from telegram import Update
from telegram.error import TelegramError

from home_butler.api import app as app_module
from home_butler.bot import members, telegram_app
from home_butler.core.config import Settings, admin_ids
from tests.agent_fakes import FakeModel, say
from tests.conftest import NOW

# The Telegram side of the bot with real Telegram update objects and a fake bot that
# records what would be sent. Nothing reaches Telegram. Every id, name and text is test input.

ADMIN = 1001
STRANGER = 1003
GROUP = -5001
BOT_ID = 9001
BOT = "test_butler_bot"

pytestmark = pytest.mark.anyio


# --------------------------------------------------
# 1. FAKES
# --------------------------------------------------


class FakeBot:
    def __init__(self):
        self.id = BOT_ID
        self.username = BOT
        self.sent = []  # (method, arguments)

    async def send_message(self, chat_id, text, reply_markup=None):
        self.sent.append(
            ("send_message", {"chat_id": chat_id, "text": text, "markup": reply_markup})
        )

    async def send_voice(self, chat_id, voice):
        self.sent.append(("send_voice", {"chat_id": chat_id, "voice": voice}))

    async def send_chat_action(self, chat_id, action):
        self.sent.append(("send_chat_action", {"chat_id": chat_id, "action": action}))

    async def answer_callback_query(self, query_id, text=None):
        self.sent.append(("answer_callback_query", {"id": query_id, "text": text}))

    async def edit_message_text(self, text, chat_id, message_id, reply_markup=None):
        self.sent.append(
            ("edit_message_text", {"text": text, "message_id": message_id, "markup": reply_markup})
        )

    async def set_chat_menu_button(self, menu_button):
        self.sent.append(("set_chat_menu_button", {"button": menu_button}))

    async def get_file(self, file_id):
        self.sent.append(("get_file", {"file_id": file_id}))
        return FakeFile()

    def messages(self):
        return [args["text"] for method, args in self.sent if method == "send_message"]


class FakeFile:
    async def download_as_bytearray(self):
        return bytearray(b"test audio")


class FakeContext:
    def __init__(self, deps, args=None):
        self.bot = FakeBot()
        self.bot_data = {"deps": deps}
        self.args = args
        self.error = None


def make_deps(session_factory, script=(), heard=""):
    model = FakeModel(script)

    async def transcribe(audio, filename):
        return heard

    async def speak(text):
        return b"test mp3"

    async def frames(video, duration_s):
        return [b"test frame"]

    async def read(images, item_names, hint=""):
        return {
            "kind": "unclear",
            "store": None,
            "bought_on": None,
            "total_paise": None,
            "lines": [],
        }

    return {
        "get_model": lambda: model,
        "get_transcriber": lambda: transcribe,
        "get_speaker": lambda: speak,
        "get_photo_reader": lambda: read,
        "get_frames": frames,
        "gateway": None,
        "zepto": None,
        "locks": {},
        "admins": {ADMIN},
        "bot_username": BOT,
        "sessions": session_factory,
    }


def person(user_id):
    return {"id": user_id, "is_bot": False, "first_name": "Test", "last_name": "Person"}


def voice_update(chat_id=ADMIN, user_id=ADMIN, size=1000, reply_to=None):
    chat_type = "group" if chat_id < 0 else "private"
    message = {
        "message_id": 6,
        "date": 0,
        "chat": {"id": chat_id, "type": chat_type},
        "from": person(user_id),
        "voice": {
            "file_id": "test-file",
            "file_unique_id": "test-unique",
            "duration": 3,
            "mime_type": "audio/ogg",
            "file_size": size,
        },
    }
    if reply_to:
        message["reply_to_message"] = reply_to
    return Update.de_json({"update_id": 3, "message": message}, None)


def text_update(text, chat_id=ADMIN, user_id=ADMIN, entities=None, reply_to=None):
    chat_type = "group" if chat_id < 0 else "private"
    message = {
        "message_id": 5,
        "date": 0,
        "chat": {"id": chat_id, "type": chat_type},
        "from": person(user_id),
        "text": text,
    }
    if entities:
        message["entities"] = entities
    if reply_to:
        message["reply_to_message"] = reply_to
    return Update.de_json({"update_id": 1, "message": message}, None)


def owner_home(session_factory):
    with session_factory() as session:
        member = members.start_household(session, ADMIN, "Test owner", "Test home")
        members.link_group(session, GROUP, member, NOW)
        session.commit()


# --------------------------------------------------
# 2. WHEN THE BOT IS SPOKEN TO IN A GROUP
# --------------------------------------------------


def test_mention_or_reply_addresses_the_bot():
    bot = FakeBot()
    mention = [{"type": "mention", "offset": 0, "length": len(BOT) + 1}]
    update = text_update(f"@{BOT} how much milk is left?", GROUP, entities=mention)
    assert telegram_app.addressed_text(update.effective_message, bot) == "how much milk is left?"

    bot_message = {
        "message_id": 4,
        "date": 0,
        "chat": {"id": GROUP, "type": "group"},
        "from": {"id": BOT_ID, "is_bot": True, "first_name": "Butler"},
        "text": "Anything else?",
    }
    update = text_update("Add eggs", GROUP, reply_to=bot_message)
    assert telegram_app.addressed_text(update.effective_message, bot) == "Add eggs"

    other = [{"type": "mention", "offset": 0, "length": 10}]
    update = text_update("@other_bot hi", GROUP, entities=other)
    assert telegram_app.addressed_text(update.effective_message, bot) is None
    update = text_update("Dinner at 8?", GROUP)
    assert telegram_app.addressed_text(update.effective_message, bot) is None


async def test_group_message_reaches_the_agent_only_when_addressed(session_factory):
    owner_home(session_factory)
    context = FakeContext(make_deps(session_factory, [say("1 litre left.")]))

    await telegram_app.on_text(text_update("Dinner at 8?", GROUP), context)
    assert context.bot.sent == []

    mention = [{"type": "mention", "offset": 0, "length": len(BOT) + 1}]
    await telegram_app.on_text(text_update(f"@{BOT} milk?", GROUP, entities=mention), context)
    assert context.bot.messages() == ["1 litre left."]
    model = context.bot_data["deps"]["get_model"]()
    assert model.histories[0] == [{"role": "user", "content": "milk?"}]


# --------------------------------------------------
# 3. COMMANDS AND BUTTONS
# --------------------------------------------------


async def test_command_with_bot_name(session_factory):
    owner_home(session_factory)
    context = FakeContext(make_deps(session_factory), args=[])
    await telegram_app.on_command(text_update(f"/invite@{BOT}"), context)
    (link,) = context.bot.messages()
    assert f"https://t.me/{BOT}?start=" in link


async def test_stranger_is_told_their_id(session_factory):
    context = FakeContext(make_deps(session_factory), args=[])
    await telegram_app.on_command(text_update("/start", STRANGER, STRANGER), context)
    (answer,) = context.bot.messages()
    assert str(STRANGER) in answer


async def test_button_answers_and_edits_the_message(session_factory):
    owner_home(session_factory)
    context = FakeContext(make_deps(session_factory))
    data = {
        "update_id": 2,
        "callback_query": {
            "id": "q1",
            "from": person(ADMIN),
            "chat_instance": "test",
            "data": "order:confirm:999",
            "message": {
                "message_id": 7,
                "date": 0,
                "chat": {"id": ADMIN, "type": "private"},
                "text": "Order to confirm",
            },
        },
    }
    await telegram_app.on_button(Update.de_json(data, None), context)
    assert context.bot.sent == [
        ("answer_callback_query", {"id": "q1", "text": "Order proposal 999 not found"})
    ]


async def test_voice_note_is_downloaded_and_answered(session_factory):
    owner_home(session_factory)
    context = FakeContext(make_deps(session_factory, [say("Noted.")], heard="Out of milk"))
    await telegram_app.on_voice(voice_update(), context)
    assert ("get_file", {"file_id": "test-file"}) in context.bot.sent
    assert context.bot.messages() == ['Heard: "Out of milk"', "Noted."]
    assert ("send_voice", {"chat_id": ADMIN, "voice": b"test mp3"}) in context.bot.sent


async def test_group_voice_needs_a_reply_to_the_bot(session_factory):
    owner_home(session_factory)
    context = FakeContext(make_deps(session_factory, heard="Out of milk"))
    await telegram_app.on_voice(voice_update(GROUP), context)
    assert context.bot.sent == []


async def test_too_big_voice_note_is_not_downloaded(session_factory):
    owner_home(session_factory)
    context = FakeContext(make_deps(session_factory))
    await telegram_app.on_voice(voice_update(size=21 * 1024 * 1024), context)
    assert context.bot.sent[0][0] == "send_message"
    assert all(method != "get_file" for method, _ in context.bot.sent)


async def test_photo_with_a_caption_mention_in_a_group(session_factory):
    owner_home(session_factory)
    context = FakeContext(make_deps(session_factory))
    message = {
        "message_id": 8,
        "date": 0,
        "chat": {"id": GROUP, "type": "group"},
        "from": person(ADMIN),
        "photo": [
            {"file_id": "small", "file_unique_id": "s", "width": 90, "height": 90},
            {"file_id": "large", "file_unique_id": "l", "width": 1280, "height": 960},
        ],
        "caption": f"@{BOT} fridge",
        "caption_entities": [{"type": "mention", "offset": 0, "length": len(BOT) + 1}],
    }
    await telegram_app.on_photo(Update.de_json({"update_id": 4, "message": message}, None), context)
    assert ("get_file", {"file_id": "large"}) in context.bot.sent
    (answer,) = context.bot.messages()
    assert answer.startswith("I could not see groceries")

    # Without the mention, the bot stays out of it
    context = FakeContext(make_deps(session_factory))
    del message["caption_entities"]
    message["caption"] = "fridge"
    await telegram_app.on_photo(Update.de_json({"update_id": 5, "message": message}, None), context)
    assert context.bot.sent == []


async def test_video_is_downloaded_and_read(session_factory):
    owner_home(session_factory)
    context = FakeContext(make_deps(session_factory))
    message = {
        "message_id": 9,
        "date": 0,
        "chat": {"id": ADMIN, "type": "private"},
        "from": person(ADMIN),
        "video": {
            "file_id": "test-video",
            "file_unique_id": "v",
            "width": 640,
            "height": 360,
            "duration": 12,
            "file_size": 1000,
        },
    }
    await telegram_app.on_video(Update.de_json({"update_id": 6, "message": message}, None), context)
    assert ("get_file", {"file_id": "test-video"}) in context.bot.sent
    (answer,) = context.bot.messages()
    assert answer.startswith("I could not see groceries")


def test_buttons_become_a_keyboard():
    assert telegram_app.keyboard(None) is None
    markup = telegram_app.keyboard([("Confirm order", "order:confirm:1"), ("Decline", "x")])
    (row,) = markup.inline_keyboard
    assert [(b.text, b.callback_data) for b in row] == [
        ("Confirm order", "order:confirm:1"),
        ("Decline", "x"),
    ]


def test_link_buttons_and_stacked_rows():
    link = telegram_app.keyboard([("Log in to Swiggy", "https://login.test/authorize")])
    ((button,),) = link.inline_keyboard
    assert (button.url, button.callback_data) == ("https://login.test/authorize", None)

    stacked = telegram_app.keyboard([("Home", "swaddr:a"), ("Work", "swaddr:b")], stacked=True)
    assert [[b.text for b in row] for row in stacked.inline_keyboard] == [["Home"], ["Work"]]


async def test_match_button_hands_over_to_the_agent(session_factory):
    owner_home(session_factory)
    context = FakeContext(make_deps(session_factory, [say("Which item is Test Toned Milk?")]))
    data = {
        "update_id": 3,
        "callback_query": {
            "id": "q2",
            "from": person(ADMIN),
            "chat_instance": "test",
            "data": "swiggy:link",
            "message": {
                "message_id": 8,
                "date": 0,
                "chat": {"id": ADMIN, "type": "private"},
                "text": "Swiggy is connected.",
            },
        },
    }
    await telegram_app.on_button(Update.de_json(data, None), context)
    # The button is answered first, then the agent's words arrive as a new message
    assert context.bot.sent[0] == (
        "answer_callback_query",
        {"id": "q2", "text": "Let's match them"},
    )
    assert context.bot.messages() == ["Which item is Test Toned Milk?"]


async def test_message_to_a_chat_that_fails_is_only_logged():
    class BlockedBot:
        async def send_message(self, chat_id, text, reply_markup=None):
            raise TelegramError("test: bot was blocked")

    app = SimpleNamespace(bot=BlockedBot())
    await telegram_app.tell_chat(app, ADMIN, [{"text": "Swiggy is connected.", "buttons": None}])


# --------------------------------------------------
# 4. STARTING THE BOT
# --------------------------------------------------


def test_bot_is_built_with_its_handlers(session_factory):
    bot = telegram_app.build_bot("123456:TEST-TOKEN", make_deps(session_factory))
    assert len(bot.handlers[0]) == 6
    assert bot.bot_data["deps"]["admins"] == {ADMIN}


def test_app_runs_without_a_bot_token(monkeypatch):
    settings = Settings(_env_file=None, telegram_bot_token=None)
    monkeypatch.setattr(app_module, "get_settings", lambda: settings)
    with TestClient(app_module.create_app(with_bot=True)) as client:
        assert client.get("/health").status_code == 200


async def test_menu_button_opens_the_web_app():
    bot = FakeBot()
    await telegram_app.set_menu_button(bot, "https://test-tunnel.example/")
    ((method, args),) = bot.sent
    assert method == "set_chat_menu_button"
    assert args["button"].type == "web_app"
    assert args["button"].text == "Open Pantrio"
    assert args["button"].web_app.url == "https://test-tunnel.example/app/"

    # Without PUBLIC_URL the normal menu comes back
    bot = FakeBot()
    await telegram_app.set_menu_button(bot, None)
    assert bot.sent[0][1]["button"].type == "default"


async def test_menu_button_failure_does_not_stop_the_bot():
    class RefusingBot(FakeBot):
        async def set_chat_menu_button(self, menu_button):
            raise TelegramError("test refusal")

    await telegram_app.set_menu_button(RefusingBot(), "https://test-tunnel.example")


def test_admin_ids_from_settings():
    assert admin_ids(Settings(_env_file=None, telegram_admin_ids="")) == set()
    assert admin_ids(Settings(_env_file=None, telegram_admin_ids=" 11, 22 ,")) == {11, 22}
