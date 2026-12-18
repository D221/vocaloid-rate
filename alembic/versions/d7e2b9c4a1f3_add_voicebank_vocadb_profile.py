"""add_voicebank_vocadb_profile

Revision ID: d7e2b9c4a1f3
Revises: c4d9a71e38b2
Create Date: 2026-12-15 16:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d7e2b9c4a1f3"
down_revision: str | Sequence[str] | None = "c4d9a71e38b2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("voicebanks") as batch_op:
        batch_op.add_column(sa.Column("vocadb_data", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("vocadb_synced_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("voicebanks") as batch_op:
        batch_op.drop_column("vocadb_synced_at")
        batch_op.drop_column("vocadb_data")
