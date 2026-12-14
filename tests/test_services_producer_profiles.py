import datetime
import json

from app import models
from app.services import producer_profiles


def _producer(db_session, **kwargs) -> models.Producer:
    producer = models.Producer(name=kwargs.pop("name", "Producer A"), **kwargs)
    db_session.add(producer)
    db_session.commit()
    return producer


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
