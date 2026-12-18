"""VocaDB song data cached on tracks, resolved from each track's YouTube PV."""

import datetime
import json
import logging
import time
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app import models, vocadb
from app.database import SessionLocal

logger = logging.getLogger(__name__)

SONG_TTL = datetime.timedelta(days=30)
RELATED_TTL = datetime.timedelta(days=7)
# Short backoff after a failed related-song fetch so an outage does not slow
# every page view; unlike the 7-day success cache this expires quickly.
RELATED_FAILURE_TTL = datetime.timedelta(minutes=10)


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _set_track_tags(track: models.Track, fetched: Any) -> None:
    tags = fetched.get("tags") if isinstance(fetched, dict) else None
    if not isinstance(tags, list):
        tags = []
    unique = list(dict.fromkeys(tag for tag in tags if isinstance(tag, str) and tag))
    track.track_tags = [models.TrackTag(tag=tag) for tag in unique]


def get_song(db: Session, track: models.Track) -> dict[str, Any] | None:
    """Resolves the track's VocaDB song, refreshing it after 30 days."""
    synced_at = track.vocadb_synced_at
    if synced_at is not None and _utcnow() - synced_at < SONG_TTL:
        return track.vocadb_info

    pv_id = vocadb.youtube_video_id(track.link)
    fetched: Any
    if pv_id is None:
        # Nothing to look up: stamp it so non-YouTube rows don't hog the batch,
        # but keep any existing cache instead of overwriting it with null.
        fetched = track.vocadb_info
    else:
        try:
            fetched = vocadb.fetch_song_by_pv(pv_id)
        except Exception:
            logger.exception(
                "VocaDB song lookup failed for track %s; keeping previous cache",
                track.id,
            )
            # Transient flag so the track page can skip the related-song call
            # in the same request instead of paying a second timeout.
            track._vocadb_fetch_failed = True
            return track.vocadb_info
    # Stamped even on a genuine no-match, so unknown songs retry monthly — a
    # transport failure above never stamps, so an outage can't poison the cache.
    track.vocadb_song_id = (fetched or {}).get("song_id")
    track.vocadb_data = json.dumps(fetched)
    track.vocadb_synced_at = _utcnow()
    _set_track_tags(track, fetched)
    db.commit()
    return fetched


def get_related_songs(db: Session, track: models.Track) -> list[dict[str, Any]]:
    """VocaDB recommendations for the track page, cached for a week.

    Stored inside the track's song cache; a VocaDB outage keeps returning the
    previous list instead of blanking the page.
    """
    if not track.vocadb_song_id:
        return []
    data: dict[str, Any] = track.vocadb_info or {}
    for key, ttl in (
        ("related_synced_at", RELATED_TTL),
        ("related_failed_at", RELATED_FAILURE_TTL),
    ):
        stamp = data.get(key)
        if isinstance(stamp, str):
            try:
                if _utcnow() - datetime.datetime.fromisoformat(stamp) < ttl:
                    return data.get("related") or []
            except ValueError:
                pass
    try:
        related = vocadb.fetch_related_songs(track.vocadb_song_id)
    except Exception:
        logger.exception(
            "VocaDB related-song fetch failed for track %s; keeping previous cache",
            track.id,
        )
        data["related_failed_at"] = _utcnow().isoformat()
        track.vocadb_data = json.dumps(data)
        db.commit()
        return data.get("related") or []
    data["related"] = related
    data["related_synced_at"] = _utcnow().isoformat()
    data.pop("related_failed_at", None)
    track.vocadb_data = json.dumps(data)
    db.commit()
    return related


def _stale_songs_query(db: Session):
    cutoff = _utcnow() - SONG_TTL
    return db.query(models.Track).filter(
        or_(
            models.Track.vocadb_synced_at.is_(None),
            models.Track.vocadb_synced_at < cutoff,
        )
    )


def count_stale_songs() -> int:
    """Number of tracks whose VocaDB song cache is missing or past its TTL."""
    db = SessionLocal()
    try:
        return _stale_songs_query(db).count()
    finally:
        db.close()


def backfill_song_data(
    limit: int | None = None,
    delay: float = 0.25,
    deadline: float | None = None,
) -> int:
    """Cron batch resolving VocaDB songs for the oldest unresolved tracks.

    Bounded per invocation by ``deadline`` (a ``time.monotonic()`` timestamp)
    and/or ``limit``, and committed per track, so a serverless timeout mid-batch
    just resumes next run. Without either, legacy callers still get 10 tracks.
    Returns how many tracks were attempted.
    """
    if limit is None and deadline is None:
        limit = 10
    db = SessionLocal()
    try:
        query = (
            _stale_songs_query(db)
            .with_entities(models.Track.id)
            .order_by(
                models.Track.vocadb_synced_at.asc().nulls_first(),
                models.Track.id.asc(),
            )
        )
        if limit is not None:
            query = query.limit(limit)
        track_ids = [track_id for (track_id,) in query.all()]
        attempted = 0
        for track_id in track_ids:
            if deadline is not None and time.monotonic() >= deadline:
                break
            track = db.get(models.Track, track_id)
            if track is None:
                continue
            get_song(db, track)
            attempted += 1
            # Stop this run on a VocaDB transport failure (e.g. 429/5xx)
            # instead of hammering the API for the rest of the budget.
            if getattr(track, "_vocadb_fetch_failed", False):
                break
            if delay:
                time.sleep(delay)
        return attempted
    finally:
        db.close()
