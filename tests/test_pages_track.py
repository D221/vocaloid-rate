import json

import pytest

from app.services import vocadb_songs


def test_track_page_renders_track_and_entity_links(client_factory, sample_tracks):
    track = sample_tracks[0]

    response = client_factory().get(f"/track/{track.id}")

    assert response.status_code == 200
    assert "First Track" in response.text
    assert 'href="/producer/Producer%20A"' in response.text
    assert 'href="/voicebank/Miku"' in response.text


def test_track_page_returns_404_for_unknown_track(client_factory):
    assert client_factory().get("/track/999999").status_code == 404


def test_track_page_shows_song_cache(client_factory, db_session, sample_tracks):
    track = sample_tracks[0]
    track.vocadb_song_id = 903547
    track.vocadb_data = json.dumps(
        {
            "song_id": 903547,
            "url": "https://vocadb.net/S/903547",
            "song_type": "Remix",
            "tags": ["remix"],
            "albums": [
                {
                    "name": "CPK! Remix",
                    "url": "https://vocadb.net/Al/51115",
                    "year": 2026,
                }
            ],
            "original_pv": {
                "service": "NicoNicoDouga",
                "url": "https://www.nicovideo.jp/watch/sm1",
            },
        }
    )
    db_session.commit()

    response = client_factory().get(f"/track/{track.id}")

    assert response.status_code == 200
    assert ">remix</a" in response.text
    assert 'href="https://vocadb.net/Al/51115"' in response.text
    assert 'href="https://www.nicovideo.jp/watch/sm1"' in response.text
    assert 'href="https://vocadb.net/S/903547"' in response.text


def test_track_page_caches_related_songs_and_links_local_ones(
    client_factory, db_session, sample_tracks, monkeypatch
):
    track = sample_tracks[0]
    track.vocadb_song_id = 903547
    track.vocadb_data = json.dumps({"song_id": 903547})
    local_related = sample_tracks[1]
    local_related.vocadb_song_id = 15662
    db_session.commit()
    calls = []
    monkeypatch.setattr(
        vocadb_songs.vocadb,
        "fetch_related_songs",
        lambda song_id: (
            calls.append(song_id)
            or [
                {
                    "key": "artist",
                    "songs": [
                        {
                            "song_id": 15662,
                            "name": "ODDS&ENDS",
                            "artist_string": "ryo feat. 初音ミク",
                            "song_type": "Original",
                            "url": "https://vocadb.net/S/15662",
                        }
                    ],
                }
            ]
        ),
    )
    client = client_factory()

    first = client.get(f"/track/{track.id}")
    second = client.get(f"/track/{track.id}")

    assert calls == [903547]
    assert "More by this artist" in first.text
    assert "ODDS&amp;ENDS" in first.text
    assert f'href="/track/{local_related.id}"' in first.text
    assert "More by this artist" in second.text


def test_track_page_survives_related_song_failure(
    client_factory, db_session, sample_tracks, monkeypatch
):
    track = sample_tracks[0]
    track.vocadb_song_id = 903547
    track.vocadb_data = json.dumps({"song_id": 903547})
    db_session.commit()

    def fail(song_id):
        raise RuntimeError("VocaDB is down")

    monkeypatch.setattr(vocadb_songs.vocadb, "fetch_related_songs", fail)

    response = client_factory().get(f"/track/{track.id}")

    assert response.status_code == 200
    assert "First Track" in response.text


def test_track_page_fetches_and_caches_uncached_song_data(
    client_factory, db_session, sample_tracks, monkeypatch
):
    track = sample_tracks[0]
    track.link = "https://www.youtube.com/watch?v=XRymkHlMB-k"
    db_session.commit()
    calls = []

    def fake_fetch(pv_id):
        calls.append(pv_id)
        return {
            "song_id": 903547,
            "url": "https://vocadb.net/S/903547",
            "tags": ["pop"],
        }

    monkeypatch.setattr(vocadb_songs.vocadb, "fetch_song_by_pv", fake_fetch)
    monkeypatch.setattr(vocadb_songs.vocadb, "fetch_related_songs", lambda song_id: [])
    client = client_factory()

    first = client.get(f"/track/{track.id}")
    second = client.get(f"/track/{track.id}")

    assert first.status_code == 200
    assert ">pop</a" in first.text
    assert calls == ["XRymkHlMB-k"]
    assert second.status_code == 200


def test_get_song_preserves_cache_for_non_youtube_link(db_session, sample_tracks):
    track = sample_tracks[0]
    track.vocadb_data = json.dumps({"song_id": 903547, "tags": ["rock"]})
    db_session.commit()

    vocadb_songs.get_song(db_session, track)

    assert track.vocadb_info == {"song_id": 903547, "tags": ["rock"]}
    assert track.vocadb_synced_at is not None


def test_track_page_skips_related_when_song_lookup_fails(
    client_factory, db_session, sample_tracks, monkeypatch
):
    track = sample_tracks[0]
    track.link = "https://www.youtube.com/watch?v=XRymkHlMB-k"
    db_session.commit()

    def fail(*args, **kwargs):
        raise RuntimeError("VocaDB is down")

    monkeypatch.setattr(vocadb_songs.vocadb, "fetch_song_by_pv", fail)
    monkeypatch.setattr(
        vocadb_songs.vocadb,
        "fetch_related_songs",
        lambda song_id: pytest.fail("related must not be fetched after song failure"),
    )

    response = client_factory().get(f"/track/{track.id}")

    assert response.status_code == 200
    assert "First Track" in response.text


def test_listings_link_titles_to_the_track_page(client_factory, sample_tracks):
    client = client_factory()
    track_link = f'href="/track/{sample_tracks[0].id}"'

    listing = client.get("/recently_added")
    entity = client.get("/producer/Producer%20A")

    assert listing.status_code == 200
    assert track_link in listing.text
    assert entity.status_code == 200
    assert track_link in entity.text
