import hashlib
import logging
from datetime import timedelta
from functools import partial

import httpx2
from sqlalchemy import delete, select

from home_butler.core.errors import NotFoundError, NotReadyError
from home_butler.db.models import SwiggyAccount, SwiggyLogin, SwiggyOAuthClient
from home_butler.households.service import get_household
from home_butler.swiggy import oauth
from home_butler.swiggy.crypto import decrypt, encrypt, get_fernet
from home_butler.swiggy.tools import Instamart, SwiggyAuthError

log = logging.getLogger("home_butler.swiggy")

LOGIN_TIMEOUT = timedelta(minutes=10)  # phone + OTP on Swiggy's page
REFRESH_MARGIN = timedelta(seconds=60)  # Swiggy: refresh when 60 s or less remain


class SwiggyNotConnectedError(NotReadyError):
    # The household has not logged in to Swiggy yet (or logged out)
    pass


class SwiggyNoAddressError(NotReadyError):
    # Logged in, but the delivery address is not chosen yet
    pass


# --------------------------------------------------
# 1. FIND THE HOUSEHOLD'S SWIGGY ACCOUNT
# --------------------------------------------------


def find_account(session, household_id):
    return session.scalar(select(SwiggyAccount).where(SwiggyAccount.household_id == household_id))


def get_account(session, household_id):
    get_household(session, household_id)
    account = find_account(session, household_id)
    if account is None:
        raise SwiggyNotConnectedError("Connect Swiggy first")
    return account


def set_address(session, household_id, address_id, label):
    account = get_account(session, household_id)
    account.address_id = address_id
    account.address_label = label
    session.flush()
    return account


def require_address(account):
    if not account.address_id:
        raise SwiggyNoAddressError("Choose the Swiggy delivery address first")
    return account.address_id


# --------------------------------------------------
# 2. LOG IN (PHONE + OTP ON SWIGGY'S PAGE)
# --------------------------------------------------


async def start_login(session, gateway, household_id, now, telegram_chat_id=None):
    # The Swiggy page where the household logs in with phone and OTP.
    # telegram_chat_id: the chat to tell when the login finishes (None from the web app).
    get_household(session, household_id)
    redirect_uri = gateway.require_redirect_uri()
    get_fernet(gateway.encryption_key)  # check the key before going to Swiggy
    session.execute(delete(SwiggyLogin).where(SwiggyLogin.created_at < now - LOGIN_TIMEOUT))

    async with gateway.http_factory() as http:
        server = await gateway.auth_server(http)
        client = session.scalar(
            select(SwiggyOAuthClient).where(SwiggyOAuthClient.redirect_uri == redirect_uri)
        )
        if client is None:
            client_id = await oauth.register_client(http, server, redirect_uri)
            client = SwiggyOAuthClient(redirect_uri=redirect_uri, client_id=client_id)
            session.add(client)

    verifier, challenge = oauth.pkce_pair()
    state = oauth.new_state()
    session.add(
        SwiggyLogin(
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
    login = session.scalar(select(SwiggyLogin).where(SwiggyLogin.state == state))
    if login is None:
        return None
    return login.telegram_chat_id


async def finish_login(session, gateway, state, code, now):
    # Swiggy sent the browser back with a code: swap it for tokens and keep them
    login = session.scalar(select(SwiggyLogin).where(SwiggyLogin.state == state))
    if login is None or login.created_at < now - LOGIN_TIMEOUT:
        raise NotFoundError("This Swiggy login has expired or was already used; start again")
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

    # Only a hash of Swiggy's user id is kept
    user_hash = None
    user_id = oauth.token_subject(tokens["access_token"])
    if user_id:
        user_hash = hashlib.sha256(user_id.encode()).hexdigest()

    account = find_account(session, login.household_id)
    other_user = (
        account is not None and user_hash and account.user_hash and account.user_hash != user_hash
    )
    if account is None or other_user:
        if account is not None:  # a different Swiggy account: its address does not apply
            session.delete(account)
            session.flush()
        account = SwiggyAccount(household_id=login.household_id, connected_at=now)
        session.add(account)

    account.client_id = login.client_id
    account.user_hash = user_hash
    store_tokens(account, tokens, gateway.encryption_key)
    session.flush()
    log.info("Swiggy connected for household %s", login.household_id)
    return account


def store_tokens(account, tokens, key):
    account.access_token = encrypt(key, tokens["access_token"])
    if tokens["refresh_token"] is not None:  # it rotates: keep only the newest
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
    # A new access token: from another request that just renewed it, or from Swiggy.
    # Swiggy's refresh tokens work once, so renewals are one at a time per household,
    # and the new tokens are committed at once: a request that fails later must not lose them.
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
            raise SwiggyAuthError("The Swiggy login has expired; log in again")

        async with gateway.http_factory() as http:
            server = await gateway.auth_server(http)
            try:
                new = await oauth.refresh(
                    http, server, refresh_token=decrypt(key, account.refresh_token), now=now
                )
            except oauth.OAuthError as exc:
                raise SwiggyAuthError("The Swiggy login has expired; log in again") from exc

        store_tokens(account, new, key)
        account.refreshed_at = now
        session.commit()
        tokens["seen"] = account.access_token
        return new["access_token"]


def instamart(session, gateway, household_id, now):
    # A Swiggy connection for this household: "async with instamart(...) as im:"
    get_account(session, household_id)
    tokens = new_tokens(session, gateway, household_id, now)
    return Instamart(gateway.opener, partial(current_token, tokens), partial(renew_token, tokens))


# --------------------------------------------------
# 4. LOG OUT
# --------------------------------------------------


async def disconnect(session, gateway, household_id, now):
    # Log out on Swiggy's side when we still can, then forget the login here
    account = get_account(session, household_id)
    if account.expires_at > now:
        try:
            async with gateway.http_factory() as http:
                server = await gateway.auth_server(http)
                token = decrypt(gateway.encryption_key, account.access_token)
                await oauth.logout(http, server, access_token=token)
        except (oauth.OAuthError, NotReadyError, httpx2.HTTPError) as exc:
            log.warning("Swiggy logout did not go through: %s", exc)
    session.delete(account)
    session.flush()
