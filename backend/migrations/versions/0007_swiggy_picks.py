"""swiggy picks

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-22 14:45:19.225972
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Swiggy products shown on the board for what the household asked about, and the ones
    # they added to the list. A new table only: nothing that exists changes.
    op.create_table(
        "swiggy_pick",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("wanted", sa.String(length=120), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "TO_BUY",
                "AT_HOME",
                "ON_LIST",
                "NOT_FOUND",
                name="pickstate",
                native_enum=False,
                length=12,
            ),
            nullable=False,
        ),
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
            name=op.f("fk_swiggy_pick_checkout_id_swiggy_checkout"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_swiggy_pick_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["item.id"],
            name=op.f("fk_swiggy_pick_item_id_item"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_swiggy_pick")),
    )
    with op.batch_alter_table("swiggy_pick", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_swiggy_pick_checkout_id"), ["checkout_id"])
        batch_op.create_index(batch_op.f("ix_swiggy_pick_household_id"), ["household_id"])
        batch_op.create_index(batch_op.f("ix_swiggy_pick_item_id"), ["item_id"])


def downgrade() -> None:
    with op.batch_alter_table("swiggy_pick", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_swiggy_pick_item_id"))
        batch_op.drop_index(batch_op.f("ix_swiggy_pick_household_id"))
        batch_op.drop_index(batch_op.f("ix_swiggy_pick_checkout_id"))

    op.drop_table("swiggy_pick")
