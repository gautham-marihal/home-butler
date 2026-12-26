"""dishes and food plan

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-26 13:21:53.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DISH_STATUS = sa.Enum(
    "SUGGESTED", "PLANNED", "COOKED", name="dishstatus", native_enum=False, length=12
)


def upgrade() -> None:
    # Dish ideas and the food plan, and one photo per dish name. Only new tables: existing
    # rows keep their values. (stock_event.kind gains the value COOKED; it is plain text.)
    op.create_table(
        "dish_photo",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name_key", sa.String(length=120), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("url", sa.String(length=600), nullable=True),
        sa.Column("alt", sa.String(length=300), nullable=True),
        sa.Column("photographer", sa.String(length=120), nullable=True),
        sa.Column("photographer_url", sa.String(length=300), nullable=True),
        sa.Column("download_location", sa.String(length=300), nullable=True),
        sa.Column("used_reported", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dish_photo")),
        sa.UniqueConstraint("name_key", name=op.f("uq_dish_photo_name_key")),
    )
    op.create_table(
        "dish",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("day", sa.Date(), nullable=True),
        sa.Column("meal", sa.String(length=20), nullable=True),
        sa.Column("people", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=True),
        sa.Column("minutes", sa.Integer(), nullable=True),
        sa.Column("time_note", sa.String(length=120), nullable=True),
        sa.Column("tags", sa.JSON(), nullable=False),
        sa.Column("serves", sa.Integer(), nullable=False),
        sa.Column("ingredients", sa.JSON(), nullable=False),
        sa.Column("steps", sa.JSON(), nullable=False),
        sa.Column("status", DISH_STATUS, nullable=False),
        sa.Column("shown", sa.Boolean(), server_default=sa.text("1"), nullable=False),
        sa.Column("used", sa.JSON(), nullable=True),
        sa.Column("photo_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("planned_at", sa.DateTime(), nullable=True),
        sa.Column("cooked_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_dish_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["photo_id"],
            ["dish_photo.id"],
            name=op.f("fk_dish_photo_id_dish_photo"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dish")),
    )
    with op.batch_alter_table("dish", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_dish_household_id"), ["household_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("dish", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_dish_household_id"))
    op.drop_table("dish")
    op.drop_table("dish_photo")
