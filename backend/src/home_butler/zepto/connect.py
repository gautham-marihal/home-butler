import hashlib
import logging
from urllib.parse import urlsplit

from home_butler.core.errors import NotFoundError
from home_butler.zepto import accounts, addresses, history

# Connecting Zepto the easy way, for the bot and the web app: one login button, then the
# delivery address picked with buttons (one address is chosen by itself).

log = logging.getLogger("home_butler.zepto")

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
KEY_LENGTH = 16  # address keys fit in a Telegram button (64 bytes of data at most)


# --------------------------------------------------
# 1. STATUS
# --------------------------------------------------


def works_only_here(gateway):
    # A http://localhost return address: the login finishes only in a browser on the
    # computer that runs Pantrio
    host = urlsplit(gateway.redirect_uri or "").hostname or ""
    return host in LOCAL_HOSTS


def status(session, gateway, household_id):
    # login_expires_at changes with every new login, so a page can tell one has finished
    account = accounts.find_account(session, household_id)
    return {
        "connected": account is not None,
        "login_expires_at": account.expires_at if account else None,
        "address_label": account.address_label if account else None,
        "address_chosen": bool(account and account.address_id),
        "works_only_here": works_only_here(gateway),
        "orders_imported": history.imported_count(session, household_id),
    }


# --------------------------------------------------
# 2. RIGHT AFTER THE LOGIN
# --------------------------------------------------


async def after_login(session, gateway, household_id, now):
    # The saved addresses (one is chosen by itself). An extra: whatever goes wrong here is
    # logged and the login stays.
    result = {"addresses": None, "chosen": None}
    try:
        found = await addresses.list_addresses(session, gateway, household_id, now=now)
        session.commit()
        result["addresses"] = found["addresses"]
    except Exception as exc:
        session.rollback()
        log.warning("Zepto addresses not read after the login: %s", type(exc).__name__)

    account = accounts.find_account(session, household_id)
    if account is not None and account.address_id:
        result["chosen"] = account.address_label or "your saved address"
    return result


# --------------------------------------------------
# 3. ADDRESSES BY BUTTON
# --------------------------------------------------


def address_key(address_id):
    # A short stand-in for an address id, for button data
    return hashlib.sha256(address_id.encode()).hexdigest()[:KEY_LENGTH]


def address_text(address):
    # "Home · 1 Test Street"
    parts = [p for p in (address["label"], address["line"]) if p]
    return " · ".join(parts) or "Saved address"


async def choose_by_key(session, gateway, household_id, key, now):
    # The address whose key a button carried, checked against Zepto's list again
    for address in await addresses.fetch_addresses(session, gateway, household_id, now):
        if address_key(address["id"]) == key:
            return accounts.set_address(
                session, household_id, address_id=address["id"], label=address["label"]
            )
    raise NotFoundError("That address is no longer in your Zepto account; send /zepto again")
