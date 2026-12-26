from datetime import date

import pytest
from sqlalchemy import select

from home_butler.db.models import Purchase, PurchaseSource, StockEvent
from home_butler.pantry import items
from home_butler.spending.service import weekly_spending
from home_butler.zepto import catalog, history
from tests.conftest import NOW
from tests.integration.helpers import TODAY
from tests.integration.test_zepto_picks import zepto_home

# Past Zepto orders into spending and stock, on the fake Zepto (read-only calls only).
# Every order, product, price and date is a test input (tests/zepto_fakes.py).

pytestmark = pytest.mark.anyio

MILK = "Test Toned Milk 500 ml"
BREAD = "Test Bread"


async def imported(session, gateway, hid, **kwargs):
    summary = await history.import_orders(session, gateway, hid, now=NOW, **kwargs)
    session.commit()
    return summary


def milk_events(session, milk):
    events = session.scalars(select(StockEvent).where(StockEvent.item_id == milk.id))
    return sorted(event.amount for event in events)


def zepto_purchases(session, hid):
    return list(
        session.scalars(
            select(Purchase)
            .where(Purchase.household_id == hid, Purchase.source == PurchaseSource.ZEPTO)
            .order_by(Purchase.bought_on)
        )
    )


async def test_delivered_orders_become_purchases(session):
    hid, gateway, zepto = await zepto_home(session)
    # 18:30 UTC on Dec 13 is Dec 14 in India: the household's own date counts
    zepto.add_past_order("o-2", "2026-12-13T18:30:00.000Z", [(MILK, 2, 5800), (BREAD, 1, 4500)])
    zepto.add_past_order("o-1", "2026-12-10T05:00:00.000Z", [(BREAD, 1, 4000)])

    summary = await imported(session, gateway, hid)
    assert summary["imported"] == 2
    assert summary["unlinked_names"] == {MILK, BREAD}

    first, second = zepto_purchases(session, hid)
    assert (first.bought_on, first.total_paise, first.store) == (date(2026, 12, 10), 4000, "Zepto")
    assert second.bought_on == date(2026, 12, 14)
    assert second.total_paise == 10300
    lines = {line.description: line for line in second.lines}
    assert (lines[MILK].packs, lines[MILK].price_paise) == (2.0, 5800)
    assert lines[MILK].item_id is None  # not linked yet

    # Shown in spending, and never twice
    week = weekly_spending(session, hid, TODAY, 2)
    assert sum(w["total_paise"] for w in week) == 14300
    again = await imported(session, gateway, hid)
    assert (again["imported"], again["already_recorded"]) == (0, 2)
    assert len(zepto_purchases(session, hid)) == 2
    assert "get_order_detail" in zepto.names()
    assert not {"update_cart", "create_order"} & set(zepto.names())  # read-only


async def test_linked_products_restock_now_and_later(session):
    hid, gateway, zepto = await zepto_home(session)
    milk = items.add_item(session, hid, "Milk", "l")
    zepto.add_past_order("o-1", "2026-12-10T05:00:00Z", [(MILK, 2, 5800), (BREAD, 1, 4500)])
    session.commit()

    await imported(session, gateway, hid)
    assert milk_events(session, milk) == []

    # Linking the product afterwards restocks the item from the past order
    _, restocked = catalog.link_product(session, milk.id, MILK, "pv-milk", 500, "ml")
    session.commit()
    assert restocked == 1
    (event,) = session.scalars(select(StockEvent).where(StockEvent.item_id == milk.id))
    assert (event.amount, event.day, event.source) == (1000, date(2026, 12, 10), "zepto")
    assert history.unlinked_names(session, hid) == [BREAD]

    # An order made since, of a linked product, restocks at once
    zepto.add_past_order("o-3", "2026-12-14T05:00:00Z", [(MILK, 1, 2900)], newest=True)
    summary = await imported(session, gateway, hid)
    assert (summary["imported"], summary["already_recorded"]) == (1, 1)
    assert milk_events(session, milk) == [500, 1000]


async def test_not_delivered_refunded_and_undelivered_lines(session):
    hid, gateway, zepto = await zepto_home(session)
    zepto.add_past_order("o-4", "2026-12-14T05:00:00Z", [(BREAD, 1, 4500)], status="CANCELLED")
    zepto.add_past_order("o-3", "2026-12-13T05:00:00Z", [(BREAD, 1, 4500)], refund=4500)
    both = [(MILK, 1, 2900), (BREAD, 1, 4500)]
    zepto.add_past_order("o-2", "2026-12-12T05:00:00Z", both, refund=1000)
    zepto.order_details["o-2"]["shipments"][0]["products"][1]["quantityFulfilled"] = 0
    zepto.add_past_order("o-1", "2026-12-11T05:00:00Z", [(BREAD, 1, 4500)])
    zepto.order_details["o-1"]["placedTime"] = "not a time"
    # 3 packs ordered, 2 delivered: the refund only on the line (as Zepto does it)
    zepto.add_past_order("o-0", "2026-12-10T05:00:00Z", [(MILK, 3, 8700)])
    line = zepto.order_details["o-0"]["shipments"][0]["products"][0]
    line.update(quantityFulfilled=2, totalRefundAmount=2900)

    summary = await imported(session, gateway, hid)
    assert (summary["not_delivered"], summary["refunded"], summary["unreadable"]) == (1, 1, 1)
    short, purchase = zepto_purchases(session, hid)
    assert purchase.total_paise == 7400 - 1000  # refunds come off
    assert [line.description for line in purchase.lines] == [MILK]  # bread was not delivered
    assert short.total_paise == 5800  # the line's refund, counted once
    assert [(line.packs, line.price_paise) for line in short.lines] == [(2.0, 5800)]
    assert "o-4" not in {p.external_id for p in zepto_purchases(session, hid)}


async def test_pages_and_a_limit_per_run(session):
    hid, gateway, zepto = await zepto_home(session)
    for n in range(20, 0, -1):  # 20 orders, newest first: three pages of 8
        zepto.add_past_order(f"o-{n}", f"2026-12-{n:02d}T05:00:00Z", [(BREAD, 1, 100 * n)])

    first = await imported(session, gateway, hid, max_details=12)
    assert (first["imported"], first["more_waiting"]) == (12, 8)
    second = await imported(session, gateway, hid, max_details=12)
    assert (second["imported"], second["more_waiting"]) == (8, 0)
    # The oldest come first, so the second run finds the rest on page 1 and stops at the
    # first page it has seen whole
    assert pages_read(zepto) == [1, 2, 3, 4, 1, 2]
    assert {p.external_id for p in zepto_purchases(session, hid)} == {
        f"o-{n}" for n in range(1, 21)
    }

    # Nothing new: the first page, seen whole, ends the look
    zepto.calls.clear()
    third = await imported(session, gateway, hid)
    assert (third["imported"], third["already_recorded"]) == (0, 8)
    assert pages_read(zepto) == [1]
    assert "get_order_detail" not in zepto.names()


def pages_read(zepto):
    return [args["pageNumber"] for name, args in zepto.calls if name == "list_order_history"]
