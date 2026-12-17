import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from home_butler.core.errors import ConflictError, NotFoundError
from home_butler.pantry import items
from tests.integration.helpers import READING, RESTOCK, TODAY, make_household, stock


class TestNames:
    def test_case_and_spacing_do_not_make_a_new_item(self, session: Session) -> None:
        hid = make_household(session, people=1)
        items.add_item(session, hid, name="Basmati Rice", unit="kg")
        with pytest.raises(ConflictError, match="already used"):
            items.add_item(session, hid, name="  basmati   RICE ", unit="kg")

    def test_aliases_find_the_item_and_cannot_be_reused(self, session: Session) -> None:
        hid = make_household(session, people=1)
        atta = items.add_item(session, hid, name="Atta", unit="kg")
        items.add_alias(session, atta.id, "Wheat flour")

        assert items.find_item(session, hid, "wheat FLOUR") is atta
        assert items.find_item(session, hid, "maida") is None
        with pytest.raises(ConflictError):
            items.add_item(session, hid, name="Wheat Flour", unit="kg")
        with pytest.raises(ConflictError):
            items.add_alias(session, atta.id, "atta")

    def test_same_name_in_another_household_is_fine(self, session: Session) -> None:
        items.add_item(session, make_household(session, people=1), name="Rice", unit="kg")
        items.add_item(session, make_household(session, people=1), name="Rice", unit="kg")

    def test_rename_checks_for_clashes(self, session: Session) -> None:
        hid = make_household(session, people=1)
        rice = items.add_item(session, hid, name="Rice", unit="kg")
        items.add_item(session, hid, name="Dal", unit="kg")
        with pytest.raises(ConflictError):
            items.update_item(session, rice.id, name="dal")
        items.update_item(session, rice.id, name="Sona Masoori rice")
        assert items.find_item(session, hid, "sona masoori RICE") is rice


class TestEditing:
    def test_update_fields_and_clear_optional_ones(self, session: Session) -> None:
        hid = make_household(session, people=1)
        milk = items.add_item(session, hid, name="Milk", unit="l", shelf_life_days=3)

        items.update_item(session, milk.id, pack_size=500, pack_unit="ml", category="Dairy")
        items.update_item(session, milk.id, shelf_life_days=None)

        assert (milk.pack_size, milk.category, milk.shelf_life_days) == (500, "Dairy", None)

    def test_pack_size_needs_a_matching_unit(self, session: Session) -> None:
        hid = make_household(session, people=1)
        milk = items.add_item(session, hid, name="Milk", unit="l")
        with pytest.raises(ValueError, match="unit"):
            items.update_item(session, milk.id, pack_size=1)
        with pytest.raises(ValueError, match="measured in ml"):
            items.update_item(session, milk.id, pack_size=1, pack_unit="kg")

    def test_unknown_fields_are_refused(self, session: Session) -> None:
        hid = make_household(session, people=1)
        milk = items.add_item(session, hid, name="Milk", unit="l")
        with pytest.raises(ValueError, match="Cannot change unit"):
            items.update_item(session, milk.id, unit="kg")

    def test_deleting_an_item_removes_its_history(self, session: Session) -> None:
        hid = make_household(session, people=1)
        rice = items.add_item(session, hid, name="Rice", unit="kg")
        items.add_alias(session, rice.id, "Chawal")
        stock(session, rice.id, READING, TODAY, 2)

        items.delete_item(session, rice.id)

        assert items.list_items(session, hid) == []
        assert items.find_item(session, hid, "chawal") is None
        remaining = session.execute(text("SELECT COUNT(*) FROM stock_event")).scalar()
        assert remaining == 0


class TestStockUndo:
    def test_a_wrong_reading_can_be_removed(self, session: Session) -> None:
        hid = make_household(session, people=1)
        rice = items.add_item(session, hid, name="Rice", unit="kg")
        stock(session, rice.id, READING, TODAY, 2)
        stock(session, rice.id, RESTOCK, TODAY, 20)  # misread: should have been 2

        wrong = items.list_stock_events(session, rice.id)[-1]
        items.delete_stock_event(session, wrong.id)

        assert [e.amount for e in items.list_stock_events(session, rice.id)] == [2000]
        with pytest.raises(NotFoundError):
            items.delete_stock_event(session, wrong.id)

    def test_wrong_unit_kind_is_refused(self, session: Session) -> None:
        hid = make_household(session, people=1)
        oil = items.add_item(session, hid, name="Oil", unit="l")
        with pytest.raises(ValueError, match="measured in ml"):
            stock(session, oil.id, READING, TODAY, 1)


def test_database_enforces_links(session: Session) -> None:
    with pytest.raises(IntegrityError):
        session.execute(
            text(
                "INSERT INTO stock_event (item_id, kind, day, amount, source, created_at) "
                "VALUES (999, 'READING', '2026-12-15', 1, 'manual', '2026-12-15')"
            )
        )
