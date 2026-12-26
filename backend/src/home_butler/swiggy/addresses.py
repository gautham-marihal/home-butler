from home_butler.core.errors import NotFoundError
from home_butler.swiggy.accounts import get_account, instamart, set_address

# The household's Swiggy delivery address. Only its id and tag are kept, never the text.

MAX_PAGES = 5  # 10 addresses a page


# --------------------------------------------------
# 1. READ THE SAVED ADDRESSES FROM SWIGGY
# --------------------------------------------------


async def fetch_addresses(session, gateway, household_id, now):
    # Each address is {"id", "label" ("Home", "Work"), "line" (shown, not stored)}
    addresses = []
    suggested = None
    async with instamart(session, gateway, household_id, now=now) as im:
        for page in range(1, MAX_PAGES + 1):
            data = (await im.call("get_addresses", {"page": page}))["data"]

            for raw in data.get("addresses") or []:
                label = raw.get("addressCategory") or raw.get("addressTag")
                addresses.append(
                    {
                        "id": str(raw["id"]),
                        "label": str(label) if label else None,
                        "line": str(raw.get("addressLine") or ""),
                    }
                )

            if page == 1:
                suggested = (data.get("resolution") or {}).get("defaultAddressId")
            if not (data.get("pagination") or {}).get("hasMore"):
                break
    return addresses, suggested


# --------------------------------------------------
# 2. LIST AND CHOOSE
# --------------------------------------------------


async def list_addresses(session, gateway, household_id, now):
    # Saved Swiggy addresses. With exactly one, it is chosen (Swiggy's docs allow that).
    account = get_account(session, household_id)
    addresses, suggested = await fetch_addresses(session, gateway, household_id, now)
    if len(addresses) == 1 and account.address_id is None:
        only = addresses[0]
        set_address(session, household_id, address_id=only["id"], label=only["label"])
    return {"addresses": addresses, "suggested_id": suggested, "chosen_id": account.address_id}


async def choose_address(session, gateway, household_id, address_id, now):
    # Ids are checked against Swiggy's list
    addresses, _ = await fetch_addresses(session, gateway, household_id, now)
    for address in addresses:
        if address["id"] == address_id:
            return set_address(
                session, household_id, address_id=address["id"], label=address["label"]
            )
    raise NotFoundError("That address is not among the household's Swiggy addresses")


# --------------------------------------------------
# 3. WHERE, FOR THE ORDER PREVIEW
# --------------------------------------------------


async def delivery_contact(session, gateway, household_id, now):
    # The chosen address in full, read now for the order preview and never stored.
    # Swiggy's tools give no account name: {"name": None, "address_line"}
    account = get_account(session, household_id)
    addresses, _ = await fetch_addresses(session, gateway, household_id, now)
    line = None
    for address in addresses:
        if address["id"] == account.address_id:
            line = " ".join(address["line"].split()) or None
    return {"name": None, "address_line": line}
