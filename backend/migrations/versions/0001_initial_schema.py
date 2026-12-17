"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-12-15 00:53:46.149363
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "household",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("timezone", sa.String(length=50), nullable=False),
        sa.Column("order_every_days", sa.Integer(), nullable=True),
        sa.Column("buffer_days", sa.Integer(), server_default="0", nullable=False),
        sa.Column("weekly_budget_paise", sa.Integer(), nullable=True),
        sa.Column("home_meals_per_day", sa.Integer(), nullable=True),
        sa.Column(
            "staple",
            sa.Enum("RICE", "ROTI", "BOTH", name="staple", native_enum=False, length=12),
            nullable=True,
        ),
        sa.Column("meals_out_per_week", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_household")),
    )
    op.create_table(
        "headcount_change",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("start", sa.Date(), nullable=False),
        sa.Column("end", sa.Date(), nullable=False),
        sa.Column("delta", sa.Integer(), nullable=False),
        sa.Column("note", sa.String(length=200), nullable=True),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_headcount_change_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_headcount_change")),
    )
    with op.batch_alter_table("headcount_change", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_headcount_change_household_id"), ["household_id"], unique=False
        )

    op.create_table(
        "item",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("name_key", sa.String(length=100), nullable=False),
        sa.Column("category", sa.String(length=50), nullable=True),
        sa.Column(
            "unit",
            sa.Enum("GRAM", "MILLILITRE", "PIECE", name="baseunit", native_enum=False, length=12),
            nullable=False,
        ),
        sa.Column("pack_size", sa.Double(), nullable=True),
        sa.Column("per_person", sa.Boolean(), server_default=sa.text("1"), nullable=False),
        sa.Column("shelf_life_days", sa.Integer(), nullable=True),
        sa.Column("estimated_rate", sa.Double(), nullable=True),
        sa.Column("estimate_confirmed", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "estimate_source",
            sa.Enum("HOUSEHOLD", "PROFILE", name="estimatesource", native_enum=False, length=12),
            nullable=True,
        ),
        sa.Column("estimate_basis", sa.String(length=300), nullable=True),
        sa.Column("estimate_set_on", sa.Date(), nullable=True),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_item_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_item")),
        sa.UniqueConstraint("household_id", "name_key", name=op.f("uq_item_household_id")),
    )
    with op.batch_alter_table("item", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_item_household_id"), ["household_id"], unique=False)

    op.create_table(
        "member",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("telegram_user_id", sa.Integer(), nullable=True),
        sa.Column(
            "age_group",
            sa.Enum(
                "CHILD", "TEEN", "ADULT", "SENIOR", name="agegroup", native_enum=False, length=12
            ),
            nullable=True,
        ),
        sa.Column(
            "diet",
            sa.Enum(
                "VEG", "EGGETARIAN", "NON_VEG", "VEGAN", name="diet", native_enum=False, length=12
            ),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_member_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_member")),
        sa.UniqueConstraint("telegram_user_id", name=op.f("uq_member_telegram_user_id")),
    )
    with op.batch_alter_table("member", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_member_household_id"), ["household_id"], unique=False)

    op.create_table(
        "purchase",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column(
            "source",
            sa.Enum(
                "SWIGGY", "BILL", "MANUAL", name="purchasesource", native_enum=False, length=12
            ),
            nullable=False,
        ),
        sa.Column("external_id", sa.String(length=100), nullable=True),
        sa.Column("store", sa.String(length=100), nullable=True),
        sa.Column("bought_on", sa.Date(), nullable=False),
        sa.Column("total_paise", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_purchase_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purchase")),
        sa.UniqueConstraint(
            "household_id", "source", "external_id", name=op.f("uq_purchase_household_id")
        ),
    )
    with op.batch_alter_table("purchase", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_purchase_household_id"), ["household_id"], unique=False
        )

    op.create_table(
        "item_alias",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("alias", sa.String(length=100), nullable=False),
        sa.Column("alias_key", sa.String(length=100), nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_item_alias_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"], ["item.id"], name=op.f("fk_item_alias_item_id_item"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_item_alias")),
        sa.UniqueConstraint("household_id", "alias_key", name=op.f("uq_item_alias_household_id")),
    )
    with op.batch_alter_table("item_alias", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_item_alias_household_id"), ["household_id"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_item_alias_item_id"), ["item_id"], unique=False)

    op.create_table(
        "purchase_line",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("purchase_id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=True),
        sa.Column("description", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=50), nullable=True),
        sa.Column("amount", sa.Double(), nullable=True),
        sa.Column("price_paise", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["item.id"],
            name=op.f("fk_purchase_line_item_id_item"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_id"],
            ["purchase.id"],
            name=op.f("fk_purchase_line_purchase_id_purchase"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_purchase_line")),
    )
    with op.batch_alter_table("purchase_line", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_purchase_line_item_id"), ["item_id"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_purchase_line_purchase_id"), ["purchase_id"], unique=False
        )

    op.create_table(
        "stock_event",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("READING", "RESTOCK", name="stockeventkind", native_enum=False, length=12),
            nullable=False,
        ),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("amount", sa.Double(), nullable=False),
        sa.Column("source", sa.String(length=30), nullable=False),
        sa.Column("purchase_line_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["item_id"], ["item.id"], name=op.f("fk_stock_event_item_id_item"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["purchase_line_id"],
            ["purchase_line.id"],
            name=op.f("fk_stock_event_purchase_line_id_purchase_line"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_event")),
    )
    with op.batch_alter_table("stock_event", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_stock_event_item_id"), ["item_id"], unique=False)
        batch_op.create_index(
            batch_op.f("ix_stock_event_purchase_line_id"), ["purchase_line_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("stock_event", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_stock_event_purchase_line_id"))
        batch_op.drop_index(batch_op.f("ix_stock_event_item_id"))

    op.drop_table("stock_event")
    with op.batch_alter_table("purchase_line", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_purchase_line_purchase_id"))
        batch_op.drop_index(batch_op.f("ix_purchase_line_item_id"))

    op.drop_table("purchase_line")
    with op.batch_alter_table("item_alias", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_item_alias_item_id"))
        batch_op.drop_index(batch_op.f("ix_item_alias_household_id"))

    op.drop_table("item_alias")
    with op.batch_alter_table("purchase", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_purchase_household_id"))

    op.drop_table("purchase")
    with op.batch_alter_table("member", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_member_household_id"))

    op.drop_table("member")
    with op.batch_alter_table("item", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_item_household_id"))

    op.drop_table("item")
    with op.batch_alter_table("headcount_change", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_headcount_change_household_id"))

    op.drop_table("headcount_change")
    op.drop_table("household")
