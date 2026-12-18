"""add_track_tags

Revision ID: f1a4c7d2e9b0
Revises: e8f3a1c6b2d4
Create Date: 2026-12-17 10:00:00.000000
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f1a4c7d2e9b0"
down_revision: str | Sequence[str] | None = "e8f3a1c6b2d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "track_tags",
        sa.Column(
            "track_id",
            sa.Integer(),
            sa.ForeignKey("tracks.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("tag", sa.String(), primary_key=True),
    )
    op.create_index("ix_track_tags_tag", "track_tags", ["tag"])

    # Backfill from already cached VocaDB song data.
    conn = op.get_bind()
    rows = conn.execute(
        sa.text("SELECT id, vocadb_data FROM tracks WHERE vocadb_data IS NOT NULL")
    ).all()
    tag_rows = []
    for track_id, data in rows:
        try:
            parsed = json.loads(data)
        except (TypeError, ValueError):
            continue
        if not isinstance(parsed, dict):
            continue
        tags = parsed.get("tags")
        if not isinstance(tags, list):
            continue
        seen = {tag for tag in tags if isinstance(tag, str) and tag}
        tag_rows.extend({"track_id": track_id, "tag": tag} for tag in sorted(seen))
    if tag_rows:
        op.bulk_insert(
            sa.table(
                "track_tags",
                sa.column("track_id", sa.Integer()),
                sa.column("tag", sa.String()),
            ),
            tag_rows,
        )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_track_tags_tag", table_name="track_tags")
    op.drop_table("track_tags")
