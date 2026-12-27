from datetime import datetime
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

from app import crud, models


def _add_track(db, title, link, rank, first_seen, producer="Producer A"):
    track = crud.create_track(
        db,
        {
            "title": title,
            "producer": producer,
            "voicebank": "Miku",
            "published_date": datetime(2026, 1, 1),
            "link": link,
            "title_jp": "",
            "producer_jp": "",
            "voicebank_jp": "",
            "image_url": None,
            "rank": rank,
        },
    )
    db.add(models.RankHistory(track_id=track.id, rank=rank, recorded_at=first_seen))
    db.commit()
    return track


def test_new_tracks_feed_lists_tracks_newest_first(client_factory, db_session):
    older = _add_track(
        db_session, "Older Song", "https://example.com/old", 5, datetime(2026, 1, 2)
    )
    newer = _add_track(
        db_session,
        "Newer Song",
        "https://example.com/new",
        3,
        datetime(2026, 1, 5),
        producer="Producer B",
    )
    client = client_factory()

    response = client.get("/feeds/new.xml")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/rss+xml")
    assert "public" in response.headers["cache-control"]
    root = ElementTree.fromstring(response.content)
    items = root.findall("./channel/item")
    assert [item.findtext("title") for item in items] == ["Newer Song", "Older Song"]
    first = items[0]
    assert (first.findtext("link") or "").endswith(f"/track/{newer.id}")
    assert (first.findtext("guid") or "").endswith(f"/track/{newer.id}")
    assert parsedate_to_datetime(first.findtext("pubDate") or "").year == 2026
    assert "Producer B - Miku" == first.findtext("description")
    assert (items[1].findtext("link") or "").endswith(f"/track/{older.id}")


def test_producer_feed_filters_by_producer_and_404s_unknown(client_factory, db_session):
    _add_track(db_session, "By A", "https://example.com/a", 1, datetime(2026, 1, 2))
    _add_track(
        db_session,
        "By B",
        "https://example.com/b",
        2,
        datetime(2026, 1, 3),
        producer="Producer B",
    )
    client = client_factory()

    response = client.get("/feeds/producer/Producer%20A.xml")

    assert response.status_code == 200
    root = ElementTree.fromstring(response.content)
    titles = [item.findtext("title") for item in root.findall("./channel/item")]
    assert titles == ["By A"]
    assert root.findtext("./channel/title") == "Producer A - New Tracks"

    assert client.get("/feeds/producer/Unknown.xml").status_code == 404


def test_producer_page_links_its_feed_and_pages_advertise_global_feed(
    client_factory, db_session
):
    _add_track(db_session, "By A", "https://example.com/a", 1, datetime(2026, 1, 2))
    client = client_factory()

    producer_response = client.get("/producer/Producer%20A")
    assert producer_response.status_code == 200
    assert "/feeds/producer/Producer%20A.xml" in producer_response.text

    about_response = client.get("/about")
    assert 'rel="alternate"' in about_response.text
    assert 'href="/feeds/new.xml"' in about_response.text
