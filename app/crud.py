import re
from datetime import datetime, timedelta, timezone
from math import exp
from statistics import median

from sqlalchemy import and_, desc, distinct, func, nullslast, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, contains_eager, joinedload
from sqlalchemy.sql.expression import exists

from app import models, schemas
from app.auth import get_password_hash

# Columns the UI may sort by. Anything else in the query string is ignored so a
# stray sort_by value cannot reach getattr() and crash the query builder.
SORTABLE_COLUMNS = frozenset(
    {"rank", "title", "producer", "voicebank", "published_date", "image_url", "id"}
)


def _apply_text_filters(
    query,
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    locale: str = "en",
):
    """Apply the title/producer/voicebank filters shared by every track query."""
    if title_filter:
        term = f"%{title_filter}%"
        query = query.filter(
            or_(
                models.Track.title.ilike(term),
                models.Track.title_jp.ilike(term),
            )
        )
    for column, jp_column, value in (
        (models.Track.producer, models.Track.producer_jp, producer_filter),
        (models.Track.voicebank, models.Track.voicebank_jp, voicebank_filter),
    ):
        if not value:
            continue
        term = f"%{value}%"
        if locale == "ja":
            query = query.filter(or_(column.ilike(term), jp_column.ilike(term)))
        else:
            query = query.filter(column.ilike(term))
    return query


def get_track_by_link(db: Session, link: str):
    return db.query(models.Track).filter(models.Track.link == link).first()


def get_track_for_user(db: Session, track_id: int, user_id: int | None = None):
    """A single track with the viewer's rating eagerly loaded (track page)."""
    return (
        db.query(models.Track)
        .outerjoin(
            models.Rating,
            and_(
                models.Rating.track_id == models.Track.id,
                models.Rating.user_id == user_id,
            ),
        )
        .options(contains_eager(models.Track.ratings))
        .filter(models.Track.id == track_id)
        .first()
    )


def _previous_rank_subquery(db: Session):
    """Rank from the snapshot before the latest one (snapshots are written post-scrape)."""
    return (
        db.query(models.RankHistory.rank)
        .filter(models.RankHistory.track_id == models.Track.id)
        .order_by(models.RankHistory.recorded_at.desc(), models.RankHistory.id.desc())
        .offset(1)
        .limit(1)
        .correlate(models.Track)
        .scalar_subquery()
    )


def _apply_sort(query, sort_by, sort_dir, default_order, sub_rank=None):
    """Order by a whitelisted column, or by rank change, or by the caller's default."""
    if sort_by == "rank_change" and sub_rank is not None:
        movers = func.abs(func.coalesce(sub_rank - models.Track.rank, 0))
        return query.order_by(movers.desc() if sort_dir != "asc" else movers.asc())
    if sort_by in SORTABLE_COLUMNS:
        column = getattr(models.Track, sort_by)
        return query.order_by(column.desc() if sort_dir == "desc" else column.asc())
    return query.order_by(default_order)


# Collaboration separators in producer/voicebank credits: "A × B", "A＆B",
# "A & B". Deliberately NOT "feat." (featured vocalist, not a co-producer),
# "+", or the word "and" (part of names like "Aiobahn +81").
_COLLAB_RE = re.compile(r"\s*(?:×|＆)\s*|\s+&\s+|^\s*&\s+")


def _collab_pairs(segment: str, segment_jp: str | None) -> list[tuple[str, str | None]]:
    """Expands one comma segment into (name, name_jp) pairs to link.

    A collaboration credit ("picco × D.watt(IOSYS)") links both the combo
    entity itself and each individual part, so collab tracks appear on the
    individual producers' pages too. Japanese parts zip by index only when
    their count matches the English parts; otherwise parts get no name_jp.
    """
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


def _sync_track_relationships(db: Session, db_track: models.Track):
    """Syncs many-to-many relationships for a track based on its producer/voicebank strings."""
    # Sync Producers
    if db_track.producer:
        p_en = [p.strip() for p in db_track.producer.split(",")]
        p_jp = (
            [p.strip() for p in db_track.producer_jp.split(",")]
            if db_track.producer_jp
            else []
        )

        producers = []
        seen: set[str] = set()
        for i, segment in enumerate(p_en):
            if not segment:
                continue
            segment_jp = p_jp[i] if i < len(p_jp) else None
            for name, name_jp in _collab_pairs(segment, segment_jp):
                if name in seen:
                    continue
                seen.add(name)
                producer = (
                    db.query(models.Producer)
                    .filter(models.Producer.name == name)
                    .first()
                )
                if not producer:
                    producer = models.Producer(name=name, name_jp=name_jp)
                    db.add(producer)
                    db.flush()
                producers.append(producer)
        db_track.producers = producers

    # Sync Voicebanks
    if db_track.voicebank:
        v_en = [v.strip() for v in db_track.voicebank.split(",")]
        v_jp = (
            [v.strip() for v in db_track.voicebank_jp.split(",")]
            if db_track.voicebank_jp
            else []
        )

        voicebanks = []
        seen_v: set[str] = set()
        for i, segment in enumerate(v_en):
            if not segment:
                continue
            segment_jp = v_jp[i] if i < len(v_jp) else None
            for name, name_jp in _collab_pairs(segment, segment_jp):
                if name in seen_v:
                    continue
                seen_v.add(name)
                voicebank = (
                    db.query(models.Voicebank)
                    .filter(models.Voicebank.name == name)
                    .first()
                )
                if not voicebank:
                    voicebank = models.Voicebank(name=name, name_jp=name_jp)
                    db.add(voicebank)
                    db.flush()
                voicebanks.append(voicebank)
        db_track.voicebanks = voicebanks


def create_track(db: Session, track: dict):
    db_track = models.Track(**track)
    db.add(db_track)
    db.flush()
    _sync_track_relationships(db, db_track)
    db.commit()
    db.refresh(db_track)
    return db_track


def update_track(db: Session, db_track: models.Track, track: dict):
    for key, value in track.items():
        setattr(db_track, key, value)
    _sync_track_relationships(db, db_track)
    db.commit()
    db.refresh(db_track)
    return db_track


def get_tracks(
    db: Session,
    user_id: int | None = None,
    skip: int = 0,
    limit: int = 300,
    rated_filter: str | None = None,
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    tag_filter: str | None = None,
    sort_by: str | None = None,
    sort_dir: str = "asc",
    rank_filter: str = "ranked",
    exact_rating_filter: int | None = None,
    locale: str = "en",
) -> list[models.Track]:
    # Optimized subquery for checking if track is in ANY of the current user's playlists
    playlist_exists = (
        exists()
        .where(models.PlaylistTrack.track_id == models.Track.id)
        .where(models.Playlist.id == models.PlaylistTrack.playlist_id)
        .where(models.Playlist.user_id == user_id)
    )

    query = db.query(
        models.Track,
        playlist_exists.label("is_in_playlist"),
    )

    # Subquery for previous rank: the latest RankHistory record is the rank as of
    # the previous scrape (a snapshot is taken before ranks are overwritten).
    sub_rank = _previous_rank_subquery(db)
    query = query.add_columns(sub_rank.label("previous_rank"))

    if rank_filter == "ranked":
        query = query.filter(models.Track.rank.isnot(None))
    elif rank_filter == "unranked":
        query = query.filter(models.Track.rank.is_(None))

    if title_filter:
        search_term = f"%{title_filter}%"
        query = query.filter(
            or_(
                models.Track.title.ilike(search_term),
                models.Track.title_jp.ilike(search_term),
            )
        )

    # Always outerjoin the current user's rating so we can display it and sort by it
    # without redundant queries (N+1 problem) or incorrect cross-user results.
    query = query.outerjoin(
        models.Rating,
        and_(
            models.Rating.track_id == models.Track.id, models.Rating.user_id == user_id
        ),
    ).options(contains_eager(models.Track.ratings))

    query = _apply_text_filters(
        query,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        locale=locale,
    )

    if tag_filter:
        query = query.filter(
            models.Track.track_tags.any(models.TrackTag.tag == tag_filter)
        )

    if exact_rating_filter is not None:
        query = query.filter(models.Rating.rating == exact_rating_filter)
    elif rated_filter == "rated":
        query = query.filter(models.Rating.id.isnot(None))
    elif rated_filter == "unrated":
        query = query.filter(models.Rating.id.is_(None))

    if sort_by == "rating":
        rating_column = models.Rating.rating
        query = query.order_by(
            nullslast(
                rating_column.desc() if sort_dir == "desc" else rating_column.asc()
            )
        )
    else:
        default_order = (
            models.Track.published_date.desc()
            if rank_filter == "unranked"
            else models.Track.rank.asc()
        )
        query = _apply_sort(
            query,
            sort_by,
            sort_dir,
            default_order,
            sub_rank=sub_rank,
        )

    results = query.offset(skip).limit(limit).all()

    final_tracks = []
    for track, is_in_playlist, previous_rank in results:
        track.is_in_playlist = is_in_playlist
        track.previous_rank = previous_rank

        # Calculate rank change
        # rank 1 is better than rank 3.
        # change = previous - current.
        # Example: was 5, now 3. Change is 5 - 3 = +2 (Up)
        # Example: was 3, now 5. Change is 3 - 5 = -2 (Down)
        # rank_change_label: "up", "down", "same", "new", or "" (unranked)
        track.rank_change = 0
        track.rank_change_label = ""
        if track.rank is not None:
            if track.previous_rank is None:
                track.rank_change_label = "new"
            else:
                track.rank_change = track.previous_rank - track.rank
                if track.rank_change > 0:
                    track.rank_change_label = "up"
                elif track.rank_change < 0:
                    track.rank_change_label = "down"
                else:
                    track.rank_change_label = "same"

        final_tracks.append(track)

    return final_tracks


def get_tracks_count(
    db: Session,
    user_id: int | None = None,
    rated_filter: str | None = None,
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    tag_filter: str | None = None,
    rank_filter: str = "ranked",
    exact_rating_filter: int | None = None,
    locale: str = "en",
) -> int:
    query = db.query(func.count(distinct(models.Track.id)))

    if rank_filter == "ranked":
        query = query.filter(models.Track.rank.isnot(None))
    elif rank_filter == "unranked":
        query = query.filter(models.Track.rank.is_(None))

    if title_filter:
        search_term = f"%{title_filter}%"
        query = query.filter(
            or_(
                models.Track.title.ilike(search_term),
                models.Track.title_jp.ilike(search_term),
            )
        )

    query = _apply_text_filters(
        query,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        locale=locale,
    )

    if tag_filter:
        query = query.filter(
            models.Track.track_tags.any(models.TrackTag.tag == tag_filter)
        )

    # Apply the same rating filters as get_tracks for consistent counting
    if exact_rating_filter is not None or rated_filter in ["rated", "unrated"]:
        query = query.outerjoin(
            models.Rating,
            and_(
                models.Rating.track_id == models.Track.id,
                models.Rating.user_id == user_id,
            ),
        )

        if exact_rating_filter is not None:
            query = query.filter(models.Rating.rating == exact_rating_filter)
        elif rated_filter == "rated":
            query = query.filter(models.Rating.id.isnot(None))
        elif rated_filter == "unrated":
            query = query.filter(models.Rating.id.is_(None))

    result = query.scalar()
    return int(result or 0)


def get_tag_counts(db: Session) -> list[tuple[str, int]]:
    """Count how many cached tracks carry each VocaDB tag, most used first."""
    rows = (
        db.query(models.TrackTag.tag, func.count(models.TrackTag.track_id))
        .group_by(models.TrackTag.tag)
        .order_by(func.count(models.TrackTag.track_id).desc(), models.TrackTag.tag)
        .all()
    )
    return [(tag, int(count)) for tag, count in rows]


def tag_exists(db: Session, tag: str) -> bool:
    return (
        db.query(models.TrackTag.track_id).filter(models.TrackTag.tag == tag).first()
        is not None
    )


def _recently_added_base_query(
    db: Session,
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    locale: str = "en",
):
    query = db.query(models.Track)

    # Filter for tracks published within the last month
    one_month_ago = datetime.now() - timedelta(days=30)
    query = query.filter(models.Track.published_date >= one_month_ago)

    return _apply_text_filters(
        query,
        title_filter=title_filter,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        locale=locale,
    )


def get_recently_added_tracks(
    db: Session,
    skip: int = 0,
    limit: int = 300,
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    locale: str = "en",
    user_id: int | None = None,
):
    query = _recently_added_base_query(
        db,
        title_filter=title_filter,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        locale=locale,
    )

    # Eagerly load the current user's rating with the tracks so template
    # access to track.ratings does not issue one query per row (N+1).
    query = query.outerjoin(
        models.Rating,
        and_(
            models.Rating.track_id == models.Track.id,
            models.Rating.user_id == user_id,
        ),
    ).options(contains_eager(models.Track.ratings))

    query = query.order_by(models.Track.published_date.desc())

    return query.offset(skip).limit(limit).all()


def get_recently_added_tracks_count(
    db: Session,
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    locale: str = "en",
) -> int:
    query = _recently_added_base_query(
        db,
        title_filter=title_filter,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        locale=locale,
    )

    return query.count()


def get_track_rank_history(db: Session, track_id: int) -> list[dict]:
    """Return rank history for a track as a list of {date, rank} dicts, oldest first.

    Includes all scrape dates — rank is ``None`` on dates the track was not on the chart,
    so the frontend can render unranked periods as gaps in the line.
    """
    # All scrape dates across every track (the global timeline)
    scrape_dates = [
        r[0]
        for r in db.query(models.RankHistory.recorded_at)
        .distinct()
        .order_by(models.RankHistory.recorded_at.asc())
        .all()
    ]
    if not scrape_dates:
        return []

    # This track's rank entries keyed by date
    rows = (
        db.query(models.RankHistory)
        .filter(models.RankHistory.track_id == track_id)
        .all()
    )
    rank_by_date: dict[str, int] = {}
    for r in rows:
        rank_by_date[r.recorded_at.strftime("%Y-%m-%d")] = r.rank

    return [
        {
            "date": d.strftime("%Y-%m-%d"),
            "rank": rank_by_date.get(d.strftime("%Y-%m-%d")),
        }
        for d in scrape_dates
    ]


def _rank_baseline(db: Session, cutoff: datetime) -> dict[int, int]:
    """Rank of every track in the latest snapshot on or before ``cutoff``."""
    latest = (
        db.query(
            models.RankHistory.track_id.label("track_id"),
            func.max(models.RankHistory.recorded_at).label("recorded_at"),
        )
        .filter(models.RankHistory.recorded_at <= cutoff)
        .group_by(models.RankHistory.track_id)
        .subquery()
    )
    rows = (
        db.query(models.RankHistory.track_id, models.RankHistory.rank)
        .join(
            latest,
            and_(
                models.RankHistory.track_id == latest.c.track_id,
                models.RankHistory.recorded_at == latest.c.recorded_at,
            ),
        )
        .all()
    )
    return {track_id: rank for track_id, rank in rows}


def get_chart_movers(db: Session, days: int, limit: int = 20) -> dict[str, list]:
    """Biggest rises/falls, new entries and drop-outs over the last ``days``."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    baseline = _rank_baseline(db, cutoff)

    current = db.query(models.Track).filter(models.Track.rank.isnot(None)).all()
    current_ids = {track.id for track in current}
    dropped_ids = [track_id for track_id in baseline if track_id not in current_ids]
    dropped_tracks = (
        db.query(models.Track).filter(models.Track.id.in_(dropped_ids)).all()
        if dropped_ids
        else []
    )

    rises: list[tuple[models.Track, int]] = []
    falls: list[tuple[models.Track, int]] = []
    new_entries: list[models.Track] = []
    for track in current:
        previous = baseline.get(track.id)
        if track.rank is None:
            continue
        if previous is None:
            new_entries.append(track)
        elif previous != track.rank:
            delta = previous - track.rank
            (rises if delta > 0 else falls).append((track, delta))

    rises.sort(key=lambda item: (-item[1], item[0].rank))
    falls.sort(key=lambda item: (item[1], item[0].rank))
    new_entries.sort(key=lambda track: track.rank)
    dropped = sorted(
        ((track, baseline[track.id]) for track in dropped_tracks),
        key=lambda item: (item[1], item[0].title),
    )
    return {
        "rises": rises[:limit],
        "falls": falls[:limit],
        "new": new_entries[:limit],
        "dropped": dropped[:limit],
    }


def get_new_tracks(
    db: Session, limit: int = 50, producer_id: int | None = None
) -> list[tuple[models.Track, datetime]]:
    """Tracks first seen on the chart, newest first, optionally for one producer."""
    first_seen = (
        db.query(
            models.RankHistory.track_id.label("track_id"),
            func.min(models.RankHistory.recorded_at).label("first_seen"),
        )
        .group_by(models.RankHistory.track_id)
        .subquery()
    )
    query = db.query(models.Track, first_seen.c.first_seen).join(
        first_seen, first_seen.c.track_id == models.Track.id
    )
    if producer_id is not None:
        query = query.join(
            models.track_producers, models.track_producers.c.track_id == models.Track.id
        ).filter(models.track_producers.c.producer_id == producer_id)
    rows = (
        query.order_by(first_seen.c.first_seen.desc(), models.Track.id.desc())
        .limit(limit)
        .all()
    )
    return [(track, seen) for track, seen in rows]


def create_rating(
    db: Session, track_id: int, user_id: int, rating: float, notes: str | None = None
):
    if rating < 1 or rating > 10:
        raise ValueError("Rating must be between 1 and 10.")

    db_rating = (
        db.query(models.Rating)
        .filter(
            models.Rating.track_id == track_id, models.Rating.user_id == user_id
        )  # Filter by user_id
        .first()
    )
    if db_rating:
        db_rating.rating = rating
        db_rating.notes = notes
    else:
        db_rating = models.Rating(
            track_id=track_id, user_id=user_id, rating=rating
        )  # Store user_id
        db.add(db_rating)
    try:
        db.commit()
    except IntegrityError:
        # Handle rare race condition where duplicate row is created concurrently.
        db.rollback()
        db_rating = (
            db.query(models.Rating)
            .filter(
                models.Rating.track_id == track_id, models.Rating.user_id == user_id
            )
            .first()
        )
        if db_rating:
            db_rating.rating = rating
            db_rating.notes = notes
            db.commit()
    db.refresh(db_rating)
    return db_rating


def delete_rating(db: Session, track_id: int, user_id: int):
    db_rating = (
        db.query(models.Rating)
        .filter(
            models.Rating.track_id == track_id, models.Rating.user_id == user_id
        )  # Filter by user_id
        .first()
    )
    if db_rating:
        db.delete(db_rating)
        db.commit()


def get_rating_statistics(db: Session, user_id: int, locale: str = "en"):
    all_ratings_query = (
        db.query(models.Rating.rating).filter(models.Rating.user_id == user_id).all()
    )
    if not all_ratings_query:
        # Return default structure if no ratings exist
        return {
            "total_ratings": 0,
            "average_rating": 0,
            "median_rating": 0,
            "top_producers": [],
            "top_voicebanks": [],
            "rating_distribution": {},
        }

    all_ratings_values = [r for (r,) in all_ratings_query]
    total_ratings = len(all_ratings_values)
    global_avg_rating = sum(all_ratings_values) / total_ratings
    MINIMUM_RATINGS_FOR_FAVORITE = 3

    def get_top_entities(
        model_class, junction_table, entity_id_col, name_attr, name_jp_attr
    ):
        name_col = getattr(model_class, name_jp_attr if locale == "ja" else name_attr)

        query = (
            db.query(
                name_col.label("name"),
                func.avg(models.Rating.rating).label("avg_rating"),
                func.count(models.Rating.rating).label("count"),
            )
            .join(junction_table, entity_id_col == model_class.id)
            .join(models.Rating, models.Rating.track_id == junction_table.c.track_id)
            .filter(models.Rating.user_id == user_id)
            .group_by(model_class.id, name_col)
            .having(func.count(models.Rating.rating) >= MINIMUM_RATINGS_FOR_FAVORITE)
        )

        results = query.all()
        scored = []
        for row in results:
            v = row.count
            R = row.avg_rating
            score = ((v * R) + (MINIMUM_RATINGS_FOR_FAVORITE * global_avg_rating)) / (
                v + MINIMUM_RATINGS_FOR_FAVORITE
            )
            scored.append(
                {
                    "name": row.name,
                    "avg_rating": round(float(R), 2),
                    "score": float(score),
                }
            )
        return sorted(scored, key=lambda x: x["score"], reverse=True)[:10]

    top_producers = get_top_entities(
        models.Producer,
        models.track_producers,
        models.track_producers.c.producer_id,
        "name",
        "name_jp",
    )
    top_voicebanks = get_top_entities(
        models.Voicebank,
        models.track_voicebanks,
        models.track_voicebanks.c.voicebank_id,
        "name",
        "name_jp",
    )

    median_rating = median(all_ratings_values)

    distribution_query = (
        db.query(models.Rating.rating, func.count(models.Rating.rating).label("count"))
        .filter(models.Rating.user_id == user_id)
        .group_by(models.Rating.rating)
        .order_by(desc(models.Rating.rating))
        .all()
    )
    rating_distribution = {rating: count for rating, count in distribution_query}

    return {
        "total_ratings": total_ratings,
        "average_rating": round(global_avg_rating, 2),
        "median_rating": median_rating,
        "top_producers": top_producers,
        "top_voicebanks": top_voicebanks,
        "rating_distribution": rating_distribution,
    }


def create_update_log(db: Session):
    db_update_log = models.UpdateLog()
    db.add(db_update_log)
    db.commit()
    db.refresh(db_update_log)
    return db_update_log


def get_last_update_time(db: Session):
    return (
        db.query(models.UpdateLog).order_by(models.UpdateLog.updated_at.desc()).first()
    )


def get_playlist(db: Session, playlist_id: int) -> models.Playlist | None:
    """Gets a single playlist by its ID, eagerly loading the tracks in their correct order."""
    return (
        db.query(models.Playlist)
        .filter(models.Playlist.id == playlist_id)
        .options(
            joinedload(models.Playlist.playlist_tracks).joinedload(
                models.PlaylistTrack.track
            )
        )
        .first()
    )


def get_playlists(db: Session, user_id: int) -> list[models.Playlist]:
    """Gets a list of all playlists for a specific user."""
    return (
        db.query(models.Playlist)
        .filter(models.Playlist.user_id == user_id)
        .order_by(models.Playlist.name)
        .all()
    )


def create_playlist(
    db: Session, user_id: int, playlist: schemas.PlaylistCreate
) -> models.Playlist:
    """Creates a new playlist."""
    db_playlist = models.Playlist(
        user_id=user_id,
        name=playlist.name,
        description=playlist.description,
        is_public=playlist.is_public,
    )
    db.add(db_playlist)
    db.commit()
    db.refresh(db_playlist)
    return db_playlist


def delete_playlist(db: Session, playlist_id: int, user_id: int) -> bool:
    """Deletes a playlist by its ID."""
    db_playlist = (
        db.query(models.Playlist).filter_by(id=playlist_id, user_id=user_id).first()
    )
    if db_playlist:
        db.delete(db_playlist)
        db.commit()
        return True
    return False


def update_playlist(
    db: Session,
    playlist_id: int,
    user_id: int,
    name: str,
    description: str | None,
    is_public: bool = True,
) -> models.Playlist | None:
    """Updates a playlist's name and description."""
    db_playlist = (
        db.query(models.Playlist).filter_by(id=playlist_id, user_id=user_id).first()
    )
    if db_playlist:
        db_playlist.name = name
        db_playlist.description = description
        db_playlist.is_public = is_public
        db.commit()
        db.refresh(db_playlist)
    return db_playlist


def add_track_to_playlist(
    db: Session, playlist_id: int, track_id: int, user_id: int
) -> models.Playlist | None:
    """Adds a track to the end of a playlist."""
    db_playlist = (
        db.query(models.Playlist).filter_by(id=playlist_id, user_id=user_id).first()
    )
    if not db_playlist:
        return None

    # Check if the track is already in the playlist
    for pt in db_playlist.playlist_tracks:
        if pt.track_id == track_id:
            return db_playlist  # Already exists, do nothing

    # Find the next position
    next_position = len(db_playlist.playlist_tracks)

    # Create the association
    playlist_track = models.PlaylistTrack(
        playlist_id=playlist_id, track_id=track_id, position=next_position
    )
    db.add(playlist_track)
    db.commit()
    db.refresh(db_playlist)
    return db_playlist


def remove_track_from_playlist(
    db: Session, playlist_id: int, track_id: int, user_id: int
):
    """Removes a track from a playlist and re-orders the remaining tracks."""
    # First, get the playlist to ensure it belongs to the user
    db_playlist = (
        db.query(models.Playlist).filter_by(id=playlist_id, user_id=user_id).first()
    )
    if not db_playlist:
        return  # Playlist not found or not owned by user

    assoc_to_delete = (
        db.query(models.PlaylistTrack)
        .filter_by(playlist_id=playlist_id, track_id=track_id)
        .first()
    )

    if assoc_to_delete:
        deleted_position = assoc_to_delete.position
        db.delete(assoc_to_delete)

        # Update positions of subsequent tracks
        db.query(models.PlaylistTrack).filter(
            models.PlaylistTrack.playlist_id == playlist_id,
            models.PlaylistTrack.position > deleted_position,
        ).update({"position": models.PlaylistTrack.position - 1})

        db.commit()


def reorder_playlist(db: Session, playlist_id: int, track_ids: list[int], user_id: int):
    """Re-orders an entire playlist based on a new list of track IDs."""
    # First, get the playlist to ensure it belongs to the user
    db_playlist = (
        db.query(models.Playlist).filter_by(id=playlist_id, user_id=user_id).first()
    )
    if not db_playlist:
        return  # Playlist not found or not owned by user

    # This is an efficient way to update all positions at once
    for index, track_id in enumerate(track_ids):
        db.query(models.PlaylistTrack).filter_by(
            playlist_id=playlist_id, track_id=track_id
        ).update({"position": index})
    db.commit()


def export_playlists(db: Session, user_id: int) -> list[dict]:
    """Fetches all playlists for a specific user and formats them for JSON export."""
    playlists_to_export = []
    all_playlists = (
        db.query(models.Playlist)
        .filter(models.Playlist.user_id == user_id)  # Filter by user_id
        .options(
            joinedload(models.Playlist.playlist_tracks).joinedload(
                models.PlaylistTrack.track
            )
        )
        .all()
    )

    for playlist in all_playlists:
        track_links = [pt.track.link for pt in playlist.playlist_tracks if pt.track]
        playlists_to_export.append(
            {
                "name": playlist.name,
                "description": playlist.description,
                "tracks": track_links,
            }
        )
    return playlists_to_export


def export_single_playlist(db: Session, playlist_id: int, user_id: int) -> dict | None:
    """Fetches a single playlist for a specific user and formats it for JSON export."""
    playlist = (
        db.query(models.Playlist)
        .filter_by(id=playlist_id, user_id=user_id)  # Filter by user_id
        .options(
            joinedload(models.Playlist.playlist_tracks).joinedload(
                models.PlaylistTrack.track
            )
        )
        .first()
    )

    if not playlist:
        return None

    track_links = [pt.track.link for pt in playlist.playlist_tracks if pt.track]
    return {
        "name": playlist.name,
        "description": playlist.description,
        "tracks": track_links,
    }


def import_playlists(db: Session, user_id: int, data: list[dict]) -> tuple[int, int]:
    """Imports playlists for a specific user from a list of dictionaries, merging with existing data."""
    created_count = 0
    updated_count = 0

    for playlist_data in data:
        playlist_name = playlist_data.get("name")
        if not playlist_name:
            continue

        # Find existing playlist by name and user_id or create a new one
        db_playlist = (
            db.query(models.Playlist)
            .filter_by(name=playlist_name, user_id=user_id)
            .first()
        )
        if not db_playlist:
            db_playlist = models.Playlist(
                user_id=user_id,  # Store user_id
                name=playlist_name,
                description=playlist_data.get("description"),
                is_public=playlist_data.get("is_public", True),
            )
            db.add(db_playlist)
            created_count += 1
        else:
            db_playlist.is_public = playlist_data.get(
                "is_public", db_playlist.is_public
            )
            updated_count += 1

        # We need to flush to get the playlist ID if it's new
        db.flush()

        # Clear existing tracks to ensure order is correct from the import
        db.query(models.PlaylistTrack).filter_by(playlist_id=db_playlist.id).delete()

        # Add tracks from the import file
        track_links = playlist_data.get("tracks", [])
        for index, link in enumerate(track_links):
            # Find the track in the DB by its unique link
            track = db.query(models.Track).filter_by(link=link).first()
            if track:
                assoc = models.PlaylistTrack(
                    playlist_id=db_playlist.id, track_id=track.id, position=index
                )
                db.add(assoc)

    db.commit()
    return created_count, updated_count


def get_track_playlist_membership(db: Session, track_id: int, user_id: int) -> dict:
    """Checks which playlists a track belongs to for a specific user."""

    # 1. Get IDs of playlists the track is in for the current user.
    member_playlist_ids_query = (
        db.query(models.PlaylistTrack.playlist_id)
        .join(models.Playlist)
        .filter(
            models.PlaylistTrack.track_id == track_id,
            models.Playlist.user_id == user_id,
        )
    )
    member_playlist_ids = {id for (id,) in member_playlist_ids_query}

    # 2. Get all playlists for the current user.
    all_playlists = (
        db.query(models.Playlist).filter(models.Playlist.user_id == user_id).all()
    )

    # 3. Separate them into two lists.
    member_of = []
    not_member_of = []
    for p in all_playlists:
        playlist_info = {"id": p.id, "name": p.name}
        if p.id in member_playlist_ids:
            member_of.append(playlist_info)
        else:
            not_member_of.append(playlist_info)

    return {"member_of": member_of, "not_member_of": not_member_of}


def _calculate_snapshot(
    all_track_ids: list[int], limit: str, ceiling: int | None = None
) -> list[dict]:
    """Helper to calculate page numbers for a list of track IDs."""
    limit_val = len(all_track_ids)
    if limit.isdigit() and int(limit) > 0:
        limit_val = int(limit)
    # An oversized or "all" page collapses to the ceiling for anonymous callers,
    # which also caps how many ids the response can carry.
    if ceiling is not None and limit_val > ceiling:
        limit_val = ceiling
        all_track_ids = all_track_ids[:ceiling]

    snapshot = []
    if limit_val > 0:
        for i, track_id in enumerate(all_track_ids):
            page_num = (i // limit_val) + 1
            snapshot.append({"id": str(track_id), "page": page_num})
    return snapshot


def get_playlist_snapshot(
    db: Session,
    user_id: int | None = None,
    limit: str = "all",
    rated_filter: str | None = None,
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    sort_by: str | None = None,
    sort_dir: str = "asc",
    rank_filter: str = "ranked",
    exact_rating_filter: int | None = None,
    locale: str = "en",
    ceiling: int | None = None,
) -> list[dict]:
    """
    Gets a sorted list of all track IDs matching the filters,
    annotated with the page number they would appear on.
    """
    # --- 1. Build the exact same query as get_tracks, but only select the ID ---
    query = db.query(models.Track.id)

    if rank_filter == "ranked":
        query = query.filter(models.Track.rank.isnot(None))
    elif rank_filter == "unranked":
        query = query.filter(models.Track.rank.is_(None))

    if title_filter:
        search_term = f"%{title_filter}%"
        query = query.filter(
            or_(
                models.Track.title.ilike(search_term),
                models.Track.title_jp.ilike(search_term),
            )
        )

    rating_join_applied = False
    if exact_rating_filter is not None:
        query = query.join(models.Rating).filter(
            models.Rating.rating == exact_rating_filter,
            models.Rating.user_id == user_id,
        )
        rating_join_applied = True
    elif rated_filter == "rated":
        query = query.join(models.Rating).filter(models.Rating.user_id == user_id)
        rating_join_applied = True
    elif rated_filter == "unrated":
        user_ratings = select(models.Rating.track_id).where(
            models.Rating.user_id == user_id
        )
        query = query.filter(models.Track.id.notin_(user_ratings))
        rating_join_applied = False

    query = _apply_text_filters(
        query,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        locale=locale,
    )

    default_order = (
        models.Track.published_date.desc()
        if rank_filter == "unranked"
        else models.Track.rank.asc()
    )
    if sort_by == "rating":
        if not rating_join_applied:
            # Scoped to one user, else a track rated by several users is listed
            # once per rating and its page numbers are wrong.
            query = query.outerjoin(
                models.Rating,
                and_(
                    models.Rating.track_id == models.Track.id,
                    models.Rating.user_id == user_id,
                ),
            )
        rating_column = models.Rating.rating
        query = query.order_by(
            nullslast(
                rating_column.desc() if sort_dir == "desc" else rating_column.asc()
            )
        )
    else:
        query = _apply_sort(
            query,
            sort_by,
            sort_dir,
            default_order,
            sub_rank=_previous_rank_subquery(db),
        )

    # --- 2. Execute the query to get ALL matching track IDs in order ---
    all_track_ids_tuples = query.all()
    all_track_ids = [id_tuple[0] for id_tuple in all_track_ids_tuples]

    return _calculate_snapshot(all_track_ids, limit, ceiling)


def get_playlist_tracks_filtered(
    db: Session,
    playlist_id: int,
    user_id: int,
    skip: int = 0,
    limit: int = 1000,
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    sort_by: str | None = None,
    sort_dir: str = "asc",
    locale: str = "en",
):
    query = (
        db.query(models.Track)
        .join(models.PlaylistTrack)
        .join(models.Playlist)
        .filter(models.PlaylistTrack.playlist_id == playlist_id)
        .filter(models.Playlist.user_id == user_id)
        .outerjoin(
            models.Rating,
            and_(
                models.Rating.track_id == models.Track.id,
                models.Rating.user_id == user_id,
            ),
        )
        .options(contains_eager(models.Track.ratings))
    )

    if title_filter:
        search_term = f"%{title_filter}%"
        query = query.filter(
            or_(
                models.Track.title.ilike(search_term),
                models.Track.title_jp.ilike(search_term),
            )
        )

    query = _apply_text_filters(
        query,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        locale=locale,
    )

    # Default sort for playlists is their manually set position.
    query = _apply_sort(
        query,
        sort_by,
        sort_dir,
        default_order=models.PlaylistTrack.position.asc(),
    )

    tracks = query.offset(skip).limit(limit).all()
    for track in tracks:
        track.is_in_playlist = True
    return tracks


def get_playlist_tracks_count(
    db: Session,
    playlist_id: int,
    user_id: int,
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    locale: str = "en",
):
    query = (
        db.query(func.count(distinct(models.Track.id)))
        .join(models.PlaylistTrack)
        .join(models.Playlist)
        .filter(models.PlaylistTrack.playlist_id == playlist_id)
        .filter(models.Playlist.user_id == user_id)
    )

    if title_filter:
        search_term = f"%{title_filter}%"
        query = query.filter(
            or_(
                models.Track.title.ilike(search_term),
                models.Track.title_jp.ilike(search_term),
            )
        )

    query = _apply_text_filters(
        query,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        locale=locale,
    )

    return query.scalar()


def get_playlist_snapshot_for_playlist(
    db: Session,
    playlist_id: int,
    user_id: int,
    limit: str = "all",
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    sort_by: str | None = None,
    sort_dir: str = "asc",
    locale: str = "en",
    ceiling: int | None = None,
) -> list[dict]:
    """
    Gets a sorted list of all track IDs for a specific playlist,
    annotated with the page number they would appear on.
    """
    # --- 1. Build the query, starting with the playlist join ---
    query = (
        db.query(models.Track.id)
        .join(models.PlaylistTrack)
        .join(models.Playlist)
        .filter(
            models.PlaylistTrack.playlist_id == playlist_id,
            models.Playlist.user_id == user_id,
        )
    )
    # --- 2. Apply filters ---
    if title_filter:
        search_term = f"%{title_filter}%"
        query = query.filter(
            or_(
                models.Track.title.ilike(search_term),
                models.Track.title_jp.ilike(search_term),
            )
        )
    query = _apply_text_filters(
        query,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        locale=locale,
    )

    # --- 3. Apply sorting ---
    query = _apply_sort(
        query,
        sort_by,
        sort_dir,
        default_order=models.PlaylistTrack.position.asc(),
    )

    all_track_ids_tuples = query.all()
    all_track_ids = [id_tuple[0] for id_tuple in all_track_ids_tuples]

    return _calculate_snapshot(all_track_ids, limit, ceiling)


def get_recently_added_snapshot(
    db: Session,
    limit: str = "all",
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    locale: str = "en",
    ceiling: int | None = None,
) -> list[dict]:
    """
    Gets a sorted list of all track IDs for recently added tracks,
    annotated with the page number they would appear on.
    """
    query = db.query(models.Track.id)

    # Filter for tracks published within the last month
    one_month_ago = datetime.now() - timedelta(days=30)
    query = query.filter(models.Track.published_date >= one_month_ago)

    query = _apply_text_filters(
        query,
        title_filter=title_filter,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        locale=locale,
    )

    # Always sort by published_date descending for recently added
    query = query.order_by(models.Track.published_date.desc())

    all_track_ids_tuples = query.all()
    all_track_ids = [id_tuple[0] for id_tuple in all_track_ids_tuples]

    return _calculate_snapshot(all_track_ids, limit, ceiling)


def get_recommended_tracks(
    db: Session,
    user_id: int,
    locale: str = "en",
    limit: int = 25,
    recent_bias: str = "off",
) -> list[models.Track]:
    """
    Generates track recommendations based on user's rated producers and voicebanks.
    Producers have 3x the weight of voicebanks.
    """

    MINIMUM_SCORE_THRESHOLD = 0.3
    bias_weights = {"off": 0.0, "light": 0.35, "strong": 0.75}
    recency_weight = bias_weights.get(recent_bias, 0.0)
    now_utc = datetime.now(timezone.utc)

    # 1. Get average ratings for producers and voicebanks from the normalized tables
    def get_avg_ratings(model_class, junction_table, entity_id_col):
        results = (
            db.query(model_class.id, func.avg(models.Rating.rating).label("avg_rating"))
            .join(junction_table, entity_id_col == model_class.id)
            .join(models.Rating, models.Rating.track_id == junction_table.c.track_id)
            .filter(models.Rating.user_id == user_id)
            .group_by(model_class.id)
            .all()
        )
        return {row.id: float(row.avg_rating) for row in results}

    producer_avg_ratings = get_avg_ratings(
        models.Producer, models.track_producers, models.track_producers.c.producer_id
    )
    voicebank_avg_ratings = get_avg_ratings(
        models.Voicebank,
        models.track_voicebanks,
        models.track_voicebanks.c.voicebank_id,
    )

    all_ratings_query = (
        db.query(models.Rating.rating).filter(models.Rating.user_id == user_id).all()
    )
    if not all_ratings_query:
        return []

    all_ratings_values = [r for (r,) in all_ratings_query]
    global_avg_rating = sum(all_ratings_values) / len(all_ratings_values)

    # 2. Get unrated tracks with their producers and voicebanks
    unrated_tracks = (
        db.query(models.Track)
        .options(
            joinedload(models.Track.producers), joinedload(models.Track.voicebanks)
        )
        .filter(
            ~exists().where(
                and_(
                    models.Rating.track_id == models.Track.id,
                    models.Rating.user_id == user_id,
                )
            )
        )
        .all()
    )

    # 3. Calculate recommendation score for each unrated track
    track_scores = []
    producer_weight = 3
    voicebank_weight = 1

    for track in unrated_tracks:
        score = 0.0

        # Score from producers
        p_scores = [
            producer_avg_ratings[p.id] - global_avg_rating
            for p in track.producers
            if p.id in producer_avg_ratings
        ]
        if p_scores:
            score += producer_weight * (sum(p_scores) / len(p_scores))

        # Score from voicebanks
        v_scores = [
            voicebank_avg_ratings[v.id] - global_avg_rating
            for v in track.voicebanks
            if v.id in voicebank_avg_ratings
        ]
        if v_scores:
            score += voicebank_weight * (sum(v_scores) / len(v_scores))

        if recency_weight > 0 and track.published_date:
            published_dt = track.published_date
            if published_dt.tzinfo is None:
                published_dt = published_dt.replace(tzinfo=timezone.utc)
            age_days = max((now_utc - published_dt).days, 0)
            recency_score = exp(-age_days / 730)
            score += recency_weight * recency_score

        if score > MINIMUM_SCORE_THRESHOLD:
            track_scores.append((track, score))

    track_scores.sort(key=lambda x: x[1], reverse=True)
    return [track for track, _ in track_scores[:limit]]


# User CRUD operations
def get_user_by_email(db: Session, email: str) -> models.User | None:
    return db.query(models.User).filter(models.User.email == email).first()


def create_user(db: Session, user: schemas.UserCreate) -> models.User:
    import re

    hashed_password = get_password_hash(user.password)

    base_username = user.email.split("@")[0]
    cleaned_username = re.sub(r"[^a-zA-Z0-9_\-]", "", base_username)
    if not cleaned_username or len(cleaned_username) < 3:
        cleaned_username = "user"

    username = cleaned_username
    counter = 1
    while (
        db.query(models.User).filter(models.User.username.ilike(username)).first()
        is not None
    ):
        username = f"{cleaned_username}{counter}"
        counter += 1

    db_user = models.User(
        email=user.email,
        hashed_password=hashed_password,
        username=username,
        is_profile_public=False,
    )
    db.add(db_user)
    db.commit()
    db.refresh(db_user)
    return db_user


def get_user_by_username(db: Session, username: str) -> models.User | None:
    return db.query(models.User).filter(models.User.username.ilike(username)).first()


def update_user_profile(
    db: Session, user: models.User, username: str, is_profile_public: bool
) -> models.User:
    db_user = db.merge(user)
    db_user.username = username
    db_user.is_profile_public = is_profile_public
    db.commit()
    return db_user


def get_users(db: Session) -> list[models.User]:
    """Gets a list of all users."""
    return db.query(models.User).all()


def get_public_users(db: Session) -> list[models.User]:
    """Gets a list of users whose profiles are public."""
    return db.query(models.User).filter(models.User.is_profile_public).all()


def delete_user(db: Session, user_id: int) -> bool:
    """Deletes a user by ID."""
    db_user = db.query(models.User).filter(models.User.id == user_id).first()
    if db_user:
        db.delete(db_user)
        db.commit()
        return True
    return False


def update_user_admin_status(
    db: Session, user_id: int, is_admin: bool
) -> models.User | None:
    """Sets the admin status of a user."""
    db_user = db.query(models.User).filter(models.User.id == user_id).first()
    if db_user:
        db_user.is_admin = is_admin
        db.commit()
        db.refresh(db_user)
    return db_user


def get_tracks_as_of(
    db: Session,
    target_date: datetime,
    skip: int = 0,
    limit: int | None = None,
) -> list[models.Track]:
    """Get track rankings as of a specific date from rank_history.

    Args:
        db: Database session
        target_date: The date to view rankings for
        skip: Number of rows to skip (pagination offset)
        limit: Max rows to return (None means no limit)

    Returns:
        List of tracks with their historical ranks
    """
    from sqlalchemy import and_, func

    # Get the latest rank entry for each track before or on target_date
    subquery = (
        db.query(
            models.RankHistory.track_id,
            func.max(models.RankHistory.recorded_at).label("latest_date"),
        )
        .filter(models.RankHistory.recorded_at <= target_date)
        .group_by(models.RankHistory.track_id)
        .subquery()
    )

    # Join with rank_history to get the actual rank values
    tracks_with_ranks = (
        db.query(models.Track, models.RankHistory.rank)
        .join(subquery, models.Track.id == subquery.c.track_id)
        .join(
            models.RankHistory,
            and_(
                models.RankHistory.track_id == subquery.c.track_id,
                models.RankHistory.recorded_at == subquery.c.latest_date,
            ),
        )
        .filter(models.RankHistory.recorded_at <= target_date)
        .order_by(models.RankHistory.rank)
    )

    if skip:
        tracks_with_ranks = tracks_with_ranks.offset(skip)
    if limit is not None:
        tracks_with_ranks = tracks_with_ranks.limit(limit)

    # Return tracks with historical rank set
    result = []
    for track, historical_rank in tracks_with_ranks.all():
        track.rank = historical_rank  # Temporarily set rank for display
        result.append(track)

    return result


def get_tracks_as_of_count(db: Session, target_date: datetime) -> int:
    """Count distinct tracks with a rank entry on or before target_date."""
    from sqlalchemy import func

    subquery = (
        db.query(
            models.RankHistory.track_id,
            func.max(models.RankHistory.recorded_at).label("latest_date"),
        )
        .filter(models.RankHistory.recorded_at <= target_date)
        .group_by(models.RankHistory.track_id)
        .subquery()
    )

    return (
        db.query(func.count(func.distinct(models.Track.id)))
        .join(subquery, models.Track.id == subquery.c.track_id)
        .scalar()
        or 0
    )


def get_candidate_tracks(
    db: Session,
    search: str | None = None,
    limit: int = 100,
) -> list[models.Track]:
    """Tracks offered as add-candidates in the playlist editor.

    Title-ordered and capped so the editor never embeds the whole catalog.
    When ``search`` is given, matches title or producer instead.
    """
    query = db.query(models.Track)
    if search:
        term = f"%{search}%"
        query = query.filter(
            or_(
                models.Track.title.ilike(term),
                models.Track.producer.ilike(term),
            )
        )
    return query.order_by(models.Track.title.asc()).limit(limit).all()


def get_available_dates(db: Session) -> list[datetime]:
    """Get list of dates that have historical ranking data."""
    from sqlalchemy import func

    dates = (
        db.query(func.date(models.RankHistory.recorded_at).label("date"))
        .distinct()
        .order_by(func.date(models.RankHistory.recorded_at).desc())
        .all()
    )
    return [d[0] for d in dates]
