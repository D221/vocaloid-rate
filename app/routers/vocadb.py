import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app import models, vocadb
from app.dependencies import get_db, get_locale

logger = logging.getLogger(__name__)


router = APIRouter(tags=["VocaDB"])


def _lyric_sort_key(locale: str):
    """Order lyric variants for the current locale: original first, Romaji, then the other."""

    def key(lyric: dict) -> int:
        label = lyric["label"]
        preferred = "Japanese" if locale == "ja" else "English"
        other = "English" if locale == "ja" else "Japanese"
        if preferred in label:
            return 0
        if "Romaji" in label:
            return 1
        if other in label:
            return 2
        return 3

    return key


def _format_cached_lyrics(cached_lyrics, locale: str) -> list[dict[str, str]]:
    available_lyrics = []
    for lyric in cached_lyrics:
        label = lyric.language + (
            f" ({lyric.translation_type})"
            if lyric.translation_type != "Unknown"
            else ""
        )
        if lyric.translation_type == "Romanized":
            label = "Romaji"
        elif lyric.translation_type == "Translation" and lyric.language == "English":
            label = "English (Translation)"
        elif lyric.translation_type == "Original" and lyric.language == "Japanese":
            label = "Japanese (Original)"

        available_lyrics.append(
            {
                "label": label,
                "text": lyric.content,
                "source": lyric.source,
                "url": lyric.url,
                "translation_type": lyric.translation_type,
            }
        )

    available_lyrics.sort(key=_lyric_sort_key(locale))
    return available_lyrics


@router.get("/api/lyrics/{track_id}")
def get_smart_lyrics(
    track_id: int,
    db: Session = Depends(get_db),
    locale: str = Depends(get_locale),
):
    cached_lyrics = (
        db.query(models.Lyric).filter(models.Lyric.track_id == track_id).all()
    )
    if cached_lyrics:
        logger.info("Serving cached lyrics for track %s", track_id)
        return {"lyrics": _format_cached_lyrics(cached_lyrics, locale)}

    track = db.query(models.Track).filter(models.Track.id == track_id).first()
    if not track:
        raise HTTPException(status_code=404, detail="Track not found in local database")

    song_id = track.vocadb_song_id
    if not song_id:
        search_result = search_vocadb(
            track.producer.split(",")[0].strip(), track.title, track.title_jp
        )
        song_id = search_result.get("song_id")

    if not song_id:
        return {"lyrics": []}

    return get_vocadb_lyrics(song_id, track_id=track_id, db=db, locale=locale)


@router.get("/api/vocadb_artist_search")
def search_vocadb_artist(producer: str):
    url = vocadb.search_artist(producer)
    if url:
        return {"url": url}
    return {"url": None}


@router.get("/api/vocadb_search")
def search_vocadb(
    producer: str,
    title_en: str,
    title_jp: str | None = None,
    track_id: int | None = None,
    db: Session = Depends(get_db),
):
    # The stored id is the exact song: no VocaDB search needed.
    if track_id is not None:
        track = db.query(models.Track).filter(models.Track.id == track_id).first()
        if track and track.vocadb_song_id:
            return {
                "url": f"{vocadb.VOCADB_BASE}/S/{track.vocadb_song_id}",
                "song_id": track.vocadb_song_id,
            }
    return vocadb.search_song(producer, title_en, title_jp)


@router.get("/api/vocadb_lyrics/{song_id}")
def get_vocadb_lyrics(
    song_id: int,
    track_id: int | None = None,
    db: Session = Depends(get_db),
    locale: str = Depends(get_locale),
):
    if track_id:
        cached_lyrics = (
            db.query(models.Lyric).filter(models.Lyric.track_id == track_id).all()
        )
        if cached_lyrics:
            logger.info("Serving cached lyrics for track %s", track_id)
            return {"lyrics": _format_cached_lyrics(cached_lyrics, locale)}

    available_lyrics = vocadb.fetch_lyrics(song_id)
    if not available_lyrics:
        return {"lyrics": []}

    if track_id:
        for lyric_obj in available_lyrics:
            new_lyric = models.Lyric(
                track_id=track_id,
                language=lyric_obj["language"],
                translation_type=lyric_obj["translation_type"],
                source=lyric_obj["source"],
                url=lyric_obj["url"],
                content=lyric_obj["text"],
            )
            db.add(new_lyric)
        db.commit()
        logger.info("Cached %s lyrics for track %s", len(available_lyrics), track_id)

    available_lyrics.sort(key=_lyric_sort_key(locale))
    return {"lyrics": available_lyrics}
