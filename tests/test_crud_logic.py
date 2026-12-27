from datetime import datetime

from app import crud, models


def test_import_export_playlists_round_trip(db_session, user, sample_tracks):
    created, updated = crud.import_playlists(
        db_session,
        user_id=user.id,
        data=[
            {
                "name": "Imported",
                "description": "desc",
                "tracks": [sample_tracks[1].link, sample_tracks[0].link],
            }
        ],
    )

    exported = crud.export_playlists(db_session, user.id)

    assert created == 1
    assert updated == 0
    assert exported == [
        {
            "name": "Imported",
            "description": "desc",
            "tracks": [sample_tracks[1].link, sample_tracks[0].link],
        }
    ]


def test_import_playlists_updates_existing_playlist_contents(
    db_session,
    user,
    sample_tracks,
    playlist,
):
    created, updated = crud.import_playlists(
        db_session,
        user_id=user.id,
        data=[
            {
                "name": playlist.name,
                "description": "changed",
                "tracks": [sample_tracks[1].link],
            }
        ],
    )

    exported = crud.export_single_playlist(db_session, playlist.id, user.id)

    assert created == 0
    assert updated == 1
    assert exported == {
        "name": "Favorites",
        "description": "Test playlist",
        "tracks": [sample_tracks[1].link],
    }


def test_rating_statistics_returns_distribution_and_top_entities(
    db_session,
    user,
):
    for idx, rating in enumerate([9, 8, 7], start=1):
        track_data = {
            "title": f"Track {idx}",
            "producer": "Producer A",
            "voicebank": "Miku",
            "published_date": __import__("datetime").datetime.now(),
            "link": f"https://example.com/stats/{idx}",
            "title_jp": "",
            "producer_jp": "",
            "voicebank_jp": "",
            "image_url": None,
            "rank": idx,
        }
        track = crud.create_track(db_session, track_data)
        db_session.add(models.Rating(track_id=track.id, user_id=user.id, rating=rating))
    db_session.commit()

    stats = crud.get_rating_statistics(db_session, user.id)

    assert stats["total_ratings"] == 3
    assert stats["average_rating"] == 8.0
    assert stats["median_rating"] == 8
    assert stats["top_producers"][0]["name"] == "Producer A"
    assert stats["top_voicebanks"][0]["name"] == "Miku"
    assert stats["rating_distribution"] == {9.0: 1, 8.0: 1, 7.0: 1}


def test_recommendations_prefer_matching_highly_rated_producer(
    db_session,
    user,
):
    rated_tracks = [
        ("Loved 1", "Producer A", "Miku", 10),
        ("Loved 2", "Producer A", "Miku", 9),
        ("Loved 3", "Producer A", "Miku", 9),
        ("Neutral", "Producer B", "Luka", 5),
    ]
    for idx, (title, producer, voicebank, rating) in enumerate(rated_tracks, start=1):
        track_data = {
            "title": title,
            "producer": producer,
            "voicebank": voicebank,
            "published_date": __import__("datetime").datetime.now(),
            "link": f"https://example.com/reco/rated/{idx}",
            "title_jp": "",
            "producer_jp": "",
            "voicebank_jp": "",
            "image_url": None,
            "rank": idx,
        }
        track = crud.create_track(db_session, track_data)
        db_session.add(models.Rating(track_id=track.id, user_id=user.id, rating=rating))

    recommended_data = {
        "title": "Should Recommend",
        "producer": "Producer A",
        "voicebank": "Miku",
        "published_date": __import__("datetime").datetime.now(),
        "link": "https://example.com/reco/candidate/1",
        "title_jp": "",
        "producer_jp": "",
        "voicebank_jp": "",
        "image_url": None,
        "rank": 10,
    }
    unrecommended_data = {
        "title": "Should Not Recommend",
        "producer": "Producer C",
        "voicebank": "Len",
        "published_date": __import__("datetime").datetime.now(),
        "link": "https://example.com/reco/candidate/2",
        "title_jp": "",
        "producer_jp": "",
        "voicebank_jp": "",
        "image_url": None,
        "rank": 11,
    }
    crud.create_track(db_session, recommended_data)
    crud.create_track(db_session, unrecommended_data)
    db_session.commit()

    recommendations = crud.get_recommended_tracks(db_session, user.id)

    assert recommendations
    assert recommendations[0].title == "Should Recommend"
    assert all(track.title != "Should Not Recommend" for track in recommendations)


def test_playlist_snapshot_filters_unrated_tracks(db_session, user, sample_tracks):
    db_session.add(
        models.Rating(track_id=sample_tracks[0].id, user_id=user.id, rating=8)
    )
    db_session.commit()

    snapshot = crud.get_playlist_snapshot(
        db_session,
        user_id=user.id,
        limit="1",
        rated_filter="unrated",
        rank_filter="all",
        sort_by="published_date",
        sort_dir="desc",
    )

    assert snapshot == [
        {"id": str(sample_tracks[1].id), "page": 1},
        {"id": str(sample_tracks[2].id), "page": 2},
    ]


def _collab_track(db_session, slug, producer, producer_jp=""):
    from datetime import datetime

    return crud.create_track(
        db_session,
        {
            "title": slug,
            "producer": producer,
            "voicebank": "Miku",
            "published_date": datetime.now(),
            "link": f"https://example.com/collab/{slug}",
            "title_jp": "",
            "producer_jp": producer_jp,
            "voicebank_jp": "",
            "image_url": None,
            "rank": None,
        },
    )


def test_collab_producer_links_combo_and_parts_with_jp_zip(db_session):
    track = _collab_track(
        db_session, "times", "Hitoshizuku × Yama△", "ひとしずく×やま△"
    )

    assert {p.name for p in track.producers} == {
        "Hitoshizuku × Yama△",
        "Hitoshizuku",
        "Yama△",
    }
    by_name = {p.name: p for p in track.producers}
    assert by_name["Hitoshizuku × Yama△"].name_jp == "ひとしずく×やま△"
    assert by_name["Hitoshizuku"].name_jp == "ひとしずく"
    assert by_name["Yama△"].name_jp == "やま△"


def test_ampersand_collabs_split_but_feat_and_plus_do_not(db_session):
    amp = _collab_track(db_session, "amp", "Aiobahn & TAK")
    assert {p.name for p in amp.producers} == {"Aiobahn & TAK", "Aiobahn", "TAK"}

    fullwidth = _collab_track(
        db_session, "fullwidth", "MikitoP＆ keeno", "みきとP ＆ keeno"
    )
    assert {p.name for p in fullwidth.producers} == {
        "MikitoP＆ keeno",
        "MikitoP",
        "keeno",
    }
    by_name = {p.name: p for p in fullwidth.producers}
    assert by_name["MikitoP"].name_jp == "みきとP"
    assert by_name["keeno"].name_jp == "keeno"

    plus = _collab_track(db_session, "plus", "Aiobahn +81 & Explorers of the Internet")
    assert {p.name for p in plus.producers} == {
        "Aiobahn +81 & Explorers of the Internet",
        "Aiobahn +81",
        "Explorers of the Internet",
    }

    feat = _collab_track(db_session, "feat", "沫尾 feat. KAITO")
    assert {p.name for p in feat.producers} == {"沫尾 feat. KAITO"}


def _mover_track(db_session, title, rank, producer="Producer A"):
    return crud.create_track(
        db_session,
        {
            "title": title,
            "producer": producer,
            "voicebank": "Miku",
            "published_date": datetime(2026, 1, 1),
            "link": f"https://example.com/movers/{title}",
            "title_jp": "",
            "producer_jp": "",
            "voicebank_jp": "",
            "image_url": None,
            "rank": rank,
        },
    )


def test_get_chart_movers_compares_against_cutoff_snapshot(db_session):
    from datetime import timedelta, timezone

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    before_cutoff = now - timedelta(days=10)
    after_cutoff = now - timedelta(days=1)

    rise = _mover_track(db_session, "Rise", 3)
    rise2 = _mover_track(db_session, "Rise2", 5)
    fall = _mover_track(db_session, "Fall", 12)
    same = _mover_track(db_session, "Same", 4)
    new = _mover_track(db_session, "New", 7)
    dropped = _mover_track(db_session, "Dropped", None)

    rows = [
        (rise, 20, before_cutoff),
        (rise, 15, after_cutoff),  # after cutoff: must not be the baseline
        (rise2, 10, before_cutoff),
        (fall, 2, before_cutoff),
        (same, 4, before_cutoff),
        (new, 9, after_cutoff),  # only after cutoff -> still a new entry
        (dropped, 6, before_cutoff),
    ]
    db_session.add_all(
        [
            models.RankHistory(track_id=track.id, rank=rank, recorded_at=when)
            for track, rank, when in rows
        ]
    )
    db_session.commit()

    movers = crud.get_chart_movers(db_session, days=7)

    assert [(t.title, delta) for t, delta in movers["rises"]] == [
        ("Rise", 17),
        ("Rise2", 5),
    ]
    assert [(t.title, delta) for t, delta in movers["falls"]] == [("Fall", -10)]
    assert [t.title for t in movers["new"]] == ["New"]
    assert [(t.title, prev) for t, prev in movers["dropped"]] == [("Dropped", 6)]


def test_get_new_tracks_orders_by_first_seen_and_filters_producer(db_session):
    from datetime import timedelta, timezone

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    older = _mover_track(db_session, "Older", 1)
    newer = _mover_track(db_session, "Newer", 2)
    other = _mover_track(db_session, "Other", 3, producer="Producer B")

    db_session.add_all(
        [
            models.RankHistory(
                track_id=older.id, rank=2, recorded_at=now - timedelta(days=5)
            ),
            models.RankHistory(
                track_id=older.id, rank=1, recorded_at=now - timedelta(days=2)
            ),
            models.RankHistory(
                track_id=newer.id, rank=2, recorded_at=now - timedelta(days=1)
            ),
            models.RankHistory(
                track_id=other.id, rank=3, recorded_at=now - timedelta(days=3)
            ),
        ]
    )
    db_session.commit()

    all_new = crud.get_new_tracks(db_session)
    assert [t.title for t, _ in all_new] == ["Newer", "Other", "Older"]

    producer = db_session.query(models.Producer).filter_by(name="Producer A").one()
    by_producer = crud.get_new_tracks(db_session, producer_id=producer.id)
    assert [t.title for t, _ in by_producer] == ["Newer", "Older"]
