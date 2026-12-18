import html
import logging
import re
from typing import Any
from urllib.parse import quote

logger = logging.getLogger(__name__)

VOCADB_API_BASE = "https://vocadb.net/api"
VOCADB_BASE = "https://vocadb.net"

_HTML_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
_HTML_TAG = re.compile(r"<[^>]+>")
_YOUTUBE_ID = re.compile(
    r"(?:youtube\.com/watch\?[^#]*?\bv=|youtu\.be/|youtube\.com/shorts/|youtube\.com/embed/)([A-Za-z0-9_-]{11})"
)


def youtube_video_id(url: str | None) -> str | None:
    """Returns the YouTube video id of a watch/short/youtu.be link, if any."""
    if not url:
        return None
    match = _YOUTUBE_ID.search(url)
    return match.group(1) if match else None


def _requests():
    """Import requests on first use: only VocaDB routes need it, and it
    pulls charset_normalizer (~0.1 s of import CPU) into every cold start."""
    import requests

    return requests


def search_artist(producer: str) -> str | None:
    """Searches for an artist on VocaDB and returns their URL."""
    requests = _requests()
    headers = {"Accept": "application/json"}
    try:
        url = f"{VOCADB_API_BASE}/artists?query={quote(producer)}&maxResults=1&sort=FollowerCount"
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()
        data = response.json()

        if data.get("items"):
            artist_id = data["items"][0]["id"]
            # Artist URLs on VocaDB use the /Ar/ prefix
            return f"{VOCADB_BASE}/Ar/{artist_id}"
    except requests.exceptions.RequestException:
        logger.exception("Error calling VocaDB Artist API")
    except Exception:
        logger.exception(
            "An unexpected error occurred during VocaDB artist search",
        )
    return None


def _plain_text(value: str | None) -> str | None:
    """VocaDB descriptions are HTML; keep their text and line breaks only."""
    if not value:
        return None
    text = _HTML_TAG.sub("", _HTML_BREAK.sub("\n", value))
    return html.unescape(text).strip() or None


def fetch_artist(name: str) -> dict[str, Any] | None:
    """Fetches a VocaDB artist profile (description, picture, links) by name.

    Returns None only when VocaDB has no match; transport/HTTP failures
    raise, so callers can tell "no such artist" (cacheable) from "VocaDB is
    down" (must not be cached as a miss).
    """
    requests = _requests()
    headers = {"Accept": "application/json"}
    search_url = (
        f"{VOCADB_API_BASE}/artists?query={quote(name)}&maxResults=1&sort=FollowerCount"
    )
    search_response = requests.get(search_url, headers=headers, timeout=10)
    search_response.raise_for_status()
    items = search_response.json().get("items") or []
    if not items:
        return None
    artist_id = items[0]["id"]

    detail_url = (
        f"{VOCADB_API_BASE}/artists/{artist_id}"
        "?fields=Description,MainPicture,Names,WebLinks,Tags,"
        "ArtistLinks,ArtistLinksReverse"
        "&relations=LatestAlbums"
    )
    detail_response = requests.get(detail_url, headers=headers, timeout=10)
    detail_response.raise_for_status()
    artist = detail_response.json()

    picture = artist.get("mainPicture") or {}
    # Tags come back alphabetical; keep the 10 most-used (roles like
    # "deceased" / "illustrator" surface first).
    top_tags = sorted(
        artist.get("tags") or [], key=lambda t: t.get("count") or 0, reverse=True
    )[:10]
    tags = sorted(
        name
        for t in top_tags
        if isinstance((name := (t.get("tag") or {}).get("name")), str)
    )
    links = [
        {
            "url": link["url"],
            "label": link.get("description")
            or (link.get("category") or "").removeprefix("WebLinkCategory.")
            or link["url"],
        }
        for link in artist.get("webLinks") or []
        if not link.get("disabled")
    ]
    # Artist-to-artist links both ways: circles/labels for producers, voice
    # providers/illustrators for voicebanks.
    relations: list[dict[str, Any]] = []
    seen: set[int] = set()
    for link in [
        *(artist.get("artistLinks") or []),
        *(artist.get("artistLinksReverse") or []),
    ]:
        related = link.get("artist") or {}
        if not related.get("id") or related["id"] in seen:
            continue
        seen.add(related["id"])
        relations.append(
            {
                "type": link.get("linkType") or "",
                "name": related.get("name") or "",
                "url": f"{VOCADB_BASE}/Ar/{related['id']}",
                "artist_type": related.get("artistType"),
            }
        )
    albums = [
        {
            "name": album.get("name") or "",
            "url": f"{VOCADB_BASE}/Al/{album['id']}",
            "year": (album.get("releaseDate") or {}).get("year"),
            "disc_type": album.get("discType"),
        }
        for album in ((artist.get("relations") or {}).get("latestAlbums") or [])
        if album.get("id")
    ][:8]
    return {
        "artist_id": artist_id,
        "url": f"{VOCADB_BASE}/Ar/{artist_id}",
        "description": _plain_text(artist.get("description")),
        "image_url": picture.get("urlThumb") or picture.get("urlSmallThumb"),
        "followers": (artist.get("stats") or {}).get("followerCount"),
        "tags": tags,
        "links": links,
        "relations": relations[:10],
        "albums": albums,
    }


def fetch_song_by_pv(pv_id: str) -> dict[str, Any] | None:
    """Fetches a VocaDB song by its YouTube PV id.

    Returns None only when VocaDB has no song for that PV; transport/HTTP
    failures raise, so callers can tell "no match" (cacheable) from an outage.
    """
    requests = _requests()
    headers = {"Accept": "application/json"}
    url = (
        f"{VOCADB_API_BASE}/songs/byPv?pvService=Youtube&pvId={quote(pv_id)}"
        "&fields=Tags,Albums,PVs,Artists"
    )
    response = requests.get(url, headers=headers, timeout=10)
    response.raise_for_status()
    song = response.json()
    if not song or not song.get("id"):
        return None

    top_tags = sorted(
        song.get("tags") or [], key=lambda t: t.get("count") or 0, reverse=True
    )[:8]
    tags = sorted(
        name
        for t in top_tags
        if isinstance((name := (t.get("tag") or {}).get("name")), str)
    )
    albums = [
        {
            "name": album.get("name") or "",
            "url": f"{VOCADB_BASE}/Al/{album['id']}",
            "year": (album.get("releaseDate") or {}).get("year"),
        }
        for album in (song.get("albums") or [])[:3]
        if album.get("id")
    ]
    original_pv = next(
        (
            {"service": pv.get("service") or "", "url": pv.get("url") or ""}
            for pv in song.get("pvs") or []
            if pv.get("pvType") == "Original"
            and pv.get("service") != "Youtube"
            and pv.get("url")
            and not pv.get("disabled")
        ),
        None,
    )
    return {
        "song_id": song["id"],
        "url": f"{VOCADB_BASE}/S/{song['id']}",
        "song_type": song.get("songType"),
        "tags": tags,
        "albums": albums,
        "original_pv": original_pv,
    }


_RELATED_GROUPS = (
    ("artist", "artistMatches"),
    ("like", "likeMatches"),
    ("tag", "tagMatches"),
)


def fetch_related_songs(song_id: int) -> list[dict[str, Any]]:
    """VocaDB recommendations for a song, grouped for the track page.

    Returns groups with songs by the same artists, similar songs, and songs
    sharing tags; empty when VocaDB has none.
    """
    requests = _requests()
    headers = {"Accept": "application/json"}
    response = requests.get(
        f"{VOCADB_API_BASE}/songs/{song_id}/related", headers=headers, timeout=10
    )
    response.raise_for_status()
    data = response.json() or {}

    groups: list[dict[str, Any]] = []
    for key, field in _RELATED_GROUPS:
        songs = [
            {
                "song_id": song["id"],
                "name": song.get("name") or "",
                "artist_string": song.get("artistString") or "",
                "song_type": song.get("songType"),
                "url": f"{VOCADB_BASE}/S/{song['id']}",
            }
            for song in (data.get(field) or [])[:6]
            if song.get("id") and song["id"] != song_id
        ]
        if songs:
            groups.append({"key": key, "songs": songs})
    return groups


def search_song(
    producer: str, title_en: str, title_jp: str | None = None
) -> dict[str, Any]:
    """Searches for a song on VocaDB and returns its URL and ID."""
    requests = _requests()
    headers = {"Accept": "application/json"}
    try:
        # Step 1: Find the Artist ID
        artist_search_url = f"{VOCADB_API_BASE}/artists?query={quote(producer)}&maxResults=1&sort=FollowerCount"
        artist_response = requests.get(artist_search_url, headers=headers, timeout=10)
        artist_response.raise_for_status()
        artist_data = artist_response.json()

        if not artist_data.get("items"):
            return {"url": None, "song_id": None}
        artist_id = artist_data["items"][0]["id"]

        # Step 2: Search with English title first
        song_search_url = f"{VOCADB_API_BASE}/songs?query={quote(title_en)}&songTypes=Original&artistId[]={artist_id}&maxResults=1&sort=RatingScore"
        song_response = requests.get(song_search_url, headers=headers, timeout=10)
        song_response.raise_for_status()
        song_data = song_response.json()

        # If English search fails AND we have a Japanese title, try it as a fallback
        if not song_data.get("items") and title_jp:
            logger.info(
                f"VocaDB: English search failed for '{title_en}'. Trying Japanese title '{title_jp}'."
            )
            song_search_url = f"{VOCADB_API_BASE}/songs?query={quote(title_jp)}&songTypes=Original&artistId[]={artist_id}&maxResults=1&sort=RatingScore"
            song_response = requests.get(song_search_url, headers=headers, timeout=10)
            song_response.raise_for_status()
            song_data = song_response.json()

        if song_data.get("items"):
            song = song_data["items"][0]
            song_id = song["id"]
            song_url = f"{VOCADB_BASE}/S/{song_id}"
            return {"url": song_url, "song_id": song_id}

    except requests.exceptions.RequestException:
        logger.exception("Error calling VocaDB API")
    except Exception:
        logger.exception("An unexpected error occurred during VocaDB search")

    return {"url": None, "song_id": None}


def fetch_lyrics(song_id: int) -> list[dict[str, Any]]:
    """Fetches and normalizes lyrics for a song from VocaDB."""
    requests = _requests()
    headers = {"Accept": "application/json"}
    try:
        api_url = f"{VOCADB_API_BASE}/songs/{song_id}?fields=Lyrics"
        response = requests.get(api_url, headers=headers, timeout=10)
        response.raise_for_status()
        data = response.json()

        lyrics_list = data.get("lyrics", [])
        if not lyrics_list:
            return []

        normalized_lyrics = []
        for lyric_data in lyrics_list:
            text = lyric_data.get("value", "").replace("\n", "<br>")
            culture_codes = lyric_data.get("cultureCodes", [])
            lang_code = culture_codes[0] if culture_codes else ""
            trans_type = lyric_data.get("translationType", "Unknown")

            # Map culture code to readable language name
            lang_name = "Unknown"
            if "ja" in lang_code:
                lang_name = "Japanese"
            elif "en" in lang_code:
                lang_name = "English"
            elif lang_code == "":
                lang_name = "Romaji" if trans_type == "Romanized" else "Other"

            lyric_obj = {
                "label": f"{lang_name} - {trans_type}",
                "text": text,
                "source": lyric_data.get("source", "VocaDB"),
                "url": lyric_data.get("url", ""),
                "translation_type": trans_type,
                "language": lang_name,
            }

            # Pre-save cleanup for specific labels
            if trans_type == "Romanized":
                lyric_obj["label"] = "Romaji"
            elif trans_type == "Translation" and lang_name == "English":
                lyric_obj["label"] = "English (Translation)"
            elif trans_type == "Original" and lang_name == "Japanese":
                lyric_obj["label"] = "Japanese (Original)"

            normalized_lyrics.append(lyric_obj)

        return normalized_lyrics

    except requests.exceptions.RequestException:
        logger.exception("Error fetching lyrics from VocaDB API")
    except Exception:
        logger.exception("An unexpected error occurred during lyrics fetch")

    return []
