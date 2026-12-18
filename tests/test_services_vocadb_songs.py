import datetime
import json

from app import models
from app.services import vocadb_songs


def _track(db, link, synced_at=None, vocadb_data=None):
    track = models.Track(
        title="Track",
        producer="Producer A",
        voicebank="Miku",
        published_date=datetime.datetime(2026, 1, 1),
        link=link,
        title_jp="",
        producer_jp="",
        voicebank_jp="",
        vocadb_data=vocadb_data,
        vocadb_synced_at=synced_at,
    )
    db.add(track)
    db.commit()
    return track


def _reload(session_factory, track_id):
    db = session_factory()
    try:
        return db.query(models.Track).filter(models.Track.id == track_id).one()
    finally:
        db.close()


def test_backfill_caches_song_data_and_stamps_no_match(
    monkeypatch, session_factory, db_session
):
    debugged = []

    def fake_fetch(pv_id):
        debugged.append(pv_id)
        return {
            "song_id": 903547,
            "url": "https://vocadb.net/S/903547",
            "tags": ["pop"],
        }

    monkeypatch.setattr(vocadb_songs.vocadb, "fetch_song_by_pv", fake_fetch)
    monkeypatch.setattr(vocadb_songs, "SessionLocal", session_factory)
    youtube = _track(db_session, "https://www.youtube.com/watch?v=XRymkHlMB-k")
    other = _track(db_session, "https://example.com/1")

    assert vocadb_songs.backfill_song_data(delay=0) == 2

    assert debugged == ["XRymkHlMB-k"]
    matched = _reload(session_factory, youtube.id)
    assert matched.vocadb_song_id == 903547
    assert matched.vocadb_info["tags"] == ["pop"]
    db = session_factory()
    try:
        tags = (
            db.query(models.TrackTag.tag)
            .filter(models.TrackTag.track_id == youtube.id)
            .all()
        )
        assert [tag for (tag,) in tags] == ["pop"]
    finally:
        db.close()
    missed = _reload(session_factory, other.id)
    assert missed.vocadb_song_id is None
    assert missed.vocadb_data == "null"
    assert missed.vocadb_synced_at is not None


def test_get_song_ignores_malformed_tags(monkeypatch, db_session):
    monkeypatch.setattr(
        vocadb_songs.vocadb,
        "fetch_song_by_pv",
        lambda pv_id: {"song_id": 1, "tags": "not-a-list"},
    )
    track = _track(db_session, "https://www.youtube.com/watch?v=XRymkHlMB-k")

    vocadb_songs.get_song(db_session, track)

    assert track.track_tags == []


def test_related_song_failure_backs_off(monkeypatch, db_session):
    calls = []

    def fail(song_id):
        calls.append(song_id)
        raise RuntimeError("VocaDB is down")

    monkeypatch.setattr(vocadb_songs.vocadb, "fetch_related_songs", fail)
    track = _track(
        db_session, "https://example.com/1", vocadb_data=json.dumps({"song_id": 7})
    )
    track.vocadb_song_id = 7
    db_session.commit()

    assert vocadb_songs.get_related_songs(db_session, track) == []
    assert vocadb_songs.get_related_songs(db_session, track) == []

    assert calls == [7]


def test_backfill_skips_fresh_tracks(monkeypatch, session_factory, db_session):
    def fake_fetch(pv_id):
        raise AssertionError("fresh tracks must not be fetched")

    monkeypatch.setattr(vocadb_songs.vocadb, "fetch_song_by_pv", fake_fetch)
    monkeypatch.setattr(vocadb_songs, "SessionLocal", session_factory)
    _track(
        db_session,
        "https://www.youtube.com/watch?v=XRymkHlMB-k",
        synced_at=vocadb_songs._utcnow(),
        vocadb_data=json.dumps({"song_id": 1}),
    )

    assert vocadb_songs.backfill_song_data(delay=0) == 0


def test_backfill_keeps_previous_cache_on_transport_failure(
    monkeypatch, session_factory, db_session
):
    calls = []

    def fake_fetch(pv_id):
        calls.append(pv_id)
        raise RuntimeError("VocaDB is down")

    monkeypatch.setattr(vocadb_songs.vocadb, "fetch_song_by_pv", fake_fetch)
    monkeypatch.setattr(vocadb_songs, "SessionLocal", session_factory)
    stale_at = (
        vocadb_songs._utcnow() - vocadb_songs.SONG_TTL - datetime.timedelta(days=1)
    )
    track = _track(
        db_session,
        "https://www.youtube.com/watch?v=XRymkHlMB-k",
        synced_at=stale_at,
        vocadb_data=json.dumps({"song_id": 7}),
    )
    _track(db_session, "https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    # One failure stops the batch so VocaDB isn't hammered mid-outage.
    assert vocadb_songs.backfill_song_data(delay=0) == 1
    assert len(calls) == 1

    failed = _reload(session_factory, track.id)
    assert failed.vocadb_info == {"song_id": 7}
    # A failed fetch must not stamp the cache, so the next run retries.
    assert failed.vocadb_synced_at == stale_at


def test_backfill_honors_deadline_and_counts_remaining(
    monkeypatch, session_factory, db_session
):
    fetched = []

    def fake_fetch(pv_id):
        fetched.append(pv_id)
        return {"song_id": 1}

    from types import SimpleNamespace

    clock = iter([0.0, 100.0])
    monkeypatch.setattr(vocadb_songs.vocadb, "fetch_song_by_pv", fake_fetch)
    monkeypatch.setattr(vocadb_songs, "SessionLocal", session_factory)
    monkeypatch.setattr(
        vocadb_songs,
        "time",
        SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda _s: None),
    )
    first = _track(db_session, "https://www.youtube.com/watch?v=XRymkHlMB-k")
    _track(db_session, "https://www.youtube.com/watch?v=dQw4w9WgXcQ")

    assert vocadb_songs.count_stale_songs() == 2

    attempted = vocadb_songs.backfill_song_data(deadline=50.0, delay=0)

    assert attempted == 1
    assert fetched == ["XRymkHlMB-k"]
    assert vocadb_songs.count_stale_songs() == 1
    assert _reload(session_factory, first.id).vocadb_song_id == 1
