"""agent: conversations and order proposals

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-17 10:20:29.489098
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_conversation",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=30), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_agent_conversation_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_conversation")),
    )
    with op.batch_alter_table("agent_conversation", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_agent_conversation_household_id"), ["household_id"], unique=False
        )

    op.create_table(
        "agent_item",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "USER",
                "ASSISTANT",
                "NOTE",
                "TOOL_CALL",
                "TOOL_OUTPUT",
                "OTHER",
                name="agentitemkind",
                native_enum=False,
                length=12,
            ),
            nullable=False,
        ),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["agent_conversation.id"],
            name=op.f("fk_agent_item_conversation_id_agent_conversation"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_item")),
    )
    with op.batch_alter_table("agent_item", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_agent_item_conversation_id"), ["conversation_id"], unique=False
        )

    op.create_table(
        "agent_confirmation",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("conversation_id", sa.Integer(), nullable=True),
        sa.Column("checkout_id", sa.Integer(), nullable=False),
        sa.Column("payment_choice", sa.String(length=200), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "CONFIRMED",
                "DECLINED",
                "SUPERSEDED",
                name="confirmationstatus",
                native_enum=False,
                length=12,
            ),
            nullable=False,
        ),
        sa.Column("outcome", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("decided_at", sa.DateTime(), nullable=True),
        sa.Column("reported", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.ForeignKeyConstraint(
            ["checkout_id"],
            ["swiggy_checkout.id"],
            name=op.f("fk_agent_confirmation_checkout_id_swiggy_checkout"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id"],
            ["agent_conversation.id"],
            name=op.f("fk_agent_confirmation_conversation_id_agent_conversation"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_agent_confirmation_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_confirmation")),
    )
    with op.batch_alter_table("agent_confirmation", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_agent_confirmation_checkout_id"), ["checkout_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_agent_confirmation_conversation_id"), ["conversation_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_agent_confirmation_household_id"), ["household_id"], unique=False
        )


def downgrade() -> None:
    with op.batch_alter_table("agent_confirmation", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_agent_confirmation_household_id"))
        batch_op.drop_index(batch_op.f("ix_agent_confirmation_conversation_id"))
        batch_op.drop_index(batch_op.f("ix_agent_confirmation_checkout_id"))

    op.drop_table("agent_confirmation")
    with op.batch_alter_table("agent_item", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_agent_item_conversation_id"))

    op.drop_table("agent_item")
    with op.batch_alter_table("agent_conversation", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_agent_conversation_household_id"))

    op.drop_table("agent_conversation")
