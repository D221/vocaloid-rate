import re
from datetime import timedelta

from app.services import scraping as scraping_service


def test_root_loads_when_unauthenticated(client_factory):
    client = client_factory()

    response = client.get("/", follow_redirects=False)

    assert response.status_code == 200


def test_root_renders_track_listing_for_authenticated_user(
    client_factory,
    user,
    sample_tracks,
):
    client = client_factory(optional_user=user)

    response = client.get("/")

    assert response.status_code == 200
    assert "First Track" in response.text
    assert "Second Track" in response.text


def test_root_defaults_to_paginated_limit(client_factory):
    client = client_factory()

    response = client.get("/")

    assert response.status_code == 200
    assert 'data-initial-limit="100"' in response.text


def test_root_clamps_nonpositive_page(client_factory, sample_tracks):
    client = client_factory()

    for bad_page in ("0", "-1"):
        response = client.get("/", params={"page": bad_page})

        assert response.status_code == 200
        assert 'data-initial-page="1"' in response.text


def test_recently_added_clamps_nonpositive_page(client_factory, sample_tracks):
    client = client_factory()

    for bad_page in ("0", "-1"):
        response = client.get("/recently_added", params={"page": bad_page})

        assert response.status_code == 200
        assert 'data-initial-page="1"' in response.text


def _make_ranked_tracks(db_session, count, day):
    from app import crud, models

    tracks = []
    for i in range(count):
        track = crud.create_track(
            db_session,
            {
                "title": f"Hist Track {i}",
                "producer": "Producer A",
                "voicebank": "Miku",
                "published_date": day - timedelta(days=60),
                "link": f"https://example.com/hist-{i}",
                "title_jp": "",
                "producer_jp": "",
                "voicebank_jp": "",
                "image_url": None,
                "rank": None,
            },
        )
        db_session.add(
            models.RankHistory(track_id=track.id, rank=i + 1, recorded_at=day)
        )
        tracks.append(track)
    db_session.commit()
    return tracks


def test_history_page_bounds_rows(client_factory, db_session):
    from datetime import datetime

    day = datetime(2026, 9, 15)
    _make_ranked_tracks(db_session, 105, day)

    client = client_factory()
    response = client.get("/history/2026-09-15")

    assert response.status_code == 200
    assert response.text.count("<tr") - 1 == 100


def test_history_page_second_page_shows_remainder(client_factory, db_session):
    from datetime import datetime

    day = datetime(2026, 9, 15)
    _make_ranked_tracks(db_session, 105, day)

    client = client_factory()
    response = client.get("/history/2026-09-15", params={"page": "2"})

    assert response.status_code == 200
    assert response.text.count("<tr") - 1 == 5


def _make_bulk_tracks(db_session, count, prefix):
    from datetime import datetime, timedelta, timezone

    from app import crud

    now = datetime.now(timezone.utc)
    for i in range(count):
        crud.create_track(
            db_session,
            {
                "title": f"{prefix} {i:03d}",
                "producer": "Producer A",
                "voicebank": "Miku",
                "published_date": now - timedelta(days=1),
                "link": f"https://example.com/{prefix}-{i}",
                "title_jp": "",
                "producer_jp": "",
                "voicebank_jp": "",
                "image_url": None,
                "rank": None,
            },
        )


def test_playlist_edit_bounds_candidate_tracks(
    client_factory, db_session, user, playlist
):
    _make_bulk_tracks(db_session, 150, "Cand")

    client = client_factory(optional_user=user)
    response = client.get(f"/playlist/edit/{playlist.id}")

    assert response.status_code == 200
    assert response.text.count("data-add-indicator") == 100


def test_playlist_edit_candidate_search_finds_any_track(
    client_factory, db_session, user, playlist
):
    _make_bulk_tracks(db_session, 150, "Cand")

    client = client_factory(optional_user=user)
    response = client.get(f"/playlist/edit/{playlist.id}", params={"q": "Cand 149"})

    assert response.status_code == 200
    assert response.text.count("data-add-indicator") == 1
    assert "Cand 149" in response.text


def test_playlist_candidate_tracks_partial_lists_tracks(
    client_factory, db_session, user, playlist
):
    _make_bulk_tracks(db_session, 150, "Cand")

    client = client_factory(optional_user=user)
    response = client.get(f"/playlist/edit/{playlist.id}/candidate-tracks")

    assert response.status_code == 200
    # Only the partial is returned: bounded to 100 candidates, no page chrome.
    assert response.text.count("data-add-indicator") == 100
    assert "<html" not in response.text


def test_playlist_candidate_tracks_partial_filters_by_query(
    client_factory, db_session, user, playlist
):
    _make_bulk_tracks(db_session, 150, "Cand")

    client = client_factory(optional_user=user)
    response = client.get(
        f"/playlist/edit/{playlist.id}/candidate-tracks", params={"q": "Cand 149"}
    )

    assert response.status_code == 200
    assert response.text.count("data-add-indicator") == 1
    assert "Cand 149" in response.text


def test_playlist_candidate_tracks_partial_requires_owner(
    client_factory, admin_user, playlist
):
    client = client_factory(optional_user=admin_user)
    response = client.get(f"/playlist/edit/{playlist.id}/candidate-tracks")

    assert response.status_code == 403


def test_playlist_candidate_tracks_partial_shows_empty_state(
    client_factory, user, playlist
):
    client = client_factory(optional_user=user)
    response = client.get(
        f"/playlist/edit/{playlist.id}/candidate-tracks",
        params={"q": "zzz-no-such-track"},
    )

    assert response.status_code == 200
    assert "No tracks match your search." in response.text


def test_root_respects_explicit_all_limit(client_factory):
    client = client_factory()

    response = client.get("/?limit=all")

    assert response.status_code == 200
    assert 'data-initial-limit="all"' in response.text


def test_root_shows_scraping_page_when_initial_scrape_is_running(
    client_factory,
    monkeypatch,
    user,
):
    client = client_factory(optional_user=user)
    monkeypatch.setattr(scraping_service, "initial_scrape_in_progress", True)

    response = client.get("/")

    assert response.status_code == 200
    assert "scrap" in response.text.lower()


def test_rated_tracks_page_renders_existing_rating(
    client_factory,
    db_session,
    user,
    sample_tracks,
):
    rating = 8
    from app import models

    db_session.add(
        models.Rating(track_id=sample_tracks[0].id, user_id=user.id, rating=rating)
    )
    db_session.commit()

    client = client_factory(optional_user=user)
    response = client.get("/rated_tracks")

    assert response.status_code == 200
    assert "First Track" in response.text


def test_recently_added_excludes_old_tracks(client_factory, user, sample_tracks):
    client = client_factory(optional_user=user)

    response = client.get("/recently_added")

    assert response.status_code == 200
    assert "First Track" in response.text
    assert "Second Track" in response.text
    assert "Old Track" not in response.text


def test_recently_added_page_bounds_initial_render(client_factory, db_session):
    from datetime import datetime, timedelta, timezone

    from app import crud

    now = datetime.now(timezone.utc)
    for i in range(105):
        crud.create_track(
            db_session,
            {
                "title": f"Bulk Track {i}",
                "producer": "Producer A",
                "voicebank": "Miku",
                "published_date": now - timedelta(days=1),
                "link": f"https://example.com/bulk-{i}",
                "title_jp": "",
                "producer_jp": "",
                "voicebank_jp": "",
                "image_url": None,
                "rank": None,
            },
        )

    client = client_factory()
    response = client.get("/recently_added")

    assert response.status_code == 200
    assert len(re.findall(r"<tr\s+data-track-id=", response.text)) == 100
    assert 'data-initial-limit="100"' in response.text
    assert 'data-initial-total-pages="2"' in response.text


def test_recently_added_page_honors_limit_param(client_factory, db_session):
    from datetime import datetime, timedelta, timezone

    from app import crud

    now = datetime.now(timezone.utc)
    for i in range(30):
        crud.create_track(
            db_session,
            {
                "title": f"Small Track {i}",
                "producer": "Producer A",
                "voicebank": "Miku",
                "published_date": now - timedelta(days=1),
                "link": f"https://example.com/small-{i}",
                "title_jp": "",
                "producer_jp": "",
                "voicebank_jp": "",
                "image_url": None,
                "rank": None,
            },
        )

    client = client_factory()
    response = client.get("/recently_added", params={"limit": "25"})

    assert response.status_code == 200
    assert len(re.findall(r"<tr\s+data-track-id=", response.text)) == 25
    assert 'data-initial-limit="25"' in response.text
    assert 'data-initial-total-pages="2"' in response.text


def test_playlist_detail_page_accessible_to_others_if_public(
    client_factory,
    db_session,
    playlist,
):
    playlist.is_public = True
    db_session.commit()
    other_user = type("User", (), {"id": 999, "email": "other@example.com"})()
    client = client_factory(optional_user=other_user)

    response = client.get(f"/playlist/{playlist.id}")

    assert response.status_code == 200


def test_movers_page_shows_rises_new_and_dropped(client_factory, db_session):
    from datetime import datetime, timedelta, timezone

    from app import crud, models

    now = datetime.now(timezone.utc).replace(tzinfo=None)

    def make_track(title, rank):
        return crud.create_track(
            db_session,
            {
                "title": title,
                "producer": "Producer A",
                "voicebank": "Miku",
                "published_date": now - timedelta(days=30),
                "link": f"https://example.com/{title}",
                "title_jp": "",
                "producer_jp": "",
                "voicebank_jp": "",
                "image_url": None,
                "rank": rank,
            },
        )

    rise = make_track("Rise Track", 2)
    dropped = make_track("Dropped Track", None)
    make_track("New Track", 5)
    old_time = now - timedelta(days=40)
    db_session.add_all(
        [
            models.RankHistory(track_id=rise.id, rank=9, recorded_at=old_time),
            models.RankHistory(track_id=dropped.id, rank=4, recorded_at=old_time),
        ]
    )
    db_session.commit()
    client = client_factory()

    response = client.get("/movers", params={"period": "month"})

    assert response.status_code == 200
    assert "Chart Movers" in response.text
    assert "Rise Track" in response.text
    assert "+7" in response.text
    assert "New Track" in response.text
    assert "Dropped Track" in response.text
    assert "OUT" in response.text
    assert f'href="/track/{rise.id}"' in response.text

    invalid = client.get("/movers", params={"period": "bogus"})
    assert invalid.status_code == 200
    assert 'href="/movers?period=week"' in invalid.text
    assert 'aria-current="page"' in invalid.text


def test_movers_page_empty_state(client_factory):
    client = client_factory()

    response = client.get("/movers")

    assert response.status_code == 200
    assert "No changes in this period." in response.text
