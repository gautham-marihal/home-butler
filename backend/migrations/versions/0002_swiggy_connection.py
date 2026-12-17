"""swiggy connection: login, products, checkouts; line prices may be unknown

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-15 17:39:49.904193
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "swiggy_oauth_client",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("redirect_uri", sa.String(length=300), nullable=False),
        sa.Column("client_id", sa.String(length=200), nullable=False),
        sa.Column("registered_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_swiggy_oauth_client")),
        sa.UniqueConstraint("redirect_uri", name=op.f("uq_swiggy_oauth_client_redirect_uri")),
    )
    op.create_table(
        "swiggy_account",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("client_id", sa.String(length=200), nullable=False),
        sa.Column("user_hash", sa.String(length=64), nullable=True),
        sa.Column("access_token", sa.Text(), nullable=False),
        sa.Column("refresh_token", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("address_id", sa.String(length=100), nullable=True),
        sa.Column("address_label", sa.String(length=50), nullable=True),
        sa.Column("connected_at", sa.DateTime(), nullable=False),
        sa.Column("refreshed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_swiggy_account_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_swiggy_account")),
        sa.UniqueConstraint("household_id", name=op.f("uq_swiggy_account_household_id")),
    )
    op.create_table(
        "swiggy_login",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(length=100), nullable=False),
        sa.Column("code_verifier", sa.Text(), nullable=False),
        sa.Column("client_id", sa.String(length=200), nullable=False),
        sa.Column("redirect_uri", sa.String(length=300), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_swiggy_login_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_swiggy_login")),
        sa.UniqueConstraint("state", name=op.f("uq_swiggy_login_state")),
    )
    with op.batch_alter_table("swiggy_login", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_swiggy_login_household_id"), ["household_id"], unique=False
        )

    op.create_table(
        "swiggy_checkout",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "REVIEWED",
                "SUPERSEDED",
                "PLACING",
                "AWAITING_PAYMENT",
                "PLACED",
                "FAILED",
                "UNKNOWN",
                name="checkoutstatus",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column("address_id", sa.String(length=100), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("total_paise", sa.Integer(), nullable=False),
        sa.Column("lines", sa.JSON(), nullable=False),
        sa.Column("payment_method", sa.String(length=30), nullable=True),
        sa.Column("order_ids", sa.JSON(), nullable=True),
        sa.Column("paas_id", sa.String(length=100), nullable=True),
        sa.Column("transaction_id", sa.String(length=100), nullable=True),
        sa.Column("payment_url", sa.String(length=500), nullable=True),
        sa.Column("poll_interval_ms", sa.Integer(), nullable=True),
        sa.Column("poll_until", sa.DateTime(), nullable=True),
        sa.Column("placing_at", sa.DateTime(), nullable=True),
        sa.Column("message", sa.String(length=500), nullable=True),
        sa.Column("purchase_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_swiggy_checkout_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["purchase_id"],
            ["purchase.id"],
            name=op.f("fk_swiggy_checkout_purchase_id_purchase"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_swiggy_checkout")),
    )
    with op.batch_alter_table("swiggy_checkout", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_swiggy_checkout_household_id"), ["household_id"], unique=False
        )
        batch_op.create_index(
            batch_op.f("ix_swiggy_checkout_purchase_id"), ["purchase_id"], unique=False
        )

    op.create_table(
        "swiggy_product",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("household_id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("name_key", sa.String(length=200), nullable=False),
        sa.Column("spin_id", sa.String(length=100), nullable=True),
        sa.Column("sku_id", sa.String(length=100), nullable=True),
        sa.Column("pack_amount", sa.Double(), nullable=False),
        sa.Column("preferred", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["household_id"],
            ["household.id"],
            name=op.f("fk_swiggy_product_household_id_household"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["item_id"],
            ["item.id"],
            name=op.f("fk_swiggy_product_item_id_item"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_swiggy_product")),
        sa.UniqueConstraint(
            "household_id", "name_key", name=op.f("uq_swiggy_product_household_id")
        ),
    )
    with op.batch_alter_table("swiggy_product", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_swiggy_product_household_id"), ["household_id"], unique=False
        )
        batch_op.create_index(batch_op.f("ix_swiggy_product_item_id"), ["item_id"], unique=False)

    with op.batch_alter_table("purchase_line", schema=None) as batch_op:
        batch_op.add_column(sa.Column("packs", sa.Double(), nullable=True))
        batch_op.alter_column("price_paise", existing_type=sa.INTEGER(), nullable=True)


def downgrade() -> None:
    # Unpriced lines (from Swiggy order history) count as 0; the purchase total is unchanged.
    op.execute("UPDATE purchase_line SET price_paise = 0 WHERE price_paise IS NULL")
    with op.batch_alter_table("purchase_line", schema=None) as batch_op:
        batch_op.alter_column("price_paise", existing_type=sa.INTEGER(), nullable=False)
        batch_op.drop_column("packs")

    with op.batch_alter_table("swiggy_product", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_swiggy_product_item_id"))
        batch_op.drop_index(batch_op.f("ix_swiggy_product_household_id"))

    op.drop_table("swiggy_product")
    with op.batch_alter_table("swiggy_checkout", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_swiggy_checkout_purchase_id"))
        batch_op.drop_index(batch_op.f("ix_swiggy_checkout_household_id"))

    op.drop_table("swiggy_checkout")
    with op.batch_alter_table("swiggy_login", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_swiggy_login_household_id"))

    op.drop_table("swiggy_login")
    op.drop_table("swiggy_account")
    op.drop_table("swiggy_oauth_client")
