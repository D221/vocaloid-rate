"""link collaboration producers to tracks

Revision ID: c4d9a71e38b2
Revises: 3f7b1d92a6c4
Create Date: 2026-12-15 12:00:00.000000
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# Frozen copy of the collaboration separator logic at this revision; the
# migration must not change when app code later changes.
_COLLAB_RE = re.compile(r"\s*(?:×|＆)\s*|\s+&\s+|^\s*&\s+")

revision: str = "c4d9a71e38b2"
down_revision: str | Sequence[str] | None = "3f7b1d92a6c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _collab_pairs(segment: str, segment_jp: str | None) -> list[tuple[str, str | None]]:
    parts = [p.strip() for p in _COLLAB_RE.split(segment) if p.strip()]
    if len(parts) <= 1:
        return [(segment, segment_jp or None)]
    jp_parts = (
        [p.strip() for p in _COLLAB_RE.split(segment_jp) if p.strip()]
        if segment_jp
        else []
    )
    pairs: list[tuple[str, str | None]] = [(segment, segment_jp or None)]
    for idx, part in enumerate(parts):
        pairs.append((part, jp_parts[idx] if len(jp_parts) == len(parts) else None))
    return pairs


def _collab_names(
    value: str | None, value_jp: str | None
) -> list[tuple[str, str | None]]:
    """Splits a comma-separated credit into (name, name_jp) pairs, expanding
    collaborations into the combo plus each individual part.

    Mirrors app.crud._sync_track_relationships at this revision, but uses
    only the columns present when this migration runs.
    """
    names = [p.strip() for p in value.split(",")] if value else []
    names_jp = [p.strip() for p in value_jp.split(",")] if value_jp else []
    pairs: list[tuple[str, str | None]] = []
    seen: set[str] = set()
    for i, segment in enumerate(names):
        if not segment:
            continue
        segment_jp = names_jp[i] if i < len(names_jp) else None
        for name, name_jp in _collab_pairs(segment, segment_jp):
            if name not in seen:
                seen.add(name)
                pairs.append((name, name_jp))
    return pairs


def _sync_links(
    conn,
    entity_table: sa.Table,
    link_table: sa.Table,
    link_column: str,
    track_id: int,
    pairs: list[tuple[str, str | None]],
    name_to_id: dict[str, int],
) -> None:
    rows = []
    for name, name_jp in pairs:
        entity_id = name_to_id.get(name)
        if entity_id is None:
            conn.execute(entity_table.insert().values(name=name, name_jp=name_jp))
            entity_id = conn.execute(
                sa.select(entity_table.c.id).where(entity_table.c.name == name)
            ).scalar_one()
            name_to_id[name] = entity_id
        rows.append({"track_id": track_id, link_column: entity_id})
    conn.execute(link_table.delete().where(link_table.c.track_id == track_id))
    if rows:
        conn.execute(link_table.insert(), rows)


def upgrade() -> None:
    """Re-sync track relationships so collaboration credits
    (e.g. "picco x VOLTA") also link each individual producer."""
    conn = op.get_bind()
    metadata = sa.MetaData()
    tracks = sa.Table("tracks", metadata, autoload_with=conn)
    producers = sa.Table("producers", metadata, autoload_with=conn)
    voicebanks = sa.Table("voicebanks", metadata, autoload_with=conn)
    track_producers = sa.Table("track_producers", metadata, autoload_with=conn)
    track_voicebanks = sa.Table("track_voicebanks", metadata, autoload_with=conn)

    producer_ids: dict[str, int] = {}
    for row in conn.execute(sa.select(producers.c.name, producers.c.id)):
        producer_ids[str(row[0])] = int(row[1])
    voicebank_ids: dict[str, int] = {}
    for row in conn.execute(sa.select(voicebanks.c.name, voicebanks.c.id)):
        voicebank_ids[str(row[0])] = int(row[1])
    track_rows = conn.execute(
        sa.select(
            tracks.c.id,
            tracks.c.producer,
            tracks.c.producer_jp,
            tracks.c.voicebank,
            tracks.c.voicebank_jp,
        )
    ).all()
    for row in track_rows:
        if row.producer:
            _sync_links(
                conn,
                producers,
                track_producers,
                "producer_id",
                row.id,
                _collab_names(row.producer, row.producer_jp),
                producer_ids,
            )
        if row.voicebank:
            _sync_links(
                conn,
                voicebanks,
                track_voicebanks,
                "voicebank_id",
                row.id,
                _collab_names(row.voicebank, row.voicebank_jp),
                voicebank_ids,
            )


def downgrade() -> None:
    """No-op: part links are additive; removing them (and any part
    producers created for them) is left to manual cleanup if ever needed."""
