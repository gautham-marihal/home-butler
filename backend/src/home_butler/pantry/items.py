from sqlalchemy import select

from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.core.text import name_key
from home_butler.db.models import Item, ItemAlias, StockEvent
from home_butler.households.service import get_household
from home_butler.pantry.units import to_base

# Fields update_item is allowed to change
ITEM_FIELDS = {"name", "category", "pack_size", "pack_unit", "per_person", "shelf_life_days"}


# --------------------------------------------------
# 1. GET ITEMS
# --------------------------------------------------


def get_item(session, item_id):
    item = session.get(Item, item_id)
    if item is None:
        raise NotFoundError(f"Item {item_id} not found")
    return item


def get_household_item(session, household_id, item_id):
    item = get_item(session, item_id)
    if item.household_id != household_id:
        raise NotFoundError(f"Item {item_id} not found in household {household_id}")
    return item


def list_items(session, household_id):
    get_household(session, household_id)
    query = (
        select(Item).where(Item.household_id == household_id).order_by(Item.category, Item.name_key)
    )
    return list(session.scalars(query))


def find_item(session, household_id, name):
    # Find by name or by alias; case and spacing are ignored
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


# --------------------------------------------------
# 2. UNITS AND NAMES
# --------------------------------------------------


def in_item_unit(item, amount, unit):
    # Convert to the item's base unit; refuse kg for an item measured in ml
    quantity = to_base(amount, unit)
    if quantity["unit"] != item.unit:
        raise ValueError(f"{item.name} is measured in {item.unit}, not {unit}")
    return quantity


def check_name_free(session, household_id, name, except_item=None):
    existing = find_item(session, household_id, name)
    if existing is not None and existing.id != except_item:
        raise ConflictError(f"{name!r} is already used for {existing.name!r}")
    return name_key(name)


# --------------------------------------------------
# 3. ADD, UPDATE AND DELETE ITEMS
# --------------------------------------------------


def add_item(
    session,
    household_id,
    name,
    unit,
    category=None,
    pack_size=None,
    per_person=True,
    shelf_life_days=None,
):
    # pack_size is given in unit (e.g. kg) and stored in the base unit (g)
    get_household(session, household_id)
    key = check_name_free(session, household_id, name)

    stored_pack_size = None
    if pack_size is not None:
        stored_pack_size = to_base(pack_size, unit)["amount"]

    item = Item(
        household_id=household_id,
        name=name.strip(),
        name_key=key,
        category=category,
        unit=to_base(0, unit)["unit"],
        pack_size=stored_pack_size,
        per_person=per_person,
        shelf_life_days=shelf_life_days,
    )
    session.add(item)
    session.flush()
    return item


def update_item(session, item_id, **changes):
    # Change only the fields given; None clears an optional field.
    # The unit kind (weight, volume, pieces) cannot change. A pack size needs pack_unit.
    unknown = set(changes) - ITEM_FIELDS
    if unknown:
        raise ValueError(f"Cannot change {', '.join(sorted(unknown))}")

    item = get_item(session, item_id)

    if "name" in changes:
        name = str(changes.pop("name"))
        item.name_key = check_name_free(session, item.household_id, name, item.id)
        item.name = name.strip()

    pack_unit = changes.pop("pack_unit", None)
    if "pack_size" in changes:
        size = changes.pop("pack_size")
        if size is None:
            item.pack_size = None
        elif pack_unit is None or not isinstance(size, int | float):
            raise ValueError("Give the pack size as a number with its unit")
        else:
            item.pack_size = in_item_unit(item, size, str(pack_unit))["amount"]

    if changes.get("per_person", True) is None:
        raise ValueError("per_person must be true or false")

    for field, value in changes.items():
        setattr(item, field, value)

    session.flush()
    return item


def delete_item(session, item_id):
    # Removes the item with its stock history; past purchases keep their lines
    session.delete(get_item(session, item_id))
    session.flush()


# --------------------------------------------------
# 4. ALIASES (OTHER NAMES)
# --------------------------------------------------


def add_alias(session, item_id, alias):
    item = get_item(session, item_id)
    key = check_name_free(session, item.household_id, alias)

    row = ItemAlias(
        household_id=item.household_id, item_id=item.id, alias=alias.strip(), alias_key=key
    )
    session.add(row)
    session.flush()
    return row


def delete_alias(session, alias_id):
    row = session.get(ItemAlias, alias_id)
    if row is None:
        raise NotFoundError(f"Alias {alias_id} not found")
    session.delete(row)
    session.flush()


# --------------------------------------------------
# 5. STOCK READINGS AND RESTOCKS
# --------------------------------------------------


def record_stock(session, item_id, kind, day, amount, unit, source="manual"):
    item = get_item(session, item_id)
    quantity = in_item_unit(item, amount, unit)

    event = StockEvent(
        item_id=item_id, kind=kind, day=day, amount=quantity["amount"], source=source
    )
    session.add(event)
    session.flush()
    return event


def list_stock_events(session, item_id):
    get_item(session, item_id)
    query = (
        select(StockEvent)
        .where(StockEvent.item_id == item_id)
        .order_by(StockEvent.day, StockEvent.id)
    )
    return list(session.scalars(query))


def delete_stock_event(session, event_id):
    # Undo a wrong reading or restock. Restocks from a purchase go with the purchase.
    event = session.get(StockEvent, event_id)
    if event is None:
        raise NotFoundError(f"Stock event {event_id} not found")
    if event.purchase_line_id is not None:
        raise ConflictError("This restock came from a purchase: delete the purchase instead")

    item = event.item
    session.delete(event)
    session.flush()
    session.expire(item, ["stock_events"])
