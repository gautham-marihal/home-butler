"""Items the household keeps, their other names, and stock readings and restocks."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.core.text import name_key
from home_butler.db.models import Item, ItemAlias, StockEvent, StockEventKind
from home_butler.households.service import get_household
from home_butler.pantry.units import Quantity, to_base


def get_item(session: Session, item_id: int) -> Item:
    item = session.get(Item, item_id)
    if item is None:
        raise NotFoundError(f"Item {item_id} not found")
    return item


def get_household_item(session: Session, household_id: int, item_id: int) -> Item:
    item = get_item(session, item_id)
    if item.household_id != household_id:
        raise NotFoundError(f"Item {item_id} not found in household {household_id}")
    return item


def in_item_unit(item: Item, amount: float, unit: str) -> Quantity:
    quantity = to_base(amount, unit)
    if quantity.unit != item.unit:
        raise ValueError(f"{item.name} is measured in {item.unit}, not {unit}")
    return quantity


def find_item(session: Session, household_id: int, name: str) -> Item | None:
    """The item called `name`, or known by it as an alias; case and spacing ignored."""
    key = name_key(name)
    item = session.scalar(
        select(Item).where(Item.household_id == household_id, Item.name_key == key)
    )
    if item is not None:
        return item
    return session.scalar(
        select(Item)
        .join(ItemAlias, ItemAlias.item_id == Item.id)
        .where(ItemAlias.household_id == household_id, ItemAlias.alias_key == key)
    )


def _ensure_name_free(
    session: Session, household_id: int, name: str, except_item: int | None = None
) -> str:
    existing = find_item(session, household_id, name)
    if existing is not None and existing.id != except_item:
        raise ConflictError(f"{name!r} is already used for {existing.name!r}")
    return name_key(name)


def list_items(session: Session, household_id: int) -> list[Item]:
    get_household(session, household_id)
    return list(
        session.scalars(
            select(Item)
            .where(Item.household_id == household_id)
            .order_by(Item.category, Item.name_key)
        )
    )


def add_item(
    session: Session,
    household_id: int,
    *,
    name: str,
    unit: str,
    category: str | None = None,
    pack_size: float | None = None,
    per_person: bool = True,
    shelf_life_days: int | None = None,
) -> Item:
    """`pack_size` is given in `unit` (e.g. kg) and stored in its base unit (g)."""
    get_household(session, household_id)
    key = _ensure_name_free(session, household_id, name)
    item = Item(
        household_id=household_id,
        name=name.strip(),
        name_key=key,
        category=category,
        unit=to_base(0, unit).unit,
        pack_size=to_base(pack_size, unit).amount if pack_size is not None else None,
        per_person=per_person,
        shelf_life_days=shelf_life_days,
    )
    session.add(item)
    session.flush()
    return item


ITEM_FIELDS = frozenset(
    {"name", "category", "pack_size", "pack_unit", "per_person", "shelf_life_days"}
)


def update_item(session: Session, item_id: int, **changes: object) -> Item:
    """Change only the fields given; None clears an optional field.

    The unit kind (weight, volume, pieces) cannot change. A pack size needs `pack_unit`.
    """
    unknown = set(changes) - ITEM_FIELDS
    if unknown:
        raise ValueError(f"Cannot change {', '.join(sorted(unknown))}")
    item = get_item(session, item_id)
    if "name" in changes:
        name = str(changes.pop("name"))
        item.name_key = _ensure_name_free(session, item.household_id, name, item.id)
        item.name = name.strip()
    pack_unit = changes.pop("pack_unit", None)
    if "pack_size" in changes:
        size = changes.pop("pack_size")
        if size is None:
            item.pack_size = None
        elif pack_unit is None or not isinstance(size, int | float):
            raise ValueError("Give the pack size as a number with its unit")
        else:
            item.pack_size = in_item_unit(item, size, str(pack_unit)).amount
    if changes.get("per_person", True) is None:
        raise ValueError("per_person must be true or false")
    for field, value in changes.items():
        setattr(item, field, value)
    session.flush()
    return item


def delete_item(session: Session, item_id: int) -> None:
    """Removes the item with its stock history; past purchases keep their lines."""
    session.delete(get_item(session, item_id))
    session.flush()


def add_alias(session: Session, item_id: int, alias: str) -> ItemAlias:
    item = get_item(session, item_id)
    key = _ensure_name_free(session, item.household_id, alias)
    row = ItemAlias(
        household_id=item.household_id, item_id=item.id, alias=alias.strip(), alias_key=key
    )
    session.add(row)
    session.flush()
    return row


def delete_alias(session: Session, alias_id: int) -> None:
    row = session.get(ItemAlias, alias_id)
    if row is None:
        raise NotFoundError(f"Alias {alias_id} not found")
    session.delete(row)
    session.flush()


# Stock


def record_stock(
    session: Session,
    item_id: int,
    *,
    kind: StockEventKind,
    day: date,
    amount: float,
    unit: str,
    source: str = "manual",
) -> StockEvent:
    item = get_item(session, item_id)
    quantity = in_item_unit(item, amount, unit)
    event = StockEvent(item_id=item_id, kind=kind, day=day, amount=quantity.amount, source=source)
    session.add(event)
    session.flush()
    return event


def list_stock_events(session: Session, item_id: int) -> list[StockEvent]:
    get_item(session, item_id)
    return list(
        session.scalars(
            select(StockEvent)
            .where(StockEvent.item_id == item_id)
            .order_by(StockEvent.day, StockEvent.id)
        )
    )


def delete_stock_event(session: Session, event_id: int) -> None:
    """Undo a wrong reading or restock. Restocks from a purchase go with the purchase."""
    event = session.get(StockEvent, event_id)
    if event is None:
        raise NotFoundError(f"Stock event {event_id} not found")
    if event.purchase_line_id is not None:
        raise ConflictError("This restock came from a purchase: delete the purchase instead")
    item = event.item
    session.delete(event)
    session.flush()
    session.expire(item, ["stock_events"])
