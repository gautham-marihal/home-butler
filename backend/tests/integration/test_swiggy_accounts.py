from datetime import timedelta

import anyio
import httpx2
import pytest
from sqlalchemy import select, text

from home_butler.core.errors import NotFoundError, NotReadyError
from home_butler.db.models import SwiggyAccount
from home_butler.swiggy import accounts
from home_butler.swiggy.crypto import decrypt, get_fernet
from home_butler.swiggy.tools import SwiggyAuthError
from tests.conftest import NOW
from tests.integration.helpers import make_household
from tests.swiggy_fakes import FakeInstamart, FakeLoginServer, make_gateway

# Swiggy login storage: tokens encrypted, refreshed in time, rotated (fakes as test inputs)

pytestmark = pytest.mark.anyio


async def connect(session, login):
    gateway = make_gateway(login, FakeInstamart())
    hid = make_household(session, 1)
    url = await accounts.start_login(session, gateway, hid, now=NOW)
    code, state = login.authorize(url)
    await accounts.finish_login(session, gateway, state=state, code=code, now=NOW)
    return hid, gateway


# --------------------------------------------------
# 1. STORED TOKENS
# --------------------------------------------------


async def test_tokens_are_stored_encrypted(session):
    login = FakeLoginServer()
    hid, gateway = await connect(session, login)
    stored = session.execute(text("SELECT access_token, refresh_token FROM swiggy_account")).one()
    assert stored.refresh_token.startswith("gAAAA")  # Fernet tokens, not the plain values
    assert stored.access_token.startswith("gAAAA")
    assert "refresh-1" not in stored.refresh_token

    tokens = accounts.new_tokens(session, gateway, hid, NOW)
    assert (await accounts.current_token(tokens)).count(".") == 2  # the real token comes back

    account = session.scalar(select(SwiggyAccount))
    assert account is not None and account.user_hash and "user-1" not in account.user_hash


async def test_refreshes_near_expiry_and_keeps_the_new_refresh_token(session):
    login = FakeLoginServer()
    hid, gateway = await connect(session, login)
    later = NOW + timedelta(days=5) - timedelta(seconds=30)  # under a minute left
    tokens = accounts.new_tokens(session, gateway, hid, later)
    await accounts.current_token(tokens)
    assert login.issued == 2

    account = accounts.get_account(session, hid)
    assert decrypt(gateway.encryption_key, account.refresh_token or "") == "refresh-2"
    assert account.refreshed_at == later

    await accounts.renew_token(tokens)  # the rotated token works; the first one no longer would
    assert login.issued == 3


async def test_refresh_refused_means_log_in_again(session):
    login = FakeLoginServer()
    hid, gateway = await connect(session, login)
    login.fail_refresh = True
    with pytest.raises(SwiggyAuthError, match="log in again"):
        await accounts.renew_token(accounts.new_tokens(session, gateway, hid, NOW))


# --------------------------------------------------
# 2. LOGIN ATTEMPTS
# --------------------------------------------------


async def test_expired_login_attempt_is_refused(session):
    login = FakeLoginServer()
    gateway = make_gateway(login, FakeInstamart())
    hid = make_household(session, 1)
    url = await accounts.start_login(session, gateway, hid, now=NOW)
    code, state = login.authorize(url)
    with pytest.raises(NotFoundError):
        await accounts.finish_login(
            session, gateway, state=state, code=code, now=NOW + timedelta(minutes=11)
        )


async def test_another_swiggy_account_starts_fresh(session):
    login = FakeLoginServer()
    hid, gateway = await connect(session, login)
    accounts.set_address(session, hid, address_id="addr-home", label="Home")
    login.user_id = "user-2"
    url = await accounts.start_login(session, gateway, hid, now=NOW)
    code, state = login.authorize(url)
    account = await accounts.finish_login(session, gateway, state=state, code=code, now=NOW)
    assert account.address_id is None  # the old account's address does not carry over


async def test_settings_must_be_present(session):
    login = FakeLoginServer()
    gateway = make_gateway(login, FakeInstamart())
    hid = make_household(session, 1)

    gateway.encryption_key = None
    with pytest.raises(NotReadyError, match="TOKEN_ENCRYPTION_KEY"):
        await accounts.start_login(session, gateway, hid, now=NOW)

    gateway.redirect_uri = None
    with pytest.raises(NotReadyError, match="SWIGGY_OAUTH_REDIRECT_URI"):
        await accounts.start_login(session, gateway, hid, now=NOW)

    with pytest.raises(NotReadyError, match="not a valid Fernet key"):
        get_fernet("short")

    good_key = make_gateway(login, FakeInstamart()).encryption_key
    with pytest.raises(NotReadyError, match="cannot be read"):
        decrypt(good_key, "gAAAAbad")


# --------------------------------------------------
# 3. RENEWALS AT THE SAME TIME
# --------------------------------------------------


async def test_parallel_renewals_refresh_once(session_factory):
    # Swiggy's refresh tokens work once: two requests renewing together must share one
    login = FakeLoginServer()
    with session_factory() as session:
        hid, gateway = await connect(session, login)
        session.commit()

    async def slow(request):
        await anyio.sleep(0.01)  # the network: the other request runs meanwhile
        return login.handle(request)

    gateway.http_factory = lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(slow))
    later = NOW + timedelta(days=5, seconds=-30)
    tokens = []

    async def use():
        with session_factory() as session:
            found = await accounts.current_token(accounts.new_tokens(session, gateway, hid, later))
            tokens.append(found)

    async with anyio.create_task_group() as requests:
        requests.start_soon(use)
        requests.start_soon(use)

    assert login.issued == 2  # one renewal
    assert tokens[0] == tokens[1]
