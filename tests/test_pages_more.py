import datetime
import json

import pytest

from app import models


@pytest.fixture(autouse=True)
def no_live_vocadb(monkeypatch):
    monkeypatch.setattr("app.vocadb.fetch_artist", lambda name: None)


def test_playlists_page_renders_for_authenticated_user(client_factory, user, playlist):
    client = client_factory(optional_user=user)

    response = client.get("/playlists")

    assert response.status_code == 200
    assert "Favorites" in response.text


def test_playlist_detail_page_renders_for_owner(client_factory, user, playlist):
    client = client_factory(optional_user=user)

    response = client.get(f"/playlist/{playlist.id}")

    assert response.status_code == 200
    assert "Favorites" in response.text
    assert "First Track" in response.text


def test_playlist_edit_page_renders_for_owner(client_factory, user, playlist):
    client = client_factory(optional_user=user)

    response = client.get(f"/playlist/edit/{playlist.id}")

    assert response.status_code == 200
    assert "Favorites" in response.text


def test_playlist_edit_page_reflects_private_visibility(
    client_factory, db_session, user, playlist
):
    playlist.is_public = False
    db_session.commit()
    client = client_factory(optional_user=user)

    response = client.get(f"/playlist/edit/{playlist.id}")

    assert response.status_code == 200
    assert 'id="playlist-public-input"' in response.text
    checkbox_fragment = response.text.split('id="playlist-public-input"', 1)[1].split(
        "/>",
        1,
    )[0]
    assert "checked" not in checkbox_fragment


def test_options_page_renders(client_factory):
    client = client_factory()

    response = client.get("/options")

    assert response.status_code == 200


def test_producers_index_renders(client_factory, sample_tracks):
    client = client_factory()

    response = client.get("/producers")

    assert response.status_code == 200
    assert "Producer A" in response.text
    assert "Producer B" in response.text
    assert "2 tracks" in response.text
    assert "1 track" in response.text


def test_voicebanks_index_renders_track_counts(client_factory, sample_tracks):
    client = client_factory()

    response = client.get("/voicebanks")

    assert response.status_code == 200
    assert response.text.count("1 track") == 3
    assert "1 tracks" not in response.text


def test_producers_index_sorts_by_track_count(
    client_factory, db_session, sample_tracks
):
    producer = db_session.query(models.Producer).filter_by(name="Producer A").one()
    producer.name = "Zzz Producer"
    db_session.commit()
    client = client_factory()

    by_name = client.get("/producers")
    by_tracks = client.get("/producers?sort=tracks")

    assert by_name.status_code == 200
    assert by_tracks.status_code == 200
    assert by_name.text.index("Producer B") < by_name.text.index("Zzz Producer")
    assert by_tracks.text.index("Zzz Producer") < by_tracks.text.index("Producer B")


def test_voicebanks_index_sorts_by_track_count(
    client_factory, db_session, sample_tracks
):
    db_session.add(models.Voicebank(name="Aaa"))
    db_session.commit()
    client = client_factory()

    by_name = client.get("/voicebanks")
    by_tracks = client.get("/voicebanks?sort=tracks")

    assert by_name.status_code == 200
    assert by_tracks.status_code == 200
    assert by_name.text.index("Aaa") < by_name.text.index("Miku")
    assert by_tracks.text.index("Miku") < by_tracks.text.index("Aaa")


def test_producers_index_renders_cached_vocadb_image(
    client_factory, db_session, sample_tracks, monkeypatch
):
    producer = db_session.query(models.Producer).filter_by(name="Producer A").one()
    producer.vocadb_data = json.dumps({"image_url": "https://vocadb.net/img/a.jpg"})
    db_session.commit()
    monkeypatch.setattr(
        "app.vocadb.fetch_artist",
        lambda name: pytest.fail("the index must not fetch VocaDB"),
    )

    response = client_factory().get("/producers")

    assert response.status_code == 200
    assert 'src="https://vocadb.net/img/a.jpg"' in response.text


def test_voicebanks_index_renders(client_factory, sample_tracks):
    client = client_factory()

    response = client.get("/voicebanks")

    assert response.status_code == 200
    assert "Miku" in response.text
    assert "Luka" in response.text


def test_voicebanks_index_renders_cached_vocadb_image(
    client_factory, db_session, sample_tracks, monkeypatch
):
    voicebank = db_session.query(models.Voicebank).filter_by(name="Miku").one()
    voicebank.vocadb_data = json.dumps({"image_url": "https://vocadb.net/img/m.jpg"})
    db_session.commit()
    monkeypatch.setattr(
        "app.vocadb.fetch_artist",
        lambda name: pytest.fail("the index must not fetch VocaDB"),
    )

    response = client_factory().get("/voicebanks")

    assert response.status_code == 200
    assert 'src="https://vocadb.net/img/m.jpg"' in response.text


def test_entity_page_sorts_tracks_by_newest_first(client_factory, sample_tracks):
    client = client_factory()

    response = client.get("/producer/Producer%20A")

    assert response.status_code == 200
    assert response.text.index("First Track") < response.text.index("Old Track")


def test_entity_page_renders_track_thumbnail(client_factory, db_session, sample_tracks):
    sample_tracks[0].image_url = "https://img.youtube.com/vi/abc123/mqdefault.jpg"
    db_session.commit()
    client = client_factory()

    response = client.get("/producer/Producer%20A")

    assert response.status_code == 200
    assert 'src="https://img.youtube.com/vi/abc123/mqdefault.jpg"' in response.text
    assert 'alt="First Track"' in response.text


def test_producer_page_renders_cached_vocadb_profile(
    client_factory, db_session, sample_tracks, monkeypatch
):
    producer = db_session.query(models.Producer).filter_by(name="Producer A").one()
    producer.name_jp = "プロデューサーA"
    producer.vocadb_data = json.dumps(
        {
            "artist_id": 1,
            "url": "https://vocadb.net/Ar/1",
            "description": "Long-time [Vocaloid](https://example.com/v) producer.",
            "image_url": "https://vocadb.net/img/1.jpg",
            "followers": 1200,
            "tags": ["deceased", "illustrator"],
            "links": [{"url": "https://example.com", "label": "Official"}],
        }
    )
    producer.vocadb_synced_at = datetime.datetime.now(datetime.timezone.utc).replace(
        tzinfo=None
    )
    db_session.commit()
    monkeypatch.setattr(
        "app.vocadb.fetch_artist",
        lambda name: pytest.fail("a fresh cache must not refetch VocaDB"),
    )

    response = client_factory().get("/producer/Producer%20A")

    assert response.status_code == 200
    assert "プロデューサーA" in response.text
    assert '<a href="https://example.com/v"' in response.text
    assert "[Vocaloid]" not in response.text
    assert "1200 followers on VocaDB" in response.text
    assert "deceased" in response.text
    assert 'src="https://vocadb.net/img/1.jpg"' in response.text
    assert 'href="https://vocadb.net/Ar/1"' in response.text


def test_producer_page_resolves_name_containing_slash(client_factory, db_session):
    # Names like "Aa / ツーA" contain "/": Jinja urlencode leaves it literal
    # and Starlette decodes %2F before routing, so both forms must resolve.
    db_session.add(models.Producer(name="Aa / ツーA"))
    db_session.commit()
    client = client_factory()

    literal = client.get("/producer/Aa%20/%20%E3%83%84%E3%83%BCA")
    encoded = client.get("/producer/Aa%20%2F%20%E3%83%84%E3%83%BCA")

    assert literal.status_code == 200
    assert "Aa / ツーA" in literal.text
    assert encoded.status_code == 200


def test_voicebank_page_resolves_name_containing_slash(client_factory, db_session):
    db_session.add(models.Voicebank(name="Leo/need"))
    db_session.commit()

    response = client_factory().get("/voicebank/Leo/need")

    assert response.status_code == 200
    assert "Leo/need" in response.text


def test_voicebank_page_renders_cached_vocadb_profile(
    client_factory, db_session, sample_tracks, monkeypatch
):
    voicebank = db_session.query(models.Voicebank).filter_by(name="Miku").one()
    voicebank.name_jp = "初音ミク"
    voicebank.vocadb_data = json.dumps(
        {
            "artist_id": 1,
            "url": "https://vocadb.net/Ar/1",
            "description": "A [singing synthesizer](https://example.com/miku).",
            "image_url": "https://vocadb.net/img/1.jpg",
            "followers": 5000,
            "tags": ["VOCALOID2", "blue hair"],
            "links": [{"url": "https://example.com", "label": "Official"}],
        }
    )
    voicebank.vocadb_synced_at = datetime.datetime.now(datetime.timezone.utc).replace(
        tzinfo=None
    )
    db_session.commit()
    monkeypatch.setattr(
        "app.vocadb.fetch_artist",
        lambda name: pytest.fail("a fresh cache must not refetch VocaDB"),
    )

    response = client_factory().get("/voicebank/Miku")

    assert response.status_code == 200
    assert "初音ミク" in response.text
    assert '<a href="https://example.com/miku"' in response.text
    assert "[singing synthesizer]" not in response.text
    assert "5000 followers on VocaDB" in response.text
    assert "VOCALOID2" in response.text
    assert 'src="https://vocadb.net/img/1.jpg"' in response.text
    assert 'href="https://vocadb.net/Ar/1"' in response.text


def test_recommendations_page_renders_for_authenticated_user(
    client_factory,
    db_session,
    user,
    sample_tracks,
):
    from app import models

    db_session.add(
        models.Rating(track_id=sample_tracks[0].id, user_id=user.id, rating=9)
    )
    db_session.commit()
    client = client_factory(optional_user=user)

    response = client.get("/recommendations?recent_bias=strong")

    assert response.status_code == 200


def test_login_and_register_pages_render_when_not_local(client_factory, monkeypatch):
    from app import main

    client = client_factory()
    monkeypatch.setattr(main, "is_local_auth_mode", lambda: False)

    login_response = client.get("/login")
    register_response = client.get("/register")

    assert login_response.status_code == 200
    assert register_response.status_code == 200


def test_producer_page_renders_relations_and_discography(
    client_factory, db_session, sample_tracks
):
    producer = db_session.query(models.Producer).filter_by(name="Producer A").one()
    producer.vocadb_data = json.dumps(
        {
            "artist_id": 1,
            "url": "https://vocadb.net/Ar/1",
            "relations": [
                {
                    "type": "Label",
                    "name": "Crypton Future Media",
                    "url": "https://vocadb.net/Ar/25",
                    "artist_type": "Label",
                }
            ],
            "albums": [
                {
                    "name": "MIXTURE POP",
                    "url": "https://vocadb.net/Al/58177",
                    "year": 2026,
                    "disc_type": "Album",
                }
            ],
        }
    )
    producer.vocadb_synced_at = datetime.datetime.now(datetime.timezone.utc).replace(
        tzinfo=None
    )
    db_session.commit()

    response = client_factory().get("/producer/Producer%20A")

    assert response.status_code == 200
    assert "Crypton Future Media" in response.text
    assert 'href="https://vocadb.net/Ar/25"' in response.text
    assert "Discography" in response.text
    assert 'href="https://vocadb.net/Al/58177"' in response.text


def test_entity_page_renders_cached_track_song_data(
    client_factory, db_session, sample_tracks
):
    sample_tracks[0].vocadb_song_id = 903547
    sample_tracks[0].vocadb_data = json.dumps(
        {
            "song_id": 903547,
            "url": "https://vocadb.net/S/903547",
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

    response = client_factory().get("/producer/Producer%20A")

    assert response.status_code == 200
    assert ">remix</a" in response.text
    assert 'href="https://vocadb.net/Al/51115"' in response.text
    assert 'href="https://www.nicovideo.jp/watch/sm1"' in response.text
    assert "Original PV" in response.text
