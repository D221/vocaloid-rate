"""VocaDB artist profiles cached on producer and voicebank rows, refreshed weekly."""

import datetime
import html
import json
import logging
import re
import time
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app import models, vocadb
from app.database import SessionLocal

logger = logging.getLogger(__name__)

PROFILE_TTL = datetime.timedelta(days=7)
_FAILED = object()

_MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^\s)]+)\)")


def _linkify(text: str) -> str:
    """Escapes bio text, turning markdown links into anchors (the template
    renders the result with |safe, so everything must be escaped here)."""
    parts: list[str] = []
    pos = 0
    for match in _MARKDOWN_LINK.finditer(text):
        parts.append(html.escape(text[pos : match.start()]))
        parts.append(
            f'<a href="{html.escape(match.group(2), quote=True)}"'
            ' class="text-cyan-text hover:underline" target="_blank"'
            f' rel="noopener noreferrer">{html.escape(match.group(1))}</a>'
        )
        pos = match.end()
    parts.append(html.escape(text[pos:]))
    return "".join(parts)


def _utcnow() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _get_profile(
    db: Session, entity: models.Producer | models.Voicebank
) -> dict[str, Any] | None:
    """Returns the artist's VocaDB profile, refreshing it after a week."""
    synced_at = entity.vocadb_synced_at
    if synced_at is None or _utcnow() - synced_at >= PROFILE_TTL:
        try:
            fetched: Any = vocadb.fetch_artist(entity.name)
        except Exception:
            logger.exception(
                "VocaDB fetch failed for artist %s; keeping previous cache",
                entity.name,
            )
            fetched = _FAILED
        if fetched is not _FAILED:
            # Stamped even on a genuine no-match (fetched is None), so unknown
            # artists retry weekly — but transport failures above never
            # stamp, so an outage can't poison the cache for a week.
            entity.vocadb_data = json.dumps(fetched)
            entity.vocadb_synced_at = _utcnow()
            db.commit()
    if not entity.vocadb_data:
        return None
    try:
        profile: dict[str, Any] = json.loads(entity.vocadb_data)
    except ValueError:
        logger.warning("Discarding corrupt VocaDB cache for artist %s", entity.id)
        return None
    if not isinstance(profile, dict):
        return None
    if isinstance(profile.get("description"), str):
        # Plain `description` stays markdown text for JSON-LD/meta; the
        # template renders this escaped, linkified copy instead.
        profile["description_html"] = _linkify(profile["description"])
    return profile


def get_producer_profile(
    db: Session, producer: models.Producer
) -> dict[str, Any] | None:
    """Returns the producer's VocaDB profile, refreshing it after a week."""
    return _get_profile(db, producer)


def get_voicebank_profile(
    db: Session, voicebank: models.Voicebank
) -> dict[str, Any] | None:
    """Returns the voicebank's VocaDB profile, refreshing it after a week."""
    return _get_profile(db, voicebank)


def _get_db_session() -> Session:
    return SessionLocal()


def _stale_profile_query(
    db: Session,
    model: type[models.Producer] | type[models.Voicebank],
    cutoff: datetime.datetime,
):
    return db.query(model.id).filter(
        or_(
            model.vocadb_synced_at.is_(None),
            model.vocadb_synced_at < cutoff,
        )
    )


def count_stale_profiles() -> int:
    """Number of producer/voicebank rows whose profile cache is stale."""
    db = _get_db_session()
    try:
        cutoff = _utcnow() - PROFILE_TTL
        return sum(
            _stale_profile_query(db, model, cutoff).count()
            for model in (models.Producer, models.Voicebank)
        )
    finally:
        db.close()


def refresh_stale_profiles(
    limit: int | None = None,
    voicebank_limit: int | None = None,
    delay: float = 0.25,
    deadline: float | None = None,
) -> int:
    """Cron backfill/refresh of the oldest stale artist profiles.

    Bounded per invocation by ``deadline`` (a ``time.monotonic()`` timestamp)
    and/or fixed caps (25 producers + 5 voicebanks when no deadline is given),
    committing per artist so a serverless timeout mid-batch just resumes next
    run. The polite ``delay`` keeps the request rate gentle. Returns how many
    artists were attempted.
    """
    if deadline is None:
        limit = 25 if limit is None else limit
        voicebank_limit = 5 if voicebank_limit is None else voicebank_limit
    db = _get_db_session()
    try:
        cutoff = _utcnow() - PROFILE_TTL
        attempted = 0
        for model, cap in (
            (models.Producer, limit),
            (models.Voicebank, voicebank_limit),
        ):
            query = _stale_profile_query(db, model, cutoff).order_by(
                model.vocadb_synced_at.asc().nulls_first(),
                model.id.asc(),
            )
            if cap is not None:
                query = query.limit(cap)
            for (entity_id,) in query.all():
                if deadline is not None and time.monotonic() >= deadline:
                    return attempted
                entity = db.get(model, entity_id)
                if entity is None:
                    continue
                _get_profile(db, entity)
                attempted += 1
                # Still stale means the fetch failed (transport/HTTP error):
                # stop this run instead of hammering VocaDB.
                if entity.vocadb_synced_at is None or entity.vocadb_synced_at < cutoff:
                    return attempted
                if delay:
                    time.sleep(delay)
        return attempted
    finally:
        db.close()
