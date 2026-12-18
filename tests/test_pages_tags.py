import json

from app import models


def _set_tags(track, *tags):
    track.track_tags = [models.TrackTag(tag=tag) for tag in tags]


def test_tags_index_renders_tag_counts(client_factory, db_session, sample_tracks):
    track = sample_tracks[0]
    track.vocadb_data = json.dumps({"song_id": 903547, "tags": ["remix", "vocaloid"]})
    _set_tags(track, "remix", "vocaloid")
    db_session.commit()

    response = client_factory().get("/tags")

    assert response.status_code == 200
    assert "remix" in response.text
    assert "vocaloid" in response.text


def test_explore_shows_tags_section(client_factory, db_session, sample_tracks):
    track = sample_tracks[0]
    track.vocadb_data = json.dumps({"song_id": 903547, "tags": ["remix", "vocaloid"]})
    _set_tags(track, "remix", "vocaloid")
    db_session.commit()

    response = client_factory().get("/explore")

    assert response.status_code == 200
    assert 'href="/tags"' in response.text
    assert "remix" in response.text
    assert "vocaloid" in response.text


def test_tag_page_lists_tracks_with_tag(client_factory, db_session, sample_tracks):
    track = sample_tracks[0]
    track.vocadb_data = json.dumps({"song_id": 903547, "tags": ["remix"]})
    _set_tags(track, "remix")
    db_session.commit()

    response = client_factory().get("/tag/remix")

    assert response.status_code == 200
    assert "First Track" in response.text
    assert "Tracks tagged" in response.text


def test_tag_page_returns_404_for_unknown_tag(client_factory):
    assert client_factory().get("/tag/nonexistent-tag").status_code == 404


def test_tag_chips_link_to_tag_page(client_factory, db_session, sample_tracks):
    track = sample_tracks[0]
    track.vocadb_song_id = 903547
    track.vocadb_data = json.dumps(
        {
            "song_id": 903547,
            "tags": ["remix"],
            "url": "https://vocadb.net/S/903547",
        }
    )
    db_session.commit()

    response = client_factory().get(f"/track/{track.id}")

    assert response.status_code == 200
    assert 'href="/tag/remix"' in response.text


def test_explore_tag_count_excludes_tracks_without_vocadb_data(
    client_factory, db_session, sample_tracks
):
    # sample_tracks[0] has no vocadb_data; only tag the second track.
    sample_tracks[1].vocadb_data = json.dumps({"song_id": 903547, "tags": ["remix"]})
    _set_tags(sample_tracks[1], "remix")
    db_session.commit()

    response = client_factory().get("/explore")

    assert response.status_code == 200
    assert "remix" in response.text


def test_explore_tag_count_ignores_non_dict_vocadb_data(
    client_factory, db_session, sample_tracks
):
    # vocadb_data that is valid JSON but not a dict must not crash the count.
    sample_tracks[0].vocadb_data = "null"
    sample_tracks[1].vocadb_data = '["not", "a", "dict"]'
    db_session.commit()

    response = client_factory().get("/explore")

    assert response.status_code == 200


def test_tag_page_query_is_tag_specific(client_factory, db_session, sample_tracks):
    sample_tracks[0].vocadb_data = json.dumps({"song_id": 903547, "tags": ["remix"]})
    _set_tags(sample_tracks[0], "remix")
    sample_tracks[1].vocadb_data = json.dumps({"song_id": 15662, "tags": ["vocaloid"]})
    _set_tags(sample_tracks[1], "vocaloid")
    db_session.commit()

    remix = client_factory().get("/tag/remix")
    vocaloid = client_factory().get("/tag/vocaloid")

    assert "First Track" in remix.text
    assert "Second Track" not in remix.text
    assert "Second Track" in vocaloid.text
    assert "First Track" not in vocaloid.text


def test_tag_filter_ignores_album_names(client_factory, db_session, sample_tracks):
    # A track without the "rock" tag must not match because of an album name.
    sample_tracks[0].vocadb_data = json.dumps(
        {
            "song_id": 903547,
            "tags": ["pop"],
            "albums": [{"name": "rock", "url": "https://vocadb.net/Al/1"}],
        }
    )
    _set_tags(sample_tracks[0], "pop")
    sample_tracks[1].vocadb_data = json.dumps({"song_id": 15662, "tags": ["rock"]})
    _set_tags(sample_tracks[1], "rock")
    db_session.commit()

    response = client_factory().get("/tag/rock")

    assert response.status_code == 200
    assert "Second Track" in response.text
    assert "First Track" not in response.text


def test_tag_page_resolves_tag_containing_slash(
    client_factory, db_session, sample_tracks
):
    track = sample_tracks[0]
    track.vocadb_data = json.dumps({"song_id": 903547, "tags": ["Rock/Pop"]})
    _set_tags(track, "Rock/Pop")
    db_session.commit()

    response = client_factory().get("/tag/Rock/Pop")

    assert response.status_code == 200
    assert "First Track" in response.text


def test_tag_page_uses_singular_count_for_one_track(
    client_factory, db_session, sample_tracks
):
    _set_tags(sample_tracks[0], "remix")
    db_session.commit()

    response = client_factory().get("/tag/remix")

    assert response.status_code == 200
    assert "1 track</p>" in response.text
    assert "1 tracks" not in response.text
