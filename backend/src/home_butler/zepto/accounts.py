import logging
import uuid
from datetime import timedelta
from functools import partial

import httpx2
from sqlalchemy import delete, select

from home_butler.core.errors import NotFoundError, NotReadyError
from home_butler.db.models import ZeptoAccount, ZeptoLogin, ZeptoOAuthClient
from home_butler.households.service import get_household
from home_butler.zepto import oauth
from home_butler.zepto.crypto import decrypt, encrypt, get_fernet
from home_butler.zepto.tools import ZeptoAuthError, ZeptoConnection

log = logging.getLogger("home_butler.zepto")

LOGIN_TIMEOUT = timedelta(minutes=10)  # phone + OTP on Zepto's page
REFRESH_MARGIN = timedelta(minutes=5)  # renew a little before the login runs out


class ZeptoNotConnectedError(NotReadyError):
    # The household has not logged in to Zepto yet (or logged out)
    pass


class ZeptoNoAddressError(NotReadyError):
    # Logged in, but the delivery address is not chosen yet
    pass


# --------------------------------------------------
# 1. FIND THE HOUSEHOLD'S ZEPTO ACCOUNT
# --------------------------------------------------


def find_account(session, household_id):
    return session.scalar(select(ZeptoAccount).where(ZeptoAccount.household_id == household_id))


def get_account(session, household_id):
    get_household(session, household_id)
    account = find_account(session, household_id)
    if account is None:
        raise ZeptoNotConnectedError("Connect Zepto first")
    return account


def set_address(session, household_id, address_id, label):
    account = get_account(session, household_id)
    account.address_id = address_id
    account.address_label = label
    session.flush()
    return account


def require_address(account):
    if not account.address_id:
        raise ZeptoNoAddressError("Choose the Zepto delivery address first")
    return account.address_id


# --------------------------------------------------
# 2. LOG IN (PHONE + OTP ON ZEPTO'S PAGE)
# --------------------------------------------------


async def start_login(session, gateway, household_id, now, telegram_chat_id=None):
    # The Zepto page where the household logs in with phone and OTP.
    # telegram_chat_id: the chat to tell when the login finishes (None from the web app).
    get_household(session, household_id)
    redirect_uri = gateway.require_redirect_uri()
    get_fernet(gateway.encryption_key)  # check the key before going to Zepto
    session.execute(delete(ZeptoLogin).where(ZeptoLogin.created_at < now - LOGIN_TIMEOUT))

    async with gateway.http_factory() as http:
        server = await gateway.auth_server(http)
        client = session.scalar(
            select(ZeptoOAuthClient).where(ZeptoOAuthClient.redirect_uri == redirect_uri)
        )
        if client is None:
            client_id = await oauth.register_client(http, server, redirect_uri)
            client = ZeptoOAuthClient(redirect_uri=redirect_uri, client_id=client_id)
            session.add(client)

    verifier, challenge = oauth.pkce_pair()
    state = oauth.new_state()
    session.add(
        ZeptoLogin(
            household_id=household_id,
            state=state,
            code_verifier=encrypt(gateway.encryption_key, verifier),
            client_id=client.client_id,
            redirect_uri=redirect_uri,
            created_at=now,
            telegram_chat_id=telegram_chat_id,
        )
    )
    session.flush()
    return oauth.authorization_url(
        server,
        client_id=client.client_id,
        redirect_uri=redirect_uri,
        challenge=challenge,
        state=state,
    )


def login_chat_id(session, state):
    # The Telegram chat a login was started from, if any (read before finish_login uses it up)
    login = session.scalar(select(ZeptoLogin).where(ZeptoLogin.state == state))
    if login is None:
        return None
    return login.telegram_chat_id


async def finish_login(session, gateway, state, code, now):
    # Zepto sent the browser back with a code: swap it for tokens and keep them
    login = session.scalar(select(ZeptoLogin).where(ZeptoLogin.state == state))
    if login is None or login.created_at < now - LOGIN_TIMEOUT:
        raise NotFoundError("This Zepto login has expired or was already used; start again")
    session.delete(login)  # one use only
    verifier = decrypt(gateway.encryption_key, login.code_verifier)

    async with gateway.http_factory() as http:
        server = await gateway.auth_server(http)
        tokens = await oauth.exchange_code(
            http,
            server,
            code=code,
            verifier=verifier,
            client_id=login.client_id,
            redirect_uri=login.redirect_uri,
            now=now,
        )

    account = find_account(session, login.household_id)
    if account is None:
        # deviceId: Zepto's cart key for this household's carts (a random id, nothing personal)
        account = ZeptoAccount(
            household_id=login.household_id, connected_at=now, device_id=str(uuid.uuid4())
        )
        session.add(account)

    account.client_id = login.client_id
    store_tokens(account, tokens, gateway.encryption_key)
    session.flush()
    log.info("Zepto connected for household %s", login.household_id)
    return account


def store_tokens(account, tokens, key):
    account.access_token = encrypt(key, tokens["access_token"])
    if tokens["refresh_token"] is not None:  # it may rotate: keep only the newest
        account.refresh_token = encrypt(key, tokens["refresh_token"])
    account.expires_at = tokens["expires_at"]


# --------------------------------------------------
# 3. ACCESS TOKENS, RENEWED WHEN NEEDED
# --------------------------------------------------


def new_tokens(session, gateway, household_id, now):
    # "seen" is the stored (encrypted) token the last one we handed out came from
    return {
        "session": session,
        "gateway": gateway,
        "household_id": household_id,
        "now": now,
        "seen": None,
    }


async def current_token(tokens):
    # A valid access token, renewed first when it is about to expire
    account = get_account(tokens["session"], tokens["household_id"])
    tokens["seen"] = account.access_token
    if account.expires_at - tokens["now"] <= REFRESH_MARGIN:
        return await renew_token(tokens)
    return decrypt(tokens["gateway"].encryption_key, account.access_token)


async def renew_token(tokens):
    # A new access token: from another request that just renewed it, or from Zepto.
    # Renewals are one at a time per household, and the new tokens are committed at once:
    # a request that fails later must not lose them.
    session = tokens["session"]
    gateway = tokens["gateway"]
    now = tokens["now"]
    key = gateway.encryption_key

    async with gateway.refresh_lock(tokens["household_id"]):
        account = get_account(session, tokens["household_id"])
        session.refresh(account)

        # Another request renewed it while we waited for the lock
        if (
            tokens["seen"] is not None
            and account.access_token != tokens["seen"]
            and account.expires_at - now > REFRESH_MARGIN
        ):
            tokens["seen"] = account.access_token
            return decrypt(key, account.access_token)

        if account.refresh_token is None:
            raise ZeptoAuthError("The Zepto login has expired; log in again")

        async with gateway.http_factory() as http:
            server = await gateway.auth_server(http)
            try:
                new = await oauth.refresh(
                    http,
                    server,
                    refresh_token=decrypt(key, account.refresh_token),
                    client_id=account.client_id,
                    now=now,
                )
            except oauth.OAuthError as exc:
                raise ZeptoAuthError("The Zepto login has expired; log in again") from exc

        store_tokens(account, new, key)
        account.refreshed_at = now
        session.commit()
        tokens["seen"] = account.access_token
        return new["access_token"]


def connection(session, gateway, household_id, now, on_open=None):
    # A Zepto connection for this household: "async with connection(...) as zepto:"
    get_account(session, household_id)
    tokens = new_tokens(session, gateway, household_id, now)
    return ZeptoConnection(
        gateway.opener,
        partial(current_token, tokens),
        partial(renew_token, tokens),
        on_open=on_open,
    )


def shop(session, gateway, household_id, now):
    # A connection with the household's address (and so its Zepto store) chosen on every
    # session it opens: Zepto keeps the store per session, and its tools need it for
    # search, cart and orders
    address_id = require_address(get_account(session, household_id))

    async def choose_store(zepto):
        await zepto.invoke("select_saved_address", {"addressId": address_id})

    return connection(session, gateway, household_id, now, on_open=choose_store)


# --------------------------------------------------
# 4. LOG OUT
# --------------------------------------------------


async def disconnect(session, gateway, household_id, now):
    # End the login on Zepto's side when we still can, then forget it here
    account = get_account(session, household_id)
    if account.expires_at > now:
        try:
            async with gateway.http_factory() as http:
                server = await gateway.auth_server(http)
                token = decrypt(gateway.encryption_key, account.access_token)
                await oauth.revoke(http, server, token=token, client_id=account.client_id)
        except (oauth.OAuthError, NotReadyError, httpx2.HTTPError) as exc:
            log.warning("Zepto logout did not go through: %s", exc)
    session.delete(account)
    session.flush()
