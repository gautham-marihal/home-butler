import logging

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonDefault,
    MenuButtonWebApp,
    MessageEntity,
    WebAppInfo,
)
from telegram.constants import ChatType
from telegram.error import TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

from home_butler.bot import chat
from home_butler.core.clock import utc_now
from home_butler.inputs.voice import MAX_BYTES

# The Telegram side of the bot: turns Telegram updates into the plain dicts chat.py uses,
# and sends its replies back. Long polling, started and stopped with the web app.
# Everything is sent through context.bot, so tests can pass a fake bot.

log = logging.getLogger("home_butler.bot")

COMMANDS = [
    "start",
    "newhousehold",
    "invite",
    "link",
    "swiggy",
    "zepto",
    "store",
    "phone",
    "new",
    "help",
]


# --------------------------------------------------
# 1. BUILD AND RUN THE BOT
# --------------------------------------------------


def build_bot(token, deps):
    # deps: see chat.py; "sessions" is the sessionmaker, "bot_username" is filled at start
    app = Application.builder().token(token).concurrent_updates(True).build()
    app.bot_data["deps"] = deps
    app.add_handler(CommandHandler(COMMANDS, on_command))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(MessageHandler(filters.VOICE | filters.AUDIO, on_voice))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, on_photo))
    app.add_handler(MessageHandler(filters.VIDEO | filters.VIDEO_NOTE, on_video))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_error_handler(on_error)
    return app


async def start_bot(app, public_url=None):
    await app.initialize()
    app.bot_data["deps"]["bot_username"] = app.bot.username
    await set_menu_button(app.bot, public_url)
    await app.start()
    await app.updater.start_polling()
    log.info("Telegram bot @%s is polling", app.bot.username)


async def set_menu_button(bot, public_url):
    # "Open Pantrio" opens the web app inside Telegram; without PUBLIC_URL the button goes
    # back to the normal command list (an old tunnel address would not work any more)
    if public_url:
        url = public_url.rstrip("/") + "/app/"
        button = MenuButtonWebApp(text="Open Pantrio", web_app=WebAppInfo(url=url))
    else:
        button = MenuButtonDefault()
    try:
        await bot.set_chat_menu_button(menu_button=button)
    except TelegramError as exc:
        log.warning("Could not set the menu button: %s", exc)


async def stop_bot(app):
    await app.updater.stop()
    await app.stop()
    await app.shutdown()


# --------------------------------------------------
# 2. UPDATES IN, REPLIES OUT
# --------------------------------------------------


def message_in(update, text):
    user = update.effective_user
    return {
        "chat_id": update.effective_chat.id,
        "is_group": update.effective_chat.type in (ChatType.GROUP, ChatType.SUPERGROUP),
        "user_id": user.id,
        "user_name": user.full_name or user.username or "Someone",
        "text": text,
    }


def keyboard(buttons, stacked=False):
    # One row of buttons, or one button per row (stacked). https:// data opens a link.
    if not buttons:
        return None
    made = []
    for label, data in buttons:
        if data.startswith("https://"):
            made.append(InlineKeyboardButton(label, url=data))
        else:
            made.append(InlineKeyboardButton(label, callback_data=data))
    if stacked:
        return InlineKeyboardMarkup([[button] for button in made])
    return InlineKeyboardMarkup([made])


def markup(r):
    return keyboard(r["buttons"], r.get("stacked", False))


async def send_replies(context, chat_id, replies):
    # context is anything with .bot: a handler's context, or the Application itself
    for r in replies:
        if r.get("voice"):
            await context.bot.send_voice(chat_id, voice=r["voice"])
        await context.bot.send_message(chat_id, r["text"], reply_markup=markup(r))


async def tell_chat(app, chat_id, replies):
    # A message the bot starts itself (e.g. after a Swiggy login); failures are only logged
    try:
        await send_replies(app, chat_id, replies)
    except TelegramError as exc:
        log.warning("Could not send to the chat: %s", type(exc).__name__)


async def run_with_session(context, handler, *args):
    # One database session per update, committed when the handler finishes
    deps = context.bot_data["deps"]
    with deps["sessions"]() as session:
        try:
            result = await handler(session, deps, *args, utc_now())
            session.commit()
        except BaseException:
            session.rollback()
            raise
    return result


# --------------------------------------------------
# 3. HANDLERS
# --------------------------------------------------


async def on_command(update, context):
    message = update.effective_message
    if message is None or update.effective_user is None:
        return
    command = message.text.split()[0][1:].split("@")[0].lower()
    msg = message_in(update, message.text)
    replies = await run_with_session(context, chat.on_command, msg, command, context.args or [])
    await send_replies(context, msg["chat_id"], replies)


async def on_text(update, context):
    message = update.effective_message
    if message is None or update.effective_user is None or not message.text:
        return
    msg = message_in(update, message.text)

    if msg["is_group"]:
        # In a group, answer only when spoken to: a mention, or a reply to the bot
        text = addressed_text(message, context.bot)
        if not text:
            return
        msg["text"] = text

    await context.bot.send_chat_action(msg["chat_id"], "typing")
    replies = await run_with_session(context, chat.on_text, msg)
    await send_replies(context, msg["chat_id"], replies)


async def on_voice(update, context):
    message = update.effective_message
    if message is None or update.effective_user is None:
        return
    msg = message_in(update, "")

    # A voice note cannot mention the bot, so in a group it must be a reply to the bot
    if msg["is_group"] and not replies_to_bot(message, context.bot):
        return

    audio = message.voice or message.audio
    if audio.file_size and audio.file_size > MAX_BYTES:
        await context.bot.send_message(msg["chat_id"], "That voice note is too long.")
        return

    await context.bot.send_chat_action(msg["chat_id"], "typing")
    file = await context.bot.get_file(audio.file_id)
    data = bytes(await file.download_as_bytearray())
    filename = audio_filename(audio)
    replies = await run_with_session(context, chat.on_voice, msg, data, filename)
    await send_replies(context, msg["chat_id"], replies)


def audio_filename(audio):
    # The name tells OpenAI the format; Telegram voice notes are Ogg Opus
    name = getattr(audio, "file_name", None)
    if name:
        return name
    if audio.mime_type == "audio/mpeg":
        return "voice.mp3"
    return "voice.ogg"


def replies_to_bot(message, bot):
    reply_to = message.reply_to_message
    if reply_to is None or reply_to.from_user is None:
        return False
    return reply_to.from_user.id == bot.id


def addressed_text(message, bot, caption=False):
    # The words for the bot (without the @mention), or None if the message is not for it.
    # caption=True reads a photo's caption instead of the text.
    if caption:
        text = message.caption or ""
        found = message.parse_caption_entities([MessageEntity.MENTION])
    else:
        text = message.text or ""
        found = message.parse_entities([MessageEntity.MENTION])

    if replies_to_bot(message, bot):
        return text

    mention = f"@{bot.username}".lower()
    for value in found.values():
        if value.lower() == mention:
            return text.replace(value, "", 1).strip()
    return None


async def on_photo(update, context):
    message = update.effective_message
    if message is None or update.effective_user is None:
        return
    msg = message_in(update, message.caption or "")

    # In a group: a reply to the bot, or a caption that mentions it
    if msg["is_group"]:
        hint = addressed_text(message, context.bot, caption=True)
        if hint is None:
            return
        msg["text"] = hint

    if message.photo:
        picture = message.photo[-1]  # the largest size Telegram made
        mime = "image/jpeg"
    else:
        picture = message.document
        mime = picture.mime_type or "image/jpeg"
    if picture.file_size and picture.file_size > MAX_BYTES:
        await context.bot.send_message(msg["chat_id"], "That photo is too big.")
        return

    await context.bot.send_chat_action(msg["chat_id"], "typing")
    file = await context.bot.get_file(picture.file_id)
    data = bytes(await file.download_as_bytearray())
    replies = await run_with_session(context, chat.on_photo, msg, [(data, mime)])
    await send_replies(context, msg["chat_id"], replies)


async def on_video(update, context):
    message = update.effective_message
    if message is None or update.effective_user is None:
        return
    msg = message_in(update, message.caption or "")

    if msg["is_group"]:
        hint = addressed_text(message, context.bot, caption=True)
        if hint is None:
            return
        msg["text"] = hint

    video = message.video or message.video_note
    if video.file_size and video.file_size > MAX_BYTES:
        await context.bot.send_message(msg["chat_id"], "That video is too big; keep it short.")
        return

    await context.bot.send_chat_action(msg["chat_id"], "typing")
    file = await context.bot.get_file(video.file_id)
    data = bytes(await file.download_as_bytearray())
    duration = video.duration  # seconds (newer versions of the library give a timedelta)
    if hasattr(duration, "total_seconds"):
        duration = duration.total_seconds()
    replies = await run_with_session(context, chat.on_video, msg, data, duration)
    await send_replies(context, msg["chat_id"], replies)


async def on_button(update, context):
    query = update.callback_query
    if query is None or query.message is None:
        return
    msg = message_in(update, "")
    result = await run_with_session(context, chat.on_button, msg, query.data or "")

    await context.bot.answer_callback_query(query.id, text=result["answer"])
    if result["reply"] is not None:
        await context.bot.edit_message_text(
            result["reply"]["text"],
            chat_id=msg["chat_id"],
            message_id=query.message.message_id,
            reply_markup=markup(result["reply"]),
        )

    # A button that hands over to the agent: answered first, as the agent can take a while
    if result.get("agent_text"):
        await context.bot.send_chat_action(msg["chat_id"], "typing")
        replies = await run_with_session(context, chat.on_agent_request, msg, result["agent_text"])
        await send_replies(context, msg["chat_id"], replies)


async def on_error(update, context):
    # The error and where it happened are logged, not the update people sent
    log.error("Telegram update failed: %s", type(context.error).__name__, exc_info=context.error)
    chat_obj = getattr(update, "effective_chat", None)
    if chat_obj is None:
        return
    try:
        await context.bot.send_message(chat_obj.id, "Sorry, something went wrong. Try again.")
    except Exception:
        log.warning("Could not tell the chat about the error")
