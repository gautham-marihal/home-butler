import base64
import hashlib
import hmac
import json
import secrets
from datetime import timedelta
from urllib.parse import parse_qsl

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, update

from home_butler.bot import members
from home_butler.core.errors import NotFoundError
from home_butler.db.models import WebLogin

# Who is using the web app. Two ways in, both through Telegram, no passwords:
# - Inside Telegram (Mini App): Telegram signs the page's initData with the bot token;
#   we check the signature (HMAC-SHA256, key derived with "WebAppData").
# - In a browser: the page gets a one-time code, the person opens the bot with it and taps
#   "Log in"; the page then swaps the approved code for a session.
# A session is a Fernet token holding the Telegram user id. Its key is derived from the bot
# token, so a new bot token logs everyone out. Every request looks the member up again, so
# someone removed from the household loses access at once.

SESSION_DAYS = 7
INIT_DATA_MAX_AGE = timedelta(days=1)  # older Mini App data is refused
LOGIN_MINUTES = 5


class AuthError(Exception):
    # Not signed in, or the sign-in data is not genuine
    pass


# --------------------------------------------------
# 1. MINI APP SIGN-IN (Telegram's initData)
# --------------------------------------------------


def check_init_data(init_data, bot_token, now):
    # Returns the Telegram user id when initData is genuine and fresh
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True, strict_parsing=True)
    except ValueError as exc:
        raise AuthError("Telegram's sign-in data could not be read") from exc

    data = dict(pairs)
    given = data.pop("hash", "")
    check_string = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not given or not hmac.compare_digest(expected, given):
        raise AuthError("Telegram's sign-in data is not genuine")

    try:
        signed_at = int(data["auth_date"])
        user_id = int(json.loads(data["user"])["id"])
    except (KeyError, ValueError, TypeError) as exc:
        raise AuthError("Telegram's sign-in data is incomplete") from exc
    if now.timestamp() - signed_at > INIT_DATA_MAX_AGE.total_seconds():
        raise AuthError("Telegram's sign-in data is too old; reopen the app")
    return user_id


# --------------------------------------------------
# 2. SESSIONS
# --------------------------------------------------


def session_cipher(bot_token):
    key = hmac.new(b"home-butler web session", bot_token.encode(), hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def make_session(bot_token, user_id):
    payload = json.dumps({"user_id": user_id}).encode()
    return session_cipher(bot_token).encrypt(payload).decode()


def read_session(bot_token, token):
    # The Telegram user id in a session token, or AuthError
    try:
        payload = session_cipher(bot_token).decrypt(token.encode(), ttl=SESSION_DAYS * 24 * 3600)
        return int(json.loads(payload)["user_id"])
    except (InvalidToken, ValueError, KeyError, TypeError) as exc:
        raise AuthError("Please sign in again") from exc


def member_for_session(session, bot_token, token):
    member = members.member_for_user(session, read_session(bot_token, token))
    if member is None:
        raise AuthError("You are not in a household any more")
    return member


# --------------------------------------------------
# 3. BROWSER SIGN-IN THROUGH THE BOT
# --------------------------------------------------
# start_login -> the page shows t.me/<bot>?start=login_<code>
# approve_login -> the person taps "Log in" in the bot (members only)
# finish_login -> the page swaps the approved code for a session, once


def code_hash(code):
    return hashlib.sha256(code.encode()).hexdigest()


def start_login(session, now):
    # Old codes are cleared out so the table stays small
    session.execute(delete(WebLogin).where(WebLogin.expires_at < now))
    code = secrets.token_urlsafe(16)
    row = WebLogin(
        code_hash=code_hash(code),
        created_at=now,
        expires_at=now + timedelta(minutes=LOGIN_MINUTES),
    )
    session.add(row)
    session.flush()
    return code, row.expires_at


def approve_login(session, code, user_id, now):
    if members.member_for_user(session, user_id) is None:
        raise NotFoundError("Only people in a household can log in")
    approved = session.scalar(
        update(WebLogin)
        .where(
            WebLogin.code_hash == code_hash(code),
            WebLogin.approved_by.is_(None),
            WebLogin.expires_at > now,
        )
        .values(approved_by=user_id, approved_at=now)
        .returning(WebLogin.id)
        .execution_options(synchronize_session=False)
    )
    if approved is None:
        raise NotFoundError("This login link is used up or expired; start again on the page")


def finish_login(session, code, now):
    # The approving person's Telegram user id once approved (only once), None while waiting
    user_id = session.scalar(
        update(WebLogin)
        .where(
            WebLogin.code_hash == code_hash(code),
            WebLogin.approved_by.is_not(None),
            WebLogin.used_at.is_(None),
            WebLogin.expires_at > now,
        )
        .values(used_at=now)
        .returning(WebLogin.approved_by)
        .execution_options(synchronize_session=False)
    )
    return user_id
