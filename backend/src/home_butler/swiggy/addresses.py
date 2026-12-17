"""The household's Swiggy delivery address. Only its id and tag are kept, never the text."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from home_butler.core.errors import NotFoundError
from home_butler.db.models import SwiggyAccount
from home_butler.swiggy.accounts import get_account, instamart, set_address
from home_butler.swiggy.gateway import SwiggyGateway

MAX_PAGES = 5  # 10 addresses a page


@dataclass(frozen=True)
class Address:
    id: str
    label: str | None  # "Home", "Work"
    line: str  # shown to the household to choose; not stored


@dataclass
class AddressList:
    addresses: list[Address]
    suggested_id: str | None
    chosen_id: str | None


def _label(raw: dict[str, object]) -> str | None:
    label = raw.get("addressCategory") or raw.get("addressTag")
    return str(label) if label else None


async def _fetch(
    session: Session, gateway: SwiggyGateway, household_id: int, now: datetime
) -> tuple[list[Address], str | None]:
    addresses: list[Address] = []
    suggested: str | None = None
    async with instamart(session, gateway, household_id, now=now) as im:
        for page in range(1, MAX_PAGES + 1):
            data = (await im.call("get_addresses", {"page": page})).data
            for raw in data.get("addresses") or []:
                addresses.append(
                    Address(str(raw["id"]), _label(raw), str(raw.get("addressLine") or ""))
                )
            if page == 1:
                suggested = (data.get("resolution") or {}).get("defaultAddressId")
            if not (data.get("pagination") or {}).get("hasMore"):
                break
    return addresses, suggested


async def list_addresses(
    session: Session, gateway: SwiggyGateway, household_id: int, *, now: datetime
) -> AddressList:
    """Saved Swiggy addresses. With exactly one, it is chosen (Swiggy's docs allow that)."""
    account = get_account(session, household_id)
    addresses, suggested = await _fetch(session, gateway, household_id, now)
    if len(addresses) == 1 and account.address_id is None:
        only = addresses[0]
        set_address(session, household_id, address_id=only.id, label=only.label)
    return AddressList(addresses, suggested, account.address_id)


async def choose_address(
    session: Session, gateway: SwiggyGateway, household_id: int, address_id: str, *, now: datetime
) -> SwiggyAccount:
    """Use one of the household's saved addresses; ids are checked against Swiggy's list."""
    addresses, _ = await _fetch(session, gateway, household_id, now)
    chosen = next((a for a in addresses if a.id == address_id), None)
    if chosen is None:
        raise NotFoundError("That address is not among the household's Swiggy addresses")
    return set_address(session, household_id, address_id=chosen.id, label=chosen.label)
