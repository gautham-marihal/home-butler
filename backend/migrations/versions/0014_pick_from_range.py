"""picks from a brand's range

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-26 20:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A board of a brand's range ("magnum") has no Add all
    with op.batch_alter_table("pick", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("from_range", sa.Boolean(), server_default=sa.false(), nullable=False)
        )


def downgrade() -> None:
    with op.batch_alter_table("pick", schema=None) as batch_op:
        batch_op.drop_column("from_range")
