"""zepto accounts

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-26 01:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Zepto replaces Swiggy: its app registration, logins in progress and the household's
    # account. The Swiggy tables stay until nothing uses them.
    op.create_table(
        "zepto_oauth_client",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("redirect_uri", sa.String(length=300), nullable=False),
        sa.Column("client_id", sa.String(length=200), nullable=False),
        sa.Column("registered_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_zepto_oauth_client")),
        sa.UniqueConstraint("redirect_uri", name=op.f("uq_zepto_oauth_client_redirect_uri")),
    )
    op.create_table(
        "zepto_login",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=100), nullable=False),
        sa.Column("code_verifier", sa.Text(), nullable=False),
        sa.Column("client_id", sa.String(length=200), nullable=False),
        sa.Column("redirect_uri", sa.String(length=300), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("telegram_chat_id", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_zepto_login_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_zepto_login")),
        sa.UniqueConstraint("state", name=op.f("uq_zepto_login_state")),
    )
    with op.batch_alter_table("zepto_login", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_zepto_login_household_id"), ["household_id"])
    op.create_table(
        "zepto_account",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("client_id", sa.String(length=200), nullable=False),
        sa.Column("access_token", sa.Text(), nullable=False),
        sa.Column("refresh_token", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("address_id", sa.String(length=100), nullable=True),
        sa.Column("address_label", sa.String(length=50), nullable=True),
        sa.Column("connected_at", sa.DateTime(), nullable=False),
        sa.Column("refreshed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_zepto_account_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_zepto_account")),
        sa.UniqueConstraint("household_id", name=op.f("uq_zepto_account_household_id")),
    )


def downgrade() -> None:
    op.drop_table("zepto_account")
    with op.batch_alter_table("zepto_login", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_zepto_login_household_id"))
    op.drop_table("zepto_login")
    op.drop_table("zepto_oauth_client")
