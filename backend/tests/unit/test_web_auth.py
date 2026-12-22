import hashlib
import hmac
import json
import time
from datetime import timedelta
from urllib.parse import urlencode

import pytest

from home_butler.web import auth
from tests.conftest import NOW

# The web app's sign-in checks (web/auth.py) without the database.
# Bot tokens, user ids and names are test inputs.

TOKEN = "123456:test-bot-token"
OTHER_TOKEN = "654321:another-test-token"
USER = 1001  # test Telegram user id


def signed_init_data(token, user_id, signed_at, **extra):
    # initData signed the way Telegram signs it for a Mini App
    fields = {
        "auth_date": str(int(signed_at.timestamp())),
        "query_id": "test-query",
        "user": json.dumps({"id": user_id, "first_name": "Test"}),
        **extra,
    }
    check_string = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


# --------------------------------------------------
# 1. MINI APP SIGN-IN
# --------------------------------------------------


def test_genuine_init_data_gives_the_user():
    data = signed_init_data(TOKEN, USER, NOW - timedelta(minutes=5))
    assert auth.check_init_data(data, TOKEN, NOW) == USER


def test_init_data_signed_by_another_bot_is_refused():
    data = signed_init_data(OTHER_TOKEN, USER, NOW)
    with pytest.raises(auth.AuthError, match="not genuine"):
        auth.check_init_data(data, TOKEN, NOW)


def test_changed_init_data_is_refused():
    data = signed_init_data(TOKEN, USER, NOW)
    changed = data.replace(f"%22id%22%3A+{USER}", "%22id%22%3A+1002")
    assert changed != data
    with pytest.raises(auth.AuthError, match="not genuine"):
        auth.check_init_data(changed, TOKEN, NOW)


def test_old_init_data_is_refused():
    data = signed_init_data(TOKEN, USER, NOW - auth.INIT_DATA_MAX_AGE - timedelta(seconds=1))
    with pytest.raises(auth.AuthError, match="too old"):
        auth.check_init_data(data, TOKEN, NOW)


def test_broken_init_data_is_refused():
    for data in ("", "no-equals-sign", "hash=abc", "user=x&auth_date=1"):
        with pytest.raises(auth.AuthError):
            auth.check_init_data(data, TOKEN, NOW)


# --------------------------------------------------
# 2. SESSIONS
# --------------------------------------------------


def test_session_round_trip():
    token = auth.make_session(TOKEN, USER)
    assert auth.read_session(TOKEN, token) == USER


def test_session_from_another_bot_token_is_refused():
    token = auth.make_session(OTHER_TOKEN, USER)
    with pytest.raises(auth.AuthError, match="sign in again"):
        auth.read_session(TOKEN, token)


def test_old_session_is_refused():
    payload = json.dumps({"user_id": USER}).encode()
    made_at = int(time.time()) - auth.SESSION_DAYS * 24 * 3600 - 60
    token = auth.session_cipher(TOKEN).encrypt_at_time(payload, made_at).decode()
    with pytest.raises(auth.AuthError, match="sign in again"):
        auth.read_session(TOKEN, token)


def test_garbage_session_is_refused():
    for token in ("", "not-a-token", "gAAAAA"):
        with pytest.raises(auth.AuthError):
            auth.read_session(TOKEN, token)
