from datetime import date

from sqlalchemy import update

from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.core.money import to_rupees
from home_butler.db.models import PhotoReading, PurchaseSource, ReadingStatus, StockEventKind
from home_butler.pantry import items
from home_butler.spending.service import record_purchase

# Readings from photos and videos that wait for the household's Save or Cancel.
# Save is a single UPDATE from pending, done in the same transaction as the writes, so a
# double tap saves once and a failed save leaves the reading pending.
#
# Shelf photo: each line the household has an item for becomes a stock reading for today.
# Bill photo: one purchase (spending), restocking the items it can match.


# --------------------------------------------------
# 1. A NEW READING
# --------------------------------------------------


def create_reading(session, household_id, member_id, reading, now):
    row = PhotoReading(
        household_id=household_id,
        member_id=member_id,
        kind=reading["kind"],
        reading=reading,
        status=ReadingStatus.PENDING,
        created_at=now,
    )
    session.add(row)
    session.flush()
    return row


def amount_text(line):
    if line["amount"] is None:
        return "amount unclear"
    return f"{line['amount']:g} {line['unit']}"


def summary(reading):
    # What the household is asked to save
    out = []
    if reading["kind"] == "shelf":
        out.append("From the photo, what you have now:")
        for line in reading["lines"]:
            out.append(f"- {line['name']}: {amount_text(line)}")
        out.append("")
        out.append("Save these amounts? Tap Cancel and tell me if something is wrong.")
        return "\n".join(out)

    heading = "Bill"
    if reading["store"]:
        heading += f" from {reading['store']}"
    if reading["bought_on"]:
        heading += f", {reading['bought_on']}"
    out.append(heading + ":")
    for line in reading["lines"]:
        text = f"- {line['name']}"
        if line["amount"] is not None:
            text += f" ({amount_text(line)})"
        if line["price_paise"] is not None:
            text += f": Rs {to_rupees(line['price_paise'])}"
        out.append(text)
    total = bill_total(reading)
    out.append(f"Total: Rs {to_rupees(total)}" if total is not None else "Total: not found")
    out.append("")
    out.append("Save this bill to spending and restock? Tap Cancel if something is wrong.")
    return "\n".join(out)


def bill_total(reading):
    # The printed total, or else the sum of the line prices that were read
    if reading["total_paise"] is not None:
        return reading["total_paise"]
    prices = [line["price_paise"] for line in reading["lines"] if line["price_paise"] is not None]
    return sum(prices) if prices else None


# --------------------------------------------------
# 2. SAVE OR CANCEL
# --------------------------------------------------


def get_reading(session, household_id, reading_id):
    row = session.get(PhotoReading, reading_id)
    if row is None or row.household_id != household_id:
        raise NotFoundError(f"Photo reading {reading_id} not found")
    return row


def claim(session, row, status, now):
    # pending -> status in one UPDATE; refused if someone already decided
    claimed = session.scalar(
        update(PhotoReading)
        .where(PhotoReading.id == row.id, PhotoReading.status == ReadingStatus.PENDING)
        .values(status=status, decided_at=now)
        .returning(PhotoReading.id)
        .execution_options(synchronize_session=False)
    )
    if claimed is None:
        session.refresh(row)
        raise ConflictError(f"This photo reading is already {row.status}")


def cancel(session, household_id, reading_id, now):
    row = get_reading(session, household_id, reading_id)
    claim(session, row, ReadingStatus.CANCELLED, now)
    session.commit()
    session.refresh(row)
    return row


def save(session, household_id, reading_id, today, now):
    # Returns {"saved": [text], "skipped": [text]}. Commits on success, rolls back on error.
    row = get_reading(session, household_id, reading_id)
    try:
        claim(session, row, ReadingStatus.SAVED, now)
        if row.kind == "shelf":
            result = save_shelf(session, household_id, row.reading, today)
        else:
            result = save_bill(session, household_id, row.reading, today)
        row.outcome = outcome_text(result)
        session.commit()
    except BaseException:
        session.rollback()
        raise
    session.refresh(row)
    return result


def save_shelf(session, household_id, reading, today):
    result = {"saved": [], "skipped": []}
    for line in reading["lines"]:
        name = line["name"]
        if line["amount"] is None:
            result["skipped"].append(f"{name}: amount unclear")
            continue
        item = items.find_item(session, household_id, name)
        if item is None:
            result["skipped"].append(f"{name}: not in your pantry list")
            continue
        try:
            items.record_stock(
                session,
                item.id,
                kind=StockEventKind.READING,
                day=today,
                amount=line["amount"],
                unit=line["unit"],
                source="photo",
            )
        except ValueError:
            result["skipped"].append(f"{name}: {line['unit']} does not fit {item.unit}")
            continue
        result["saved"].append(f"{item.name}: {amount_text(line)}")

    if not result["saved"]:
        raise ValueError("Nothing in this photo matches your pantry list, so nothing was saved")
    return result


def save_bill(session, household_id, reading, today):
    total = bill_total(reading)
    if total is None:
        raise ValueError("No prices were read on this bill, so it cannot go to spending")

    bought_on = today
    if reading["bought_on"] and date.fromisoformat(reading["bought_on"]) <= today:
        bought_on = date.fromisoformat(reading["bought_on"])

    result = {"saved": [], "skipped": []}
    lines = []
    for line in reading["lines"]:
        entry = {"description": line["name"], "price_paise": line["price_paise"]}
        item = items.find_item(session, household_id, line["name"])
        if item is not None:
            entry["item_id"] = item.id
            if line["amount"] is not None and fits(item, line):
                entry["amount"] = line["amount"]
                entry["unit"] = line["unit"]
                result["saved"].append(f"Restocked {item.name}: {amount_text(line)}")
        if "amount" not in entry:
            result["skipped"].append(f"{line['name']}: spending only, pantry not changed")
        lines.append(entry)

    record_purchase(
        session,
        household_id,
        PurchaseSource.BILL,
        bought_on,
        total,
        lines=lines,
        store=reading["store"],
    )
    result["saved"].insert(0, f"Bill of Rs {to_rupees(total)} on {bought_on.isoformat()}")
    return result


def fits(item, line):
    try:
        items.in_item_unit(item, line["amount"], line["unit"])
    except ValueError:
        return False
    return True


def outcome_text(result):
    text = "\n".join(result["saved"] + result["skipped"])
    return text[:2000]
