"""add_track_vocadb_song_cache

Revision ID: e8f3a1c6b2d4
Revises: d7e2b9c4a1f3
Create Date: 2026-12-16 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "e8f3a1c6b2d4"
down_revision: str | Sequence[str] | None = "d7e2b9c4a1f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("tracks") as batch_op:
        batch_op.add_column(sa.Column("vocadb_song_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("vocadb_data", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("vocadb_synced_at", sa.DateTime(), nullable=True))
    op.create_index("ix_tracks_vocadb_song_id", "tracks", ["vocadb_song_id"])


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_tracks_vocadb_song_id", table_name="tracks")
    with op.batch_alter_table("tracks") as batch_op:
        batch_op.drop_column("vocadb_synced_at")
        batch_op.drop_column("vocadb_data")
        batch_op.drop_column("vocadb_song_id")
