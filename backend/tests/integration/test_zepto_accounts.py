from datetime import timedelta

import anyio
import httpx2
import pytest
from sqlalchemy import select, text

from home_butler.core.errors import NotFoundError, NotReadyError
from home_butler.db.models import ZeptoAccount, ZeptoOAuthClient
from home_butler.zepto import accounts, addresses
from home_butler.zepto.crypto import decrypt
from home_butler.zepto.tools import ZeptoAuthError
from tests.conftest import NOW
from tests.integration.helpers import make_household
from tests.zepto_fakes import (
    HOME_ID,
    WORK_ID,
    FakeLoginServer,
    FakeZepto,
    make_gateway,
    saved_address,
)

# Zepto login storage and the delivery address (fakes and their values are test inputs)

pytestmark = pytest.mark.anyio


async def connect(session, login, zepto=None):
    gateway = make_gateway(login, zepto or FakeZepto())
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
    stored = session.execute(text("SELECT access_token, refresh_token FROM zepto_account")).one()
    assert stored.access_token.startswith("gAAAA")  # Fernet tokens, not the plain values
    assert stored.refresh_token.startswith("gAAAA")

    tokens = accounts.new_tokens(session, gateway, hid, NOW)
    assert await accounts.current_token(tokens) == "access-1"

    account = session.scalar(select(ZeptoAccount))
    assert account is not None and len(account.device_id) == 36  # Zepto's cart key
    assert account.expires_at.replace(tzinfo=NOW.tzinfo) == NOW + timedelta(days=7)


async def test_client_is_registered_once(session):
    login = FakeLoginServer()
    hid, gateway = await connect(session, login)
    await accounts.start_login(session, gateway, hid, now=NOW)
    assert len(login.registrations) == 1
    assert session.scalar(select(ZeptoOAuthClient)).client_id == "client-1"


async def test_refreshes_near_expiry_and_keeps_the_new_refresh_token(session):
    login = FakeLoginServer()
    hid, gateway = await connect(session, login)
    later = NOW + timedelta(days=7) - timedelta(minutes=4)  # inside the 5-minute margin
    tokens = accounts.new_tokens(session, gateway, hid, later)
    assert await accounts.current_token(tokens) == "access-2"

    account = accounts.get_account(session, hid)
    assert decrypt(gateway.encryption_key, account.refresh_token or "") == "refresh-2"
    assert login.token_bodies[-1]["client_id"] == "client-1"


async def test_refresh_refused_means_log_in_again(session):
    login = FakeLoginServer()
    hid, gateway = await connect(session, login)
    login.fail_refresh = True
    later = NOW + timedelta(days=7)
    with pytest.raises(ZeptoAuthError, match="log in again"):
        await accounts.current_token(accounts.new_tokens(session, gateway, hid, later))


async def test_a_login_attempt_works_once_and_expires(session):
    login = FakeLoginServer()
    gateway = make_gateway(login, FakeZepto())
    hid = make_household(session, 1)
    url = await accounts.start_login(session, gateway, hid, now=NOW)
    code, state = login.authorize(url)
    late = NOW + accounts.LOGIN_TIMEOUT + timedelta(seconds=1)
    with pytest.raises(NotFoundError, match="expired"):
        await accounts.finish_login(session, gateway, state=state, code=code, now=late)


async def test_settings_must_be_present(session):
    login = FakeLoginServer()
    gateway = make_gateway(login, FakeZepto())
    hid = make_household(session, 1)

    gateway.encryption_key = None
    with pytest.raises(NotReadyError, match="TOKEN_ENCRYPTION_KEY"):
        await accounts.start_login(session, gateway, hid, now=NOW)

    gateway.redirect_uri = None
    with pytest.raises(NotReadyError, match="ZEPTO_OAUTH_REDIRECT_URI"):
        await accounts.start_login(session, gateway, hid, now=NOW)
    assert login.registrations == []  # Zepto was never asked


async def test_parallel_renewals_refresh_once(session_factory):
    # A rotated refresh token works once: two requests renewing together must share one
    login = FakeLoginServer()
    with session_factory() as session:
        hid, gateway = await connect(session, login)
        session.commit()

    async def slow(request):
        await anyio.sleep(0.01)  # the network: the other request runs meanwhile
        return login.handle(request)

    gateway.http_factory = lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(slow))
    later = NOW + timedelta(days=7, minutes=-1)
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


# --------------------------------------------------
# 2. DELIVERY ADDRESS
# --------------------------------------------------


async def test_one_address_is_chosen_by_itself(session):
    hid, gateway = await connect(session, FakeLoginServer())
    found = await addresses.list_addresses(session, gateway, hid, NOW)
    assert found["chosen_id"] == HOME_ID
    assert accounts.get_account(session, hid).address_label == "Home"


async def test_several_addresses_wait_for_a_choice(session):
    zepto = FakeZepto()
    zepto.addresses.append(saved_address(WORK_ID, "work", "2 Test Road"))
    hid, gateway = await connect(session, FakeLoginServer(), zepto)
    found = await addresses.list_addresses(session, gateway, hid, NOW)
    assert found["chosen_id"] is None
    assert [a["label"] for a in found["addresses"]] == ["Home", "Work"]

    with pytest.raises(NotFoundError):
        await addresses.choose_address(session, gateway, hid, "not-listed", NOW)
    account = await addresses.choose_address(session, gateway, hid, WORK_ID, NOW)
    assert (account.address_id, account.address_label) == (WORK_ID, "Work")


async def test_renamed_or_removed_addresses_are_followed(session):
    zepto = FakeZepto()
    hid, gateway = await connect(session, FakeLoginServer(), zepto)
    await addresses.list_addresses(session, gateway, hid, NOW)

    zepto.addresses[0]["label"] = "mom's place"  # renamed in the Zepto app
    await addresses.list_addresses(session, gateway, hid, NOW)
    assert accounts.get_account(session, hid).address_label == "Mom's place"

    zepto.addresses = [saved_address(WORK_ID, "work", "2 Test Road")]  # removed
    found = await addresses.list_addresses(session, gateway, hid, NOW)
    assert found["chosen_id"] == WORK_ID  # the only one left is chosen by itself


async def test_shopping_selects_the_address_first(session):
    zepto = FakeZepto()
    hid, gateway = await connect(session, FakeLoginServer(), zepto)
    with pytest.raises(accounts.ZeptoNoAddressError):
        async with accounts.shop(session, gateway, hid, NOW):
            pass

    await addresses.list_addresses(session, gateway, hid, NOW)
    async with accounts.shop(session, gateway, hid, NOW) as shop:
        assert zepto.store_address == HOME_ID
        await shop.call("get_user_details")
    assert zepto.names()[-2:] == ["select_saved_address", "get_user_details"]


# --------------------------------------------------
# 3. LOG OUT
# --------------------------------------------------


async def test_disconnect_revokes_and_forgets(session):
    login = FakeLoginServer()
    hid, gateway = await connect(session, login)
    await accounts.disconnect(session, gateway, hid, NOW)
    assert login.revoked == [{"token": "access-1", "client_id": "client-1"}]
    assert accounts.find_account(session, hid) is None


async def test_disconnect_after_expiry_only_forgets(session):
    login = FakeLoginServer()
    hid, gateway = await connect(session, login)
    await accounts.disconnect(session, gateway, hid, NOW + timedelta(days=8))
    assert login.revoked == []
    assert accounts.find_account(session, hid) is None
