"""phone for order previews, and the stores' bills

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-26 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The phone number shown on order previews, saved once by the household
    with op.batch_alter_table("household", schema=None) as batch_op:
        batch_op.add_column(sa.Column("phone", sa.String(length=10), nullable=True))
    # The bill each store showed for a reviewed cart (fees, discount, amount to pay)
    with op.batch_alter_table("swiggy_checkout", schema=None) as batch_op:
        batch_op.add_column(sa.Column("bill", sa.JSON(), nullable=True))
    with op.batch_alter_table("zepto_order", schema=None) as batch_op:
        batch_op.add_column(sa.Column("bill", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("zepto_order", schema=None) as batch_op:
        batch_op.drop_column("bill")
    with op.batch_alter_table("swiggy_checkout", schema=None) as batch_op:
        batch_op.drop_column("bill")
    with op.batch_alter_table("household", schema=None) as batch_op:
        batch_op.drop_column("phone")
