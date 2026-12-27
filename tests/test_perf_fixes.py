"""Tests for performance fixes (Phase 3).

Each test maps to a specific fix so regressions are caught at the right layer.
"""

import pytest

from app.constants import MAX_UNAUTHENTICATED_LIMIT
from app.utils.view_helpers import build_limit_offset, limit_ceiling


@pytest.fixture(autouse=True)
def no_live_vocadb(monkeypatch):
    monkeypatch.setattr("app.vocadb.fetch_artist", lambda name: None)


# --- Fix 2: cap limit=all for unauthenticated requests -----------------------


def test_build_limit_offset_clamps_all_for_anonymous():
    total = 10_000
    limit_val, total_pages, skip = build_limit_offset(
        "all", total, page=1, ceiling=MAX_UNAUTHENTICATED_LIMIT
    )
    assert limit_val == MAX_UNAUTHENTICATED_LIMIT
    assert skip == 0
    assert total_pages == (total + limit_val - 1) // limit_val


def test_build_limit_offset_all_unlimited_for_authenticated():
    total = 10_000
    limit_val, _, _ = build_limit_offset("all", total, page=1, ceiling=None)
    assert limit_val == total


def test_build_limit_offset_clamps_oversized_numeric_limit():
    limit_val, _, _ = build_limit_offset(
        "9999", 10_000, page=1, ceiling=MAX_UNAUTHENTICATED_LIMIT
    )
    assert limit_val == MAX_UNAUTHENTICATED_LIMIT


def test_limit_ceiling_none_for_user_capped_for_anonymous():
    assert limit_ceiling(None) == MAX_UNAUTHENTICATED_LIMIT
    assert limit_ceiling(object()) is None


def test_get_tracks_partial_defaults_to_100(client_factory, sample_tracks):
    client = client_factory()
    response = client.get("/_/get_tracks")
    assert response.status_code == 200
    assert response.json()["pagination"]["limit"] == "100"


# --- Fix 3: memoize translations per locale -----------------------------------


def test_translations_are_memoized_per_locale():
    from app.dependencies import _load_translations, get_translations

    _load_translations.cache_clear()
    first = get_translations("en")
    second = get_translations("en")
    assert first is second
    assert _load_translations.cache_info().hits >= 1


# --- Fix 4: cache-control policy ----------------------------------------------


def test_robots_is_publicly_cacheable(client_factory):
    client = client_factory()
    response = client.get("/robots.txt")
    cache = response.headers["cache-control"]
    assert cache.startswith("public")
    assert "s-maxage=" in cache
    assert "stale-while-revalidate=" in response.headers["cache-control"]


def test_snapshot_is_private_no_store(client_factory, sample_tracks):
    client = client_factory()
    response = client.get("/api/playlist-snapshot")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"


def test_personalised_request_is_private_no_store(client_factory, sample_tracks):
    client = client_factory()
    # A session cookie marks the response as personalised even on a public path.
    client.cookies.set("access_token", "session-token")
    response = client.get("/api/playlist-snapshot")
    assert response.headers["cache-control"] == "private, no-store"


# --- Fix 5: atproto is not imported on cold start -----------------------------


def test_atproto_not_imported_on_cold_start():
    import os
    import subprocess
    import sys
    from pathlib import Path

    project_root = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(project_root)
    code = "import sys; import app.main; print('atproto' in sys.modules)"
    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(project_root),
        env=env,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "False"


# --- Fix 6: producer/voicebank pages cap rendered tracks ----------------------


def test_producer_page_caps_rendered_tracks(client_factory, db_session):
    from datetime import datetime, timezone

    from app import models
    from app.constants import ENTITY_PAGE_LIMIT

    producer = models.Producer(name="Prolific", name_jp="P")
    db_session.add(producer)
    db_session.flush()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    total = ENTITY_PAGE_LIMIT + 5
    for i in range(total):
        track = models.Track(
            title=f"T{i}",
            producer="Prolific",
            voicebank="V",
            published_date=now,
            link=f"https://x/{i}",
            rank=None,
        )
        db_session.add(track)
        db_session.flush()
        track.producers.append(producer)
    db_session.commit()

    client = client_factory()
    response = client.get("/producer/Prolific")
    assert response.status_code == 200
    rendered = response.text.count("truncate font-bold text-cyan-text")
    assert rendered == ENTITY_PAGE_LIMIT


# --- Fix 7: bot guard rejects absurd query params -----------------------------


def test_absurd_limit_is_rejected(client_factory, sample_tracks):
    client = client_factory()
    assert client.get("/_/get_tracks?limit=abc").status_code == 400
    assert client.get("/?page=notanumber").status_code == 400
    assert client.get("/?page=99999999").status_code == 400


def test_valid_limit_all_is_allowed(client_factory, sample_tracks):
    client = client_factory()
    assert client.get("/?limit=all").status_code == 200


def test_robots_disallows_heavy_paths(client_factory):
    client = client_factory()
    body = client.get("/robots.txt").text
    assert "Disallow: /_/" in body
    assert "Disallow: /api/" in body
    assert "Disallow: /*?limit=all" in body
    # ?lang= variants canonicalize to the no-lang URL; don't spend crawl
    # budget fetching duplicates of every page.
    assert "Disallow: /*?lang=" in body


# --- Phase 4: env-gated request metrics log -----------------------------------


def test_request_metrics_logged_when_enabled(
    client_factory, monkeypatch, caplog, sample_tracks
):
    import logging

    monkeypatch.setenv("LOG_REQUEST_METRICS", "1")
    client = client_factory()
    with caplog.at_level(logging.INFO, logger="app.main"):
        client.get("/robots.txt")
    messages = [r.getMessage() for r in caplog.records]
    assert any(
        "REQ method=GET" in m and "path=/robots.txt" in m and "status=200" in m
        for m in messages
    )


def test_request_metrics_disabled_by_default(client_factory, caplog, sample_tracks):
    import logging

    client = client_factory()
    with caplog.at_level(logging.INFO, logger="app.main"):
        client.get("/robots.txt")
    assert not any("REQ method=" in r.getMessage() for r in caplog.records)


# --- Task A3: static assets are edge-cacheable (CDN, not per-view function) ---


def test_static_assets_are_edge_cacheable(client_factory):
    client = client_factory()
    asset = client.get("/static/js/global.js")
    assert asset.status_code == 200
    assert "s-maxage=" in asset.headers["cache-control"]
    sw = client.get("/static/sw.js")
    assert "must-revalidate" in sw.headers["cache-control"]


# --- Task B2: cache safety across route classes -------------------------------


def _client_with(client_factory, **cookies):
    client = client_factory()
    for k, v in cookies.items():
        client.cookies.set(k, v)
    return client


def test_dynamic_routes_are_private_no_store_for_everyone(
    client_factory, sample_tracks
):
    # /, /producer/*, snapshot, /_/get_tracks depend on cookies/locale/auth and
    # must never be stored in a shared cache.
    client = _client_with(client_factory, language="en")
    for path in (
        "/",
        "/producer/Producer%20A",
        "/api/playlist-snapshot",
        "/_/get_tracks",
    ):
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.headers["cache-control"] == "private, no-store", (
            path,
            r.headers.get("cache-control"),
        )


def test_anon_then_logged_in_same_url_not_cross_served(client_factory, sample_tracks):
    anon = client_factory()
    r1 = anon.get("/")
    assert r1.headers["cache-control"] == "private, no-store"
    logged = _client_with(client_factory, access_token="session", language="en")
    r2 = logged.get("/")
    assert r2.headers["cache-control"] == "private, no-store"
    # no-store means a shared cache stores neither, so the second request is
    # never served the first's body.
    assert "no-store" in r1.headers["cache-control"]
    assert "no-store" in r2.headers["cache-control"]


def test_logged_in_user_gets_private_no_store(client_factory, sample_tracks):
    client = _client_with(client_factory, access_token="session", language="en")
    for path in ("/", "/producer/Producer%20A", "/api/playlist-snapshot"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert r.headers["cache-control"] == "private, no-store", (
            path,
            r.headers.get("cache-control"),
        )


def test_sitemap_and_robots_always_public(client_factory, sample_tracks):
    client = _client_with(client_factory, access_token="session")
    assert client.get("/sitemap.xml").headers["cache-control"].startswith("public")
    assert client.get("/robots.txt").headers["cache-control"].startswith("public")


def test_error_response_is_not_edge_cached(client_factory, sample_tracks):
    client = client_factory()
    r = client.get("/?page=notanumber")
    assert r.status_code == 400
    assert "s-maxage" not in r.headers.get("cache-control", "")


# --- Task B3: guard must not block real frontend requests ---------------------


def test_guard_allows_real_frontend_params(client_factory, sample_tracks):
    client = client_factory()
    params = {
        "page": "2",
        "limit": "100",
        "rated_filter": "all",
        "title_filter": "a",
        "producer_filter": "b",
        "voicebank_filter": "c",
        "sort_by": "title",
        "sort_dir": "desc",
        "rank_filter": "ranked",
        "exact_rating_filter": "8",
        "lang": "en",
    }
    assert client.get("/", params=params).status_code == 200
    assert client.get("/_/get_tracks", params=params).status_code == 200
    assert client.get("/recently_added", params=params).status_code == 200


def test_guard_allows_all_page_size_variants(client_factory, sample_tracks):
    client = client_factory()
    for lim in ("all", "25", "50", "100", "250", "1"):
        r = client.get("/_/get_tracks", params={"limit": lim, "page": "1"})
        assert r.status_code == 200, lim


def test_guard_allows_sort_and_search_variants(client_factory, sample_tracks):
    client = client_factory()
    for sort_by in ("published_date", "title", "rank", "rank_change", "rating"):
        r = client.get("/", params={"sort_by": sort_by, "sort_dir": "asc"})
        assert r.status_code == 200, sort_by


# --- Task D: durable sampled metrics recorder ---------------------------------


def test_metrics_record_and_prune(monkeypatch, session_factory, db_session):
    from app import models
    from app.services import metrics

    monkeypatch.setenv("RECORD_METRICS_SAMPLE", "1")
    monkeypatch.setattr(metrics, "SessionLocal", session_factory)
    metrics.record("/producer/{producer_name}", 200, "bot", 12.5, 1000, False)
    metrics.record("/", 200, "human", 50.0, 2000, True)
    rows = db_session.query(models.RequestMetric).all()
    assert len(rows) == 2
    assert metrics.prune(days=-1) == 2  # negative cutoff removes everything


def test_metrics_fail_open(monkeypatch):
    from app.services import metrics

    monkeypatch.setenv("RECORD_METRICS_SAMPLE", "1")

    def boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(metrics, "SessionLocal", boom)
    # Must not raise even though the write fails.
    metrics.record("/", 200, "human", 1.0, 0, False)


def test_metrics_disabled_by_default(monkeypatch, session_factory, db_session):
    from app import models
    from app.services import metrics

    monkeypatch.delenv("RECORD_METRICS_SAMPLE", raising=False)
    monkeypatch.setattr(metrics, "SessionLocal", session_factory)
    metrics.record("/", 200, "human", 1.0, 0, False)
    assert db_session.query(models.RequestMetric).count() == 0


# --- Item 1: static served from public/ (CDN), url_for unchanged --------------


def test_vercel_serves_static_from_public_dir():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    cfg = json.loads((root / "vercel.json").read_text(encoding="utf-8"))
    assert cfg["outputDirectory"] == "public"
    assert cfg["buildCommand"] == "npm run vercel-build"
    pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
    assert "vercel-build" in pkg["scripts"]
    # Catch-all rewrite still present (public/ is matched before it).
    assert any(r.get("source") == "/(.*)" for r in cfg["rewrites"])
    # Static cache header rule present.
    assert any(h.get("source") == "/static/(.*)" for h in cfg["headers"])


def test_static_url_prefix_unchanged():
    # url_for('static', path=...) resolves to /static/... which public/static
    # (Vercel) and the StaticFiles mount (local) both serve.
    from app.constants import STATIC_DIR

    assert STATIC_DIR.name == "static"


def test_metrics_warns_once_when_table_missing(monkeypatch, caplog):
    import logging

    from app.services import metrics

    monkeypatch.setenv("RECORD_METRICS_SAMPLE", "1")
    monkeypatch.setattr(metrics, "_warned_missing", False)

    def boom():
        raise RuntimeError('relation "request_metrics" does not exist')

    monkeypatch.setattr(metrics, "SessionLocal", boom)
    with caplog.at_level(logging.WARNING, logger="app.services.metrics"):
        metrics.record("/", 200, "human", 1.0, 0, False)
        metrics.record("/", 200, "human", 1.0, 0, False)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1


# --- Round 2: sort whitelist, global rank-change order, snapshot ceiling ------


def test_unknown_sort_value_is_ignored(client_factory, sample_tracks):
    client = client_factory()
    # These used to reach getattr(models.Track, sort_by) and 500 on .asc().
    for sort_by in ("metadata", "to_dict", "nope"):
        r = client.get("/_/get_tracks", params={"sort_by": sort_by})
        assert r.status_code == 200, sort_by


def test_rank_change_order_spans_the_whole_result_set(db_session):
    from datetime import datetime

    from app import crud, models

    db = db_session
    for i, (rank, previous) in enumerate(
        [(1, 1), (2, 6), (3, 3), (4, 4), (5, 2), (6, 6)]
    ):
        track = models.Track(
            title=f"T{i}",
            producer="P",
            voicebank="V",
            published_date=datetime(2026, 1, 1),
            link=f"https://x/{i}",
            rank=rank,
        )
        db.add(track)
        db.flush()
        db.add(
            models.RankHistory(
                track_id=track.id, rank=previous, recorded_at=datetime(2026, 1, 1)
            )
        )
        db.add(
            models.RankHistory(
                track_id=track.id, rank=rank, recorded_at=datetime(2026, 1, 2)
            )
        )
    db.commit()

    page = crud.get_tracks(
        db, limit=2, sort_by="rank_change", sort_dir="desc", rank_filter="all"
    )

    # Biggest movers first: T1 (+4), T4 (-3). Not just the page sorted by rank.
    assert [t.title for t in page] == ["T1", "T4"]


def test_snapshot_ceiling_caps_anonymous_ids():
    from app import crud

    ids = list(range(600))

    assert len(crud._calculate_snapshot(ids, "10000", ceiling=500)) == 500
    # Authenticated callers keep every id, as before.
    assert len(crud._calculate_snapshot(ids, "10000", ceiling=None)) == 600
    # A normal page size is never truncated, only page-numbered.
    snapshot = crud._calculate_snapshot(ids[:3], "1", ceiling=500)
    assert [entry["page"] for entry in snapshot] == [1, 2, 3]


def test_authenticated_track_list_keeps_rank_change_order(
    client_factory, db_session, user
):
    from datetime import datetime

    from app import models

    for i, (rank, previous) in enumerate(
        [(1, 1), (2, 6), (3, 3), (4, 4), (5, 2), (6, 6)]
    ):
        track = models.Track(
            title=f"Mover{i}",
            producer="P",
            voicebank="V",
            published_date=datetime(2026, 1, 1),
            link=f"https://x/m{i}",
            rank=rank,
        )
        db_session.add(track)
        db_session.flush()
        db_session.add(
            models.RankHistory(
                track_id=track.id, rank=previous, recorded_at=datetime(2026, 1, 1)
            )
        )
        db_session.add(
            models.RankHistory(
                track_id=track.id, rank=rank, recorded_at=datetime(2026, 1, 2)
            )
        )
    db_session.commit()

    client = client_factory(current_user=user)
    response = client.get(
        "/_/get_tracks",
        params={"sort_by": "rank_change", "sort_dir": "desc", "limit": "2"},
    )

    assert response.status_code == 200
    html = response.json()["table_body_html"]
    # The two biggest movers must land on page 1 for logged-in users too (the
    # removed re-fetch used to re-order the page by rank).
    assert "Mover1" in html
    assert "Mover4" in html
