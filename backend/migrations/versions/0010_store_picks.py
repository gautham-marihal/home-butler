"""store picks and zepto products

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-26 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PICK_STATE = sa.Enum(
    "TO_BUY", "AT_HOME", "ON_LIST", "NOT_FOUND", name="pickstate", native_enum=False, length=12
)

# The columns both pick tables share, in order (copied as they are)
SHARED = (
    "id, household_id, title, wanted, state, note, item_id, spin_id, sku_id, name, brand, "
    "size, pack_amount, price_paise, mrp_paise, image_url, in_stock, quantity, shown, "
    "added_at, checkout_id, created_at"
)


def pick_columns(table):
    # The pick table as 0007 made it, under another name
    return [
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("wanted", sa.String(length=120), nullable=False),
        sa.Column("state", PICK_STATE, nullable=False),
        sa.Column("note", sa.String(length=120), nullable=True),
        sa.Column("item_id", sa.Integer(), nullable=True),
        sa.Column("spin_id", sa.String(length=100), nullable=True),
        sa.Column("sku_id", sa.String(length=100), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=True),
        sa.Column("brand", sa.String(length=120), nullable=True),
        sa.Column("size", sa.String(length=60), nullable=True),
        sa.Column("pack_amount", sa.Double(), nullable=True),
        sa.Column("price_paise", sa.Integer(), nullable=True),
        sa.Column("mrp_paise", sa.Integer(), nullable=True),
        sa.Column("image_url", sa.String(length=500), nullable=True),
        sa.Column("in_stock", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("quantity", sa.Integer(), server_default="1", nullable=False),
        sa.Column("shown", sa.Boolean(), server_default=sa.text("1"), nullable=False),
        sa.Column("added_at", sa.DateTime(), nullable=True),
        sa.Column("checkout_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["checkout_id"],
            ["swiggy_checkout.id"],
            name=op.f(f"fk_{table}_checkout_id_swiggy_checkout"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f(f"fk_{table}_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"], ["item.id"], name=op.f(f"fk_{table}_item_id_item"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
    ]


def add_indexes(table):
    with op.batch_alter_table(table, schema=None) as batch_op:
        batch_op.create_index(batch_op.f(f"ix_{table}_checkout_id"), ["checkout_id"])
        batch_op.create_index(batch_op.f(f"ix_{table}_household_id"), ["household_id"])
        batch_op.create_index(batch_op.f(f"ix_{table}_item_id"), ["item_id"])


def drop_indexes(table):
    with op.batch_alter_table(table, schema=None) as batch_op:
        batch_op.drop_index(batch_op.f(f"ix_{table}_item_id"))
        batch_op.drop_index(batch_op.f(f"ix_{table}_household_id"))
        batch_op.drop_index(batch_op.f(f"ix_{table}_checkout_id"))


def upgrade() -> None:
    # Picks now come from the store the household orders from (Swiggy or Zepto): swiggy_pick
    # becomes pick, with the store and Zepto's product id. Every row is copied as it is and
    # marked Swiggy, where it came from. Plus zepto_product: Zepto products linked to items.
    op.create_table(
        "pick",
        *pick_columns("pick"),
        sa.Column("store", sa.String(length=16), server_default="swiggy", nullable=False),
        sa.Column("variant_id", sa.String(length=100), nullable=True),
    )
    add_indexes("pick")
    op.execute(f"INSERT INTO pick ({SHARED}, store) SELECT {SHARED}, 'swiggy' FROM swiggy_pick")
    drop_indexes("swiggy_pick")
    op.drop_table("swiggy_pick")

    op.create_table(
        "zepto_product",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("name_key", sa.String(length=200), nullable=False),
        sa.Column("variant_id", sa.String(length=100), nullable=False),
        sa.Column("pack_amount", sa.Double(), nullable=False),
        sa.Column("preferred", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_zepto_product_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["item.id"],
            name=op.f("fk_zepto_product_item_id_item"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_zepto_product")),
        sa.UniqueConstraint("household_id", "name_key", name=op.f("uq_zepto_product_household_id")),
    )
    with op.batch_alter_table("zepto_product", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_zepto_product_household_id"), ["household_id"])
        batch_op.create_index(batch_op.f("ix_zepto_product_item_id"), ["item_id"])


def downgrade() -> None:
    # Back to swiggy_pick: Zepto picks cannot be kept there and are dropped
    with op.batch_alter_table("zepto_product", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_zepto_product_item_id"))
        batch_op.drop_index(batch_op.f("ix_zepto_product_household_id"))
    op.drop_table("zepto_product")

    op.create_table("swiggy_pick", *pick_columns("swiggy_pick"))
    add_indexes("swiggy_pick")
    op.execute(
        f"INSERT INTO swiggy_pick ({SHARED}) SELECT {SHARED} FROM pick WHERE store = 'swiggy'"
    )
    drop_indexes("pick")
    op.drop_table("pick")
