"""add_producer_vocadb_profile

Revision ID: 3f7b1d92a6c4
Revises: a1b2c3d4e5f6
Create Date: 2026-12-14 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "3f7b1d92a6c4"
down_revision: str | Sequence[str] | None = "a1b2c3d4e5f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("producers") as batch_op:
        batch_op.add_column(sa.Column("vocadb_data", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("vocadb_synced_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("producers") as batch_op:
        batch_op.drop_column("vocadb_synced_at")
        batch_op.drop_column("vocadb_data")
