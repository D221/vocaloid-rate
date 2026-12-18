import datetime
import json

from app import models
from app.services import producer_profiles


def _producer(db_session, **kwargs) -> models.Producer:
    producer = models.Producer(name=kwargs.pop("name", "Producer A"), **kwargs)
    db_session.add(producer)
    db_session.commit()
    return producer


def _voicebank(db_session, **kwargs) -> models.Voicebank:
    voicebank = models.Voicebank(name=kwargs.pop("name", "Voicebank A"), **kwargs)
    db_session.add(voicebank)
    db_session.commit()
    return voicebank


def test_get_producer_profile_fetches_once_then_uses_cache(monkeypatch, db_session):
    calls = []

    def fake_fetch(name):
        calls.append(name)
        return {"artist_id": 1}

    monkeypatch.setattr(producer_profiles.vocadb, "fetch_artist", fake_fetch)
    producer = _producer(db_session)

    assert producer_profiles.get_producer_profile(db_session, producer) == {
        "artist_id": 1
    }
    assert producer_profiles.get_producer_profile(db_session, producer) == {
        "artist_id": 1
    }

    assert calls == ["Producer A"]
    assert producer.vocadb_synced_at is not None


def test_get_producer_profile_refreshes_stale_cache(monkeypatch, db_session):
    monkeypatch.setattr(
        producer_profiles.vocadb, "fetch_artist", lambda name: {"artist_id": 2}
    )
    producer = _producer(
        db_session,
        vocadb_data=json.dumps({"artist_id": 1}),
        vocadb_synced_at=datetime.datetime(2026, 1, 1),
    )

    assert producer_profiles.get_producer_profile(db_session, producer) == {
        "artist_id": 2
    }
    assert producer.vocadb_data is not None
    assert json.loads(producer.vocadb_data) == {"artist_id": 2}


def test_get_producer_profile_linkifies_description_html(monkeypatch, db_session):
    monkeypatch.setattr(
        producer_profiles.vocadb,
        "fetch_artist",
        lambda name: (_ for _ in ()).throw(AssertionError("must not refetch")),
    )
    producer = _producer(
        db_session,
        vocadb_data=json.dumps(
            {
                "description": (
                    "Uses [Miku](https://vocadb.net/Ar/1)'s voice <script>x</script>"
                )
            }
        ),
        vocadb_synced_at=datetime.datetime.now(datetime.timezone.utc).replace(
            tzinfo=None
        ),
    )

    profile = producer_profiles.get_producer_profile(db_session, producer)

    assert profile is not None
    assert profile["description"].startswith("Uses [Miku]")
    assert (
        '<a href="https://vocadb.net/Ar/1" class="text-cyan-text hover:underline"'
        ' target="_blank" rel="noopener noreferrer">Miku</a>'
        in profile["description_html"]
    )
    assert "&lt;script&gt;" in profile["description_html"]


def test_get_producer_profile_caches_misses(monkeypatch, db_session):
    calls = []

    def fake_fetch(name):
        calls.append(name)

    monkeypatch.setattr(producer_profiles.vocadb, "fetch_artist", fake_fetch)
    producer = _producer(db_session)

    assert producer_profiles.get_producer_profile(db_session, producer) is None
    assert producer_profiles.get_producer_profile(db_session, producer) is None

    assert calls == ["Producer A"]


def test_get_producer_profile_does_not_cache_transport_failures(
    monkeypatch, db_session
):
    calls = []

    def fake_fetch(name):
        calls.append(name)
        raise ConnectionError("VocaDB down")

    monkeypatch.setattr(producer_profiles.vocadb, "fetch_artist", fake_fetch)
    producer = _producer(db_session)

    assert producer_profiles.get_producer_profile(db_session, producer) is None
    assert producer.vocadb_synced_at is None
    # Not stamped, so the next view retries instead of hiding the card for 7d.
    assert producer_profiles.get_producer_profile(db_session, producer) is None
    assert calls == ["Producer A", "Producer A"]


def test_refresh_stale_profiles_batches_oldest_first(
    monkeypatch, db_session, session_factory
):
    fetched = []

    def fake_fetch(name):
        fetched.append(name)
        return {"artist_id": 1}

    monkeypatch.setattr(producer_profiles.vocadb, "fetch_artist", fake_fetch)
    monkeypatch.setattr(producer_profiles, "_get_db_session", session_factory)
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    _producer(db_session, name="Fresh", vocadb_synced_at=now)
    _producer(db_session, name="Stale", vocadb_synced_at=datetime.datetime(2026, 1, 1))
    _producer(db_session, name="Never")

    attempted = producer_profiles.refresh_stale_profiles(limit=1, delay=0)

    assert attempted == 1
    assert fetched == ["Never"]


def test_get_voicebank_profile_fetches_once_then_uses_cache(monkeypatch, db_session):
    calls = []

    def fake_fetch(name):
        calls.append(name)
        return {"artist_id": 116, "image_url": "https://vocadb.net/img/116.jpg"}

    monkeypatch.setattr(producer_profiles.vocadb, "fetch_artist", fake_fetch)
    voicebank = _voicebank(db_session)

    expected = {"artist_id": 116, "image_url": "https://vocadb.net/img/116.jpg"}
    assert producer_profiles.get_voicebank_profile(db_session, voicebank) == expected
    assert producer_profiles.get_voicebank_profile(db_session, voicebank) == expected

    assert calls == ["Voicebank A"]
    assert voicebank.vocadb_synced_at is not None


def test_get_voicebank_profile_does_not_cache_transport_failures(
    monkeypatch, db_session
):
    calls = []

    def fake_fetch(name):
        calls.append(name)
        raise ConnectionError("VocaDB down")

    monkeypatch.setattr(producer_profiles.vocadb, "fetch_artist", fake_fetch)
    voicebank = _voicebank(db_session)

    assert producer_profiles.get_voicebank_profile(db_session, voicebank) is None
    assert voicebank.vocadb_synced_at is None
    assert producer_profiles.get_voicebank_profile(db_session, voicebank) is None
    assert calls == ["Voicebank A", "Voicebank A"]


def test_refresh_stale_profiles_includes_voicebanks(
    monkeypatch, db_session, session_factory
):
    fetched = []

    def fake_fetch(name):
        fetched.append(name)
        return {"artist_id": 1}

    monkeypatch.setattr(producer_profiles.vocadb, "fetch_artist", fake_fetch)
    monkeypatch.setattr(producer_profiles, "_get_db_session", session_factory)
    now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
    _voicebank(db_session, name="Fresh", vocadb_synced_at=now)
    _voicebank(db_session, name="Stale", vocadb_synced_at=datetime.datetime(2026, 1, 1))

    attempted = producer_profiles.refresh_stale_profiles(
        limit=0, voicebank_limit=1, delay=0
    )

    assert attempted == 1
    assert fetched == ["Stale"]


def test_refresh_stale_profiles_stops_on_transport_failure(
    monkeypatch, db_session, session_factory
):
    calls = []

    def fake_fetch(name):
        calls.append(name)
        raise ConnectionError("VocaDB down")

    monkeypatch.setattr(producer_profiles.vocadb, "fetch_artist", fake_fetch)
    monkeypatch.setattr(producer_profiles, "_get_db_session", session_factory)
    _producer(db_session, name="First", vocadb_synced_at=datetime.datetime(2026, 1, 1))
    _producer(db_session, name="Second", vocadb_synced_at=datetime.datetime(2026, 1, 2))

    # One failure stops the batch so VocaDB isn't hammered mid-outage.
    assert producer_profiles.refresh_stale_profiles(deadline=float("inf"), delay=0) == 1
    assert len(calls) == 1


def test_refresh_stale_profiles_honors_deadline_and_counts_remaining(
    monkeypatch, db_session, session_factory
):
    fetched = []

    def fake_fetch(name):
        fetched.append(name)
        return {"artist_id": 1}

    from types import SimpleNamespace

    clock = iter([0.0, 100.0])
    monkeypatch.setattr(producer_profiles.vocadb, "fetch_artist", fake_fetch)
    monkeypatch.setattr(producer_profiles, "_get_db_session", session_factory)
    monkeypatch.setattr(
        producer_profiles,
        "time",
        SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda _s: None),
    )
    _producer(db_session, name="Stale", vocadb_synced_at=datetime.datetime(2026, 1, 1))
    _producer(db_session, name="Never")

    assert producer_profiles.count_stale_profiles() == 2

    attempted = producer_profiles.refresh_stale_profiles(deadline=50.0, delay=0)

    assert attempted == 1
    assert fetched == ["Never"]
    assert producer_profiles.count_stale_profiles() == 1
