from datetime import UTC, datetime, timedelta

import pytest

from home_butler.core.errors import ConflictError
from home_butler.db.models import ReadingStatus
from home_butler.inputs import readings
from home_butler.pantry import items
from home_butler.spending import service as spending
from tests.integration.helpers import TODAY, make_household

# Saving what was read from a photo, only after Save. Every reading below is test input
# written here, standing in for what a model would read from a photo.

NOW = datetime(2026, 12, 15, 4, 30, tzinfo=UTC)


def line(name, amount=None, unit=None, price=None):
    return {"name": name, "amount": amount, "unit": unit, "price_paise": price}


def shelf(*lines):
    return {
        "kind": "shelf",
        "store": None,
        "bought_on": None,
        "total_paise": None,
        "lines": list(lines),
    }


def bill(*lines, total=None, store="Test Mart", bought_on="2026-12-14"):
    return {
        "kind": "bill",
        "store": store,
        "bought_on": bought_on,
        "total_paise": total,
        "lines": list(lines),
    }


def pantry(session):
    hid = make_household(session, people=2)
    milk = items.add_item(session, hid, "Milk", "ml")
    rice = items.add_item(session, hid, "Rice", "kg")
    items.add_alias(session, rice.id, "Basmati")
    return hid, milk, rice


def events(session, item):
    return [(e.kind, e.amount, e.day, e.source) for e in items.list_stock_events(session, item.id)]


# --------------------------------------------------
# 1. SHELF PHOTOS
# --------------------------------------------------


def test_shelf_reading_saves_only_after_save(session):
    hid, milk, rice = pantry(session)
    reading = shelf(
        line("Milk", 1.5, "l"),
        line("basmati", 2, "kg"),  # an alias, any case
        line("Eggs", 6, "pc"),  # not in the pantry list
        line("Ghee"),  # amount unclear
        line("Rice", 3, "pc"),  # wrong kind of unit
    )
    row = readings.create_reading(session, hid, None, reading, NOW)
    assert events(session, milk) == []  # nothing saved yet

    result = readings.save(session, hid, row.id, TODAY, NOW)
    assert result["saved"] == ["Milk: 1.5 l", "Rice: 2 kg"]
    assert result["skipped"] == [
        "Eggs: not in your pantry list",
        "Ghee: amount unclear",
        "Rice: pc does not fit g",
    ]
    assert events(session, milk) == [("reading", 1500, TODAY, "photo")]
    assert events(session, rice) == [("reading", 2000, TODAY, "photo")]
    assert row.status == ReadingStatus.SAVED

    # A second tap saves nothing more
    with pytest.raises(ConflictError, match="already saved"):
        readings.save(session, hid, row.id, TODAY, NOW)
    assert len(events(session, milk)) == 1


def test_nothing_matching_stays_pending(session):
    hid, milk, _ = pantry(session)
    row = readings.create_reading(session, hid, None, shelf(line("Eggs", 6, "pc")), NOW)
    session.commit()
    with pytest.raises(ValueError, match="Nothing in this photo matches"):
        readings.save(session, hid, row.id, TODAY, NOW)
    session.refresh(row)
    assert row.status == ReadingStatus.PENDING

    cancelled = readings.cancel(session, hid, row.id, NOW)
    assert cancelled.status == ReadingStatus.CANCELLED
    with pytest.raises(ConflictError, match="already cancelled"):
        readings.save(session, hid, row.id, TODAY, NOW)


def test_summary_asks_before_saving():
    text = readings.summary(shelf(line("Milk", 1.5, "l"), line("Ghee")))
    assert text.splitlines() == [
        "From the photo, what you have now:",
        "- Milk: 1.5 l",
        "- Ghee: amount unclear",
        "",
        "Save these amounts? Tap Cancel and tell me if something is wrong.",
    ]


# --------------------------------------------------
# 2. BILL PHOTOS
# --------------------------------------------------


def test_bill_goes_to_spending_and_restocks(session):
    hid, milk, rice = pantry(session)
    reading = bill(
        line("Basmati", 5, "kg", 48000),
        line("Milk", 1, "l", 6000),
        line("Soap", None, None, 4000),
        total=58000,
    )
    row = readings.create_reading(session, hid, None, reading, NOW)
    result = readings.save(session, hid, row.id, TODAY, NOW)
    assert result["saved"] == [
        "Bill of Rs 580.00 on 2026-12-14",
        "Restocked Rice: 5 kg",
        "Restocked Milk: 1 l",
    ]
    assert result["skipped"] == ["Soap: spending only, pantry not changed"]

    (purchase,) = spending.list_purchases(session, hid)
    assert (purchase.source, purchase.store, purchase.total_paise) == ("bill", "Test Mart", 58000)
    assert purchase.bought_on.isoformat() == "2026-12-14"
    assert [(pl.description, pl.price_paise) for pl in purchase.lines] == [
        ("Basmati", 48000),
        ("Milk", 6000),
        ("Soap", 4000),
    ]
    assert events(session, rice) == [("restock", 5000, purchase.bought_on, "bill")]


def test_bill_total_and_date_fallbacks(session):
    hid, _, _ = pantry(session)
    # No printed total: the line prices add up. A date in the future: today instead.
    future = (TODAY + timedelta(days=3)).isoformat()
    reading = bill(line("Soap", None, None, 4000), line("Salt", None, None, 2500), bought_on=future)
    assert readings.summary(reading).splitlines()[-3] == "Total: Rs 65.00"
    row = readings.create_reading(session, hid, None, reading, NOW)
    readings.save(session, hid, row.id, TODAY, NOW)
    (purchase,) = spending.list_purchases(session, hid)
    assert (purchase.total_paise, purchase.bought_on) == (6500, TODAY)


def test_bill_without_prices_is_refused(session):
    hid, _, _ = pantry(session)
    row = readings.create_reading(session, hid, None, bill(line("Soap")), NOW)
    session.commit()
    assert "Total: not found" in readings.summary(row.reading)
    with pytest.raises(ValueError, match="No prices were read"):
        readings.save(session, hid, row.id, TODAY, NOW)
    assert spending.list_purchases(session, hid) == []


def test_other_households_reading_is_not_found(session):
    hid, _, _ = pantry(session)
    other = make_household(session, people=1)
    row = readings.create_reading(session, hid, None, shelf(line("Milk", 1, "l")), NOW)
    with pytest.raises(LookupError, match="not found"):
        readings.save(session, other, row.id, TODAY, NOW)
