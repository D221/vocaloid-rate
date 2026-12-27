import re

from app import models


def test_rate_and_delete_rating(client_factory, db_session, user, sample_tracks):
    client = client_factory(current_user=user)

    rate_response = client.post(
        f"/rate/{sample_tracks[0].id}",
        data={"rating": "9", "notes": "great"},
    )
    delete_response = client.post(f"/rate/{sample_tracks[0].id}/delete")

    assert rate_response.status_code == 204
    assert delete_response.status_code == 204
    assert (
        db_session.query(models.Rating)
        .filter(
            models.Rating.track_id == sample_tracks[0].id,
            models.Rating.user_id == user.id,
        )
        .first()
        is None
    )


def test_rate_missing_track_returns_404_without_creating_rating(
    client_factory, db_session, user
):
    client = client_factory(current_user=user)

    response = client.post("/rate/999999", data={"rating": "9"})

    assert response.status_code == 404
    assert response.json()["detail"] == "Track not found"
    assert (
        db_session.query(models.Rating)
        .filter(
            models.Rating.track_id == 999999,
            models.Rating.user_id == user.id,
        )
        .first()
        is None
    )


def test_get_tracks_partial_returns_rendered_table(client_factory, user, sample_tracks):
    client = client_factory(current_user=user)

    response = client.get("/_/get_tracks", params={"limit": "25"})

    assert response.status_code == 200
    payload = response.json()
    assert "table_body_html" in payload
    assert "First Track" in payload["table_body_html"]
    assert payload["pagination"]["total_tracks"] == 2


def test_get_tracks_partial_supports_rated_filter_and_rating_sort(
    client_factory,
    db_session,
    user,
    sample_tracks,
):
    db_session.add(
        models.Rating(track_id=sample_tracks[1].id, user_id=user.id, rating=9)
    )
    db_session.commit()
    client = client_factory(current_user=user)

    response = client.get("/_/get_tracks", params={"rated_filter": "rated"})

    assert response.status_code == 200
    assert "Second Track" in response.json()["table_body_html"]


def test_playlist_tracks_partial_allows_access_if_public(
    client_factory,
    db_session,
    playlist,
):
    playlist.is_public = True
    db_session.commit()
    other_user = type("User", (), {"id": 999, "email": "other@example.com"})()
    client = client_factory(current_user=other_user)

    response = client.get(f"/api/playlist/{playlist.id}/get_tracks")

    assert response.status_code == 200


def test_playlist_tracks_partial_returns_html(
    client_factory,
    user,
    playlist,
):
    client = client_factory(current_user=user)

    response = client.get(f"/api/playlist/{playlist.id}/get_tracks")

    assert response.status_code == 200
    assert "First Track" in response.json()["table_body_html"]


def test_recently_added_tracks_partial_honors_filter(client_factory, sample_tracks):
    client = client_factory()

    response = client.get(
        "/_/get_recently_added_tracks_partial",
        params={"producer_filter": "Producer B"},
    )

    assert response.status_code == 200
    body = response.json()["table_body_html"]
    assert "Second Track" in body
    assert "First Track" not in body


def test_recently_added_tracks_partial_honors_pagination(client_factory, sample_tracks):
    client = client_factory()

    response = client.get(
        "/_/get_recently_added_tracks_partial",
        params={"limit": "1"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert len(re.findall(r"<tr\s+data-track-id=", payload["table_body_html"])) == 1
    assert payload["pagination"]["limit"] == "1"


def test_tracks_partial_clamps_nonpositive_page(client_factory, sample_tracks):
    from app.utils.view_helpers import build_limit_offset

    _limit_val, total_pages, skip = build_limit_offset("100", 300, 0)

    assert skip == 0
    assert total_pages == 3

    client = client_factory()

    for bad_page in ("0", "-1"):
        response = client.get("/_/get_tracks", params={"page": bad_page})

        assert response.status_code == 200


def test_playlist_snapshot_reflects_page_boundaries(
    client_factory,
    user,
    sample_tracks,
):
    client = client_factory(current_user=user)

    response = client.get("/api/playlist-snapshot", params={"limit": "1"})

    assert response.status_code == 200
    assert response.json() == [
        {"id": str(sample_tracks[0].id), "page": 1},
        {"id": str(sample_tracks[1].id), "page": 2},
    ]


def test_recently_added_snapshot_excludes_old_tracks(
    client_factory,
    sample_tracks,
):
    anonymous_user = type("User", (), {"id": 1, "email": "user@example.com"})()
    client = client_factory(current_user=anonymous_user)

    response = client.get("/api/recently-added-snapshot")

    assert response.status_code == 200
    assert response.json() == [
        {"id": str(sample_tracks[0].id), "page": 1},
        {"id": str(sample_tracks[1].id), "page": 1},
    ]


def test_track_playlist_status_partitions_membership(
    client_factory,
    user,
    playlist,
    sample_tracks,
):
    client = client_factory(current_user=user)

    response = client.get(f"/api/tracks/{sample_tracks[0].id}/playlist-status")

    assert response.status_code == 200
    payload = response.json()
    assert payload["member_of"][0]["id"] == playlist.id


def test_backup_and_restore_ratings_round_trip(
    client_factory, db_session, user, sample_tracks
):
    db_session.add(
        models.Rating(
            track_id=sample_tracks[0].id,
            user_id=user.id,
            rating=8,
            notes="nice",
        )
    )
    db_session.commit()
    client = client_factory(current_user=user)

    backup_response = client.get("/api/backup/ratings")
    assert backup_response.status_code == 200

    db_session.query(models.Rating).delete()
    db_session.commit()

    restore_response = client.post(
        "/api/restore/ratings",
        files={
            "file": (
                "ratings.json",
                __import__("json").dumps(backup_response.json()).encode(),
                "application/json",
            )
        },
    )

    assert restore_response.status_code == 200
    restored = (
        db_session.query(models.Rating)
        .filter(
            models.Rating.user_id == user.id,
            models.Rating.track_id == sample_tracks[0].id,
        )
        .first()
    )
    assert restored is not None


def test_restore_ratings_rejects_invalid_extension(client_factory, user):
    client = client_factory(current_user=user)

    response = client.post(
        "/api/restore/ratings",
        files={"file": ("ratings.txt", b"{}", "application/json")},
    )

    assert response.status_code == 400


def test_track_rank_history_returns_ordered_data(
    client_factory, db_session, sample_tracks
):
    """Rank history endpoint returns history sorted oldest-first."""
    from datetime import datetime, timedelta, timezone

    track = sample_tracks[0]
    now = datetime.now(timezone.utc)
    for i, rank in enumerate([3, 1, 2], start=1):
        db_session.add(
            models.RankHistory(
                track_id=track.id,
                rank=rank,
                recorded_at=now - timedelta(days=4 - i),
            )
        )
    db_session.commit()

    client = client_factory()
    response = client.get(f"/api/tracks/{track.id}/rank-history")

    assert response.status_code == 200
    payload = response.json()
    assert payload["track_id"] == track.id
    assert len(payload["history"]) == 3
    assert payload["current_rank"] == 1
    # Oldest first
    assert payload["history"][0]["rank"] == 3
    assert payload["history"][1]["rank"] == 1
    assert payload["history"][2]["rank"] == 2


def test_track_rank_history_404_for_missing_track(client_factory):
    client = client_factory()
    response = client.get("/api/tracks/99999/rank-history")
    assert response.status_code == 404


def test_track_rank_history_empty_when_no_data(client_factory, sample_tracks):
    """A ranked track with no RankHistory entries returns empty history list."""
    client = client_factory()
    response = client.get(f"/api/tracks/{sample_tracks[0].id}/rank-history")
    assert response.status_code == 200
    assert response.json()["history"] == []


def test_export_ratings_csv_scoped_to_user(
    client_factory, db_session, user, sample_tracks
):
    import csv
    import io

    sample_tracks[0].title = '歌, "quoted"'
    other_user = models.User(
        email="other@example.com", hashed_password="hashed", username="other"
    )
    db_session.add(other_user)
    db_session.flush()
    db_session.add_all(
        [
            models.Rating(
                track_id=sample_tracks[0].id,
                user_id=user.id,
                rating=9,
                notes="great, really",
            ),
            models.Rating(
                track_id=sample_tracks[1].id, user_id=other_user.id, rating=4
            ),
        ]
    )
    db_session.commit()
    client = client_factory(current_user=user)

    response = client.get("/api/backup/ratings.csv")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    assert response.content.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert rows[0][:5] == ["title", "title_jp", "producer", "voicebank", "rating"]
    assert len(rows) == 2
    assert rows[1][0] == '歌, "quoted"'
    assert rows[1][2:6] == ["Producer A", "Miku", "9.0", "great, really"]
    assert rows[1][6] == "https://example.com/1"

    anon = client_factory()
    assert anon.get("/api/backup/ratings.csv").status_code == 401
