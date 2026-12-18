import pytest
import requests

from app import vocadb


class DummyResponse:
    def __init__(self, payload, should_raise: Exception | None = None):
        self.payload = payload
        self.should_raise = should_raise

    def raise_for_status(self):
        if self.should_raise:
            raise self.should_raise

    def json(self):
        return self.payload


def test_search_artist_returns_profile_url(monkeypatch):
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout: DummyResponse({"items": [{"id": 123}]}),
    )

    result = vocadb.search_artist("Producer A")

    assert result == "https://vocadb.net/Ar/123"


def test_search_artist_returns_none_on_request_failure(monkeypatch):
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout: DummyResponse(
            {},
            requests.exceptions.RequestException("boom"),
        ),
    )

    assert vocadb.search_artist("Producer A") is None


def test_search_song_uses_japanese_fallback(monkeypatch):
    responses = iter(
        [
            DummyResponse({"items": [{"id": 55}]}),
            DummyResponse({"items": []}),
            DummyResponse({"items": [{"id": 777}]}),
        ]
    )
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout: next(responses),
    )

    result = vocadb.search_song("Producer A", "English Title", "Japanese Title")

    assert result == {"url": "https://vocadb.net/S/777", "song_id": 777}


def test_search_song_returns_empty_when_artist_missing(monkeypatch):
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout: DummyResponse({"items": []}),
    )

    assert vocadb.search_song("Producer A", "Title") == {"url": None, "song_id": None}


def test_fetch_lyrics_normalizes_labels_and_line_breaks(monkeypatch):
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout: DummyResponse(
            {
                "lyrics": [
                    {
                        "value": "a\nb",
                        "cultureCodes": ["ja"],
                        "translationType": "Original",
                        "source": "VocaDB",
                        "url": "https://vocadb.net/lyrics/1",
                    },
                    {
                        "value": "romaji",
                        "cultureCodes": [],
                        "translationType": "Romanized",
                        "source": "VocaDB",
                        "url": "https://vocadb.net/lyrics/2",
                    },
                ]
            }
        ),
    )

    lyrics = vocadb.fetch_lyrics(1)

    assert lyrics[0]["label"] == "Japanese (Original)"
    assert lyrics[0]["text"] == "a<br>b"
    assert lyrics[1]["label"] == "Romaji"


def test_fetch_lyrics_returns_empty_on_failure(monkeypatch):
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout: DummyResponse(
            {},
            requests.exceptions.RequestException("boom"),
        ),
    )

    assert vocadb.fetch_lyrics(1) == []


def test_fetch_artist_returns_normalized_profile(monkeypatch):
    responses = iter(
        [
            DummyResponse({"items": [{"id": 42}]}),
            DummyResponse(
                {
                    "name": "Producer A",
                    "description": "<p>Vocaloid producer<br />since 2009</p>",
                    "mainPicture": {"urlThumb": "https://vocadb.net/img/42.jpg"},
                    "stats": {"followerCount": 1200},
                    "tags": [
                        {"tag": {"name": "rare"}, "count": 1},
                        {"tag": {"name": "deceased"}, "count": 21},
                        {"tag": {"name": "illustrator"}, "count": 2},
                    ],
                    "webLinks": [
                        {
                            "url": "https://example.com",
                            "category": "WebLinkCategory.Official",
                            "disabled": False,
                        },
                        {
                            "url": "https://disabled.example",
                            "category": "WebLinkCategory.Official",
                            "disabled": True,
                        },
                    ],
                    "artistLinks": [
                        {
                            "linkType": "Label",
                            "artist": {"id": 25, "name": "Crypton"},
                        },
                        {
                            "linkType": "Group",
                            "artist": {"id": 393, "name": "U/M/A/A"},
                        },
                    ],
                    "artistLinksReverse": [
                        {
                            "linkType": "Group",
                            "artist": {"id": 393, "name": "U/M/A/A"},
                        }
                    ],
                    "relations": {
                        "latestAlbums": [
                            {
                                "id": 58177,
                                "name": "MIXTURE POP",
                                "discType": "Album",
                                "releaseDate": {"year": 2026},
                            },
                            {"name": "no id is skipped"},
                        ]
                    },
                }
            ),
        ]
    )
    urls = []

    def fake_get(url, headers, timeout):
        urls.append(url)
        return next(responses)

    monkeypatch.setattr(requests, "get", fake_get)

    profile = vocadb.fetch_artist("Producer A")
    assert profile is not None
    # VocaDB 400s the whole detail request if any `fields` value is invalid
    # (e.g. "Stats"), so pin the exact list we send.
    assert urls[-1].endswith(
        "?fields=Description,MainPicture,Names,WebLinks,Tags,"
        "ArtistLinks,ArtistLinksReverse&relations=LatestAlbums"
    )

    assert profile["artist_id"] == 42
    assert profile["url"] == "https://vocadb.net/Ar/42"
    assert profile["description"] == "Vocaloid producer\nsince 2009"
    assert profile["image_url"] == "https://vocadb.net/img/42.jpg"
    assert profile["followers"] == 1200
    assert profile["tags"] == ["deceased", "illustrator", "rare"]
    assert profile["links"] == [{"url": "https://example.com", "label": "Official"}]
    assert profile["relations"] == [
        {
            "type": "Label",
            "name": "Crypton",
            "url": "https://vocadb.net/Ar/25",
            "artist_type": None,
        },
        {
            "type": "Group",
            "name": "U/M/A/A",
            "url": "https://vocadb.net/Ar/393",
            "artist_type": None,
        },
    ]
    assert profile["albums"] == [
        {
            "name": "MIXTURE POP",
            "url": "https://vocadb.net/Al/58177",
            "year": 2026,
            "disc_type": "Album",
        }
    ]


def test_fetch_artist_returns_none_when_no_artist_matches(monkeypatch):
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout: DummyResponse({"items": []}),
    )

    assert vocadb.fetch_artist("Unknown") is None


def test_fetch_artist_raises_on_request_failure(monkeypatch):
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout: DummyResponse(
            {},
            requests.exceptions.RequestException("boom"),
        ),
    )

    # Transport failures raise (not None) so callers don't cache them as misses.
    with pytest.raises(requests.exceptions.RequestException):
        vocadb.fetch_artist("Producer A")


def test_youtube_video_id_parses_common_link_shapes():
    assert (
        vocadb.youtube_video_id("https://www.youtube.com/watch?v=XRymkHlMB-k")
        == "XRymkHlMB-k"
    )
    assert vocadb.youtube_video_id("https://youtu.be/XRymkHlMB-k?t=3") == "XRymkHlMB-k"
    assert vocadb.youtube_video_id("https://www.youtube.com/shorts/XRymkHlMB-k") == (
        "XRymkHlMB-k"
    )
    assert vocadb.youtube_video_id("https://www.nicovideo.jp/watch/sm1") is None
    assert vocadb.youtube_video_id(None) is None


def test_fetch_song_by_pv_returns_trimmed_song(monkeypatch):
    seen = []
    payload = {
        "id": 903547,
        "songType": "Remix",
        "tags": [
            {"tag": {"name": "pop"}, "count": 1},
            {"tag": {"name": "remix"}, "count": 9},
        ],
        "albums": [
            {
                "id": 51115,
                "name": "CPK! Remix",
                "releaseDate": {"year": 2026},
            }
        ],
        "pvs": [
            {
                "service": "Youtube",
                "pvType": "Original",
                "url": "https://youtu.be/XRymkHlMB-k",
            },
            {
                "service": "NicoNicoDouga",
                "pvType": "Original",
                "url": "https://www.nicovideo.jp/watch/sm1",
            },
            {
                "service": "SoundCloud",
                "pvType": "Original",
                "url": "https://soundcloud.com/x",
                "disabled": True,
            },
        ],
    }

    def fake_get(url, headers, timeout):
        seen.append(url)
        return DummyResponse(payload)

    monkeypatch.setattr(requests, "get", fake_get)

    song = vocadb.fetch_song_by_pv("XRymkHlMB-k")

    assert "pvService=Youtube&pvId=XRymkHlMB-k" in seen[0]
    assert song == {
        "song_id": 903547,
        "url": "https://vocadb.net/S/903547",
        "song_type": "Remix",
        "tags": ["pop", "remix"],
        "albums": [
            {"name": "CPK! Remix", "url": "https://vocadb.net/Al/51115", "year": 2026}
        ],
        "original_pv": {
            "service": "NicoNicoDouga",
            "url": "https://www.nicovideo.jp/watch/sm1",
        },
    }


def test_fetch_song_by_pv_returns_none_for_unknown_pv(monkeypatch):
    monkeypatch.setattr(
        requests, "get", lambda url, headers, timeout: DummyResponse(None)
    )

    assert vocadb.fetch_song_by_pv("AAAAAAAAAAA") is None


def test_fetch_song_by_pv_raises_on_request_failure(monkeypatch):
    monkeypatch.setattr(
        requests,
        "get",
        lambda url, headers, timeout: DummyResponse(
            {}, requests.exceptions.RequestException("boom")
        ),
    )

    with pytest.raises(requests.exceptions.RequestException):
        vocadb.fetch_song_by_pv("XRymkHlMB-k")
