"""swiggy login chat

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-22 13:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # The Telegram chat a Swiggy login was started from, told when it finishes
    with op.batch_alter_table("swiggy_login", schema=None) as batch_op:
        batch_op.add_column(sa.Column("telegram_chat_id", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("swiggy_login", schema=None) as batch_op:
        batch_op.drop_column("telegram_chat_id")
