"""VocaDB artist profiles cached on producer rows, refreshed weekly."""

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


def get_producer_profile(
    db: Session, producer: models.Producer
) -> dict[str, Any] | None:
    """Returns the producer's VocaDB profile, refreshing it after a week."""
    synced_at = producer.vocadb_synced_at
    if synced_at is None or _utcnow() - synced_at >= PROFILE_TTL:
        try:
            fetched: Any = vocadb.fetch_artist(producer.name)
        except Exception:
            logger.exception(
                "VocaDB fetch failed for producer %s; keeping previous cache",
                producer.name,
            )
            fetched = _FAILED
        if fetched is not _FAILED:
            # Stamped even on a genuine no-match (fetched is None), so unknown
            # producers retry weekly — but transport failures above never
            # stamp, so an outage can't poison the cache for a week.
            producer.vocadb_data = json.dumps(fetched)
            producer.vocadb_synced_at = _utcnow()
            db.commit()
    if not producer.vocadb_data:
        return None
    try:
        profile: dict[str, Any] = json.loads(producer.vocadb_data)
    except ValueError:
        logger.warning("Discarding corrupt VocaDB cache for producer %s", producer.id)
        return None
    if not isinstance(profile, dict):
        return None
    if isinstance(profile.get("description"), str):
        # Plain `description` stays markdown text for JSON-LD/meta; the
        # template renders this escaped, linkified copy instead.
        profile["description_html"] = _linkify(profile["description"])
    return profile


def _get_db_session() -> Session:
    return SessionLocal()


def refresh_stale_profiles(limit: int = 40, delay: float = 0.25) -> int:
    """Cron backfill/refresh of the oldest stale producer profiles.

    Runs a bounded batch per invocation (the daily scrape cron), oldest
    `vocadb_synced_at` first, committing per producer — so a serverless
    timeout mid-batch just resumes next run, and the polite `delay` keeps
    the request rate gentle. The default batch is sized for a 60s
    serverless invocation (~0.7s per producer: 2 requests + delay).
    Returns how many producers were attempted.
    """
    db = _get_db_session()
    try:
        cutoff = _utcnow() - PROFILE_TTL
        stale = (
            db.query(models.Producer)
            .filter(
                or_(
                    models.Producer.vocadb_synced_at.is_(None),
                    models.Producer.vocadb_synced_at < cutoff,
                )
            )
            .order_by(models.Producer.vocadb_synced_at.asc().nulls_first())
            .limit(limit)
            .all()
        )
        for producer in stale:
            get_producer_profile(db, producer)
            if delay:
                time.sleep(delay)
        return len(stale)
    finally:
        db.close()
