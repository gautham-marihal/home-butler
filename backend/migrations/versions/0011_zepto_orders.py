"""zepto orders

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-26 19:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECKOUT_STATUS = sa.Enum(
    "REVIEWED",
    "SUPERSEDED",
    "PLACING",
    "AWAITING_PAYMENT",
    "PLACED",
    "FAILED",
    "UNKNOWN",
    name="checkoutstatus",
    native_enum=False,
    length=16,
)


def upgrade() -> None:
    # Zepto carts and their orders (cash on delivery). An order proposal now points at a
    # Swiggy checkout or a Zepto order, and a pick at the Zepto order it went into. Only
    # new columns and a new table: existing rows keep their values.
    op.create_table(
        "zepto_order",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("status", CHECKOUT_STATUS, nullable=False),
        sa.Column("address_id", sa.String(length=100), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("lines", sa.JSON(), nullable=False),
        sa.Column("items_paise", sa.Integer(), nullable=True),
        sa.Column("preview", sa.Text(), nullable=True),
        sa.Column("drop_zone_slots", sa.JSON(), nullable=True),
        sa.Column("known_orders", sa.JSON(), nullable=True),
        sa.Column("order_ref", sa.String(length=100), nullable=True),
        sa.Column("message", sa.String(length=500), nullable=True),
        sa.Column("placing_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_zepto_order_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_zepto_order")),
    )
    with op.batch_alter_table("zepto_order", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_zepto_order_household_id"), ["household_id"])

    with op.batch_alter_table("agent_confirmation", schema=None) as batch_op:
        batch_op.alter_column("checkout_id", existing_type=sa.Integer(), nullable=True)
        batch_op.add_column(sa.Column("zepto_order_id", sa.Integer(), nullable=True))
        batch_op.create_index(
            batch_op.f("ix_agent_confirmation_zepto_order_id"), ["zepto_order_id"]
        )
        batch_op.create_foreign_key(
            batch_op.f("fk_agent_confirmation_zepto_order_id_zepto_order"),
            "zepto_order",
            ["zepto_order_id"],
            ["id"],
            ondelete="CASCADE",
        )

    with op.batch_alter_table("pick", schema=None) as batch_op:
        batch_op.add_column(sa.Column("zepto_order_id", sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f("ix_pick_zepto_order_id"), ["zepto_order_id"])
        batch_op.create_foreign_key(
            batch_op.f("fk_pick_zepto_order_id_zepto_order"),
            "zepto_order",
            ["zepto_order_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    # Zepto proposals cannot be kept without their order and are dropped
    op.execute("DELETE FROM agent_confirmation WHERE checkout_id IS NULL")
    with op.batch_alter_table("pick", schema=None) as batch_op:
        batch_op.drop_constraint(
            batch_op.f("fk_pick_zepto_order_id_zepto_order"), type_="foreignkey"
        )
        batch_op.drop_index(batch_op.f("ix_pick_zepto_order_id"))
        batch_op.drop_column("zepto_order_id")

    with op.batch_alter_table("agent_confirmation", schema=None) as batch_op:
        batch_op.drop_constraint(
            batch_op.f("fk_agent_confirmation_zepto_order_id_zepto_order"), type_="foreignkey"
        )
        batch_op.drop_index(batch_op.f("ix_agent_confirmation_zepto_order_id"))
        batch_op.drop_column("zepto_order_id")
        batch_op.alter_column("checkout_id", existing_type=sa.Integer(), nullable=False)

    with op.batch_alter_table("zepto_order", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_zepto_order_household_id"))
    op.drop_table("zepto_order")
