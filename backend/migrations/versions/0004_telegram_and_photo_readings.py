"""telegram chats, invites and photo readings

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-22 11:02:47.755097
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "photo_reading",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("member_id", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("reading", sa.JSON(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING", "SAVED", "CANCELLED", name="readingstatus", native_enum=False, length=12
            ),
            nullable=False,
        ),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_photo_reading_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["member.id"],
            name=op.f("fk_photo_reading_member_id_member"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_photo_reading")),
    )
    with op.batch_alter_table("photo_reading", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_photo_reading_household_id"), ["household_id"], unique=False
        )

    op.create_table(
        "telegram_chat",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=True),
        sa.Column("is_group", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("linked_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["agent_conversation.id"],
            name=op.f("fk_telegram_chat_conversation_id_agent_conversation"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_telegram_chat_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_telegram_chat")),
        sa.UniqueConstraint("chat_id", name=op.f("uq_telegram_chat_chat_id")),
    )
    with op.batch_alter_table("telegram_chat", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_telegram_chat_household_id"), ["household_id"], unique=False
        )

    op.create_table(
        "telegram_invite",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("used_by", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["member.id"],
            name=op.f("fk_telegram_invite_created_by_member"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_telegram_invite_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["used_by"],
            ["member.id"],
            name=op.f("fk_telegram_invite_used_by_member"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_telegram_invite")),
        sa.UniqueConstraint("code", name=op.f("uq_telegram_invite_code")),
    )
    with op.batch_alter_table("telegram_invite", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_telegram_invite_household_id"), ["household_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("telegram_invite", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_telegram_invite_household_id"))

    op.drop_table("telegram_invite")
    with op.batch_alter_table("telegram_chat", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_telegram_chat_household_id"))

    op.drop_table("telegram_chat")
    with op.batch_alter_table("photo_reading", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_photo_reading_household_id"))

    op.drop_table("photo_reading")
