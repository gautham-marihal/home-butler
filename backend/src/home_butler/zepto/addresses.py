from home_butler.core.errors import NotFoundError
from home_butler.zepto.accounts import connection, get_account, set_address

# Zepto's saved delivery addresses. Only the id and its label ("Home") are kept; the
# address text is shown so the household can choose, never stored. Addresses are added
# or edited in the Zepto app.

# --------------------------------------------------
# 1. READ ZEPTO'S LIST
# --------------------------------------------------


def address_from(raw):
    # One saved address as {"id", "label", "line"}, or None when it has no id.
    # Zepto sends {"id", "label": "home", "addressLine", "postalCode", ...}.
    address_id = raw.get("id")
    if not address_id:
        return None
    label = str(raw.get("label") or "").strip()
    return {
        "id": str(address_id),
        "label": label[:1].upper() + label[1:] if label else None,  # "home" -> "Home"
        "line": str(raw.get("addressLine") or ""),
    }


def addresses_in(data):
    # The list under "addresses" in Zepto's answer
    found = data.get("addresses") if isinstance(data, dict) else None
    addresses = []
    for raw in found if isinstance(found, list) else []:
        if isinstance(raw, dict):
            address = address_from(raw)
            if address is not None:
                addresses.append(address)
    return addresses


async def fetch_addresses(session, gateway, household_id, now):
    async with connection(session, gateway, household_id, now) as zepto:
        result = await zepto.call("list_saved_addresses", {})
    return addresses_in(result["data"])


# --------------------------------------------------
# 2. LIST AND CHOOSE
# --------------------------------------------------


async def list_addresses(session, gateway, household_id, now):
    # Saved Zepto addresses. With exactly one, it is chosen; a chosen address that is no
    # longer in Zepto's list (deleted, or another Zepto account) is forgotten.
    account = get_account(session, household_id)
    addresses = await fetch_addresses(session, gateway, household_id, now)
    listed = {a["id"]: a for a in addresses}
    chosen = listed.get(account.address_id) if account.address_id else None
    if account.address_id and chosen is None:
        set_address(session, household_id, address_id=None, label=None)
    elif chosen is not None and chosen["label"] != account.address_label:
        # The label was renamed in the Zepto app
        set_address(session, household_id, address_id=chosen["id"], label=chosen["label"])
    if len(addresses) == 1 and account.address_id is None:
        only = addresses[0]
        set_address(session, household_id, address_id=only["id"], label=only["label"])
    return {"addresses": addresses, "chosen_id": account.address_id}


async def choose_address(session, gateway, household_id, address_id, now):
    # Ids are checked against Zepto's list, never taken on trust
    for address in await fetch_addresses(session, gateway, household_id, now):
        if address["id"] == address_id:
            return set_address(
                session, household_id, address_id=address["id"], label=address["label"]
            )
    raise NotFoundError("That address is not among your saved Zepto addresses")


# --------------------------------------------------
# 3. WHO AND WHERE, FOR THE ORDER PREVIEW
# --------------------------------------------------

NAME_LENGTH = 80
ADDRESS_PARTS = ("addressLocality", "addressRegion", "postalCode")


def name_in(words):
    # get_user_details answers in words: "User Profile ... Name: <name> ...". The name only.
    for line in (words or "").splitlines():
        line = line.replace("*", "").strip()
        if line.lower().startswith("name:"):
            return line[5:].strip()[:NAME_LENGTH] or None
    return None


def full_line(raw):
    # The address line, with the area, city and PIN code when the line leaves them out
    line = " ".join(str(raw.get("addressLine") or "").split())
    for key in ADDRESS_PARTS:
        part = " ".join(str(raw.get(key) or "").split())
        if part and part.lower() not in line.lower():
            line = f"{line}, {part}" if line else part
    return line or None


async def delivery_contact(session, gateway, household_id, now):
    # The Zepto account's name and the chosen address in full, read now for the order
    # preview and never stored: {"name", "address_line"}
    account = get_account(session, household_id)
    async with connection(session, gateway, household_id, now) as zepto:
        user = await zepto.call("get_user_details", {})
        listed = await zepto.call("list_saved_addresses", {})
    found = listed["data"].get("addresses") if isinstance(listed["data"], dict) else None
    line = None
    for raw in found if isinstance(found, list) else []:
        if isinstance(raw, dict) and str(raw.get("id")) == account.address_id:
            line = full_line(raw)
    return {"name": name_in(user["message"]), "address_line": line}
