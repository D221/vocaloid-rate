import logging
import os
import re
import sys
import threading
import time
import webbrowser
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select

from app import crud, models
from app.auth import authenticate_user, get_current_user, get_optional_current_user
from app.config import (
    is_local_auth_mode,
    should_run_migrations_on_startup,
    should_use_secure_cookies,
)
from app.constants import (
    BASE_DIR,
    STATIC_DIR,
    VALID_PAGE_LIMITS,
    set_resource_base_path,
)
from app.database import SessionLocal
from app.dependencies import get_db, templates
from app.routers import (
    auth,
    feeds,
    pages,
    playlists,
    scraping,
    sitemap,
    tracks,
    vocadb,
)
from app.services import metrics
from app.services.scraping import (
    initial_scrape_task,
    set_initial_scrape_in_progress,
    write_scrape_status,
)
from app.utils.view_helpers import time_ago_filter

logger = logging.getLogger(__name__)


logging.basicConfig(level=logging.INFO, format="%(levelname)s:%(name)s:%(message)s")

__all__ = [
    "app",
    "authenticate_user",
    "crud",
    "get_current_user",
    "get_db",
    "get_optional_current_user",
    "is_local_auth_mode",
    "should_use_secure_cookies",
]

# Module import start, used to log cold-start init wall time in the lifespan.
_PROCESS_START = time.perf_counter()
_PROCESS_CPU_START = time.process_time()

# Reject page numbers beyond this as absurd (no legitimate view goes this deep).
_MAX_PAGE = 100_000

# Simple bot/human classifier for the request log (best-effort, no dependency).
_BOT_UA_RE = re.compile(
    r"(?i)(bot|crawl|spider|slurp|bingpreview|headless|phantom|selenium|"
    r"scrapy|facebookexternalhit|whatsapp|telegram|discord|semrush|ahrefs|"
    r"mj12|dotbot|petalbot|yandex|baidu|duckduck|applebot|google)"
)


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _ua_class(user_agent: str) -> str:
    return "bot" if _BOT_UA_RE.search(user_agent or "") else "human"


def _cache_status(cache_control: str | None) -> str:
    if not cache_control:
        return "none"
    value = cache_control.lower()
    if "no-store" in value:
        return "no-store"
    if "private" in value:
        return "private"
    if "s-maxage" in value or "public" in value:
        return "public"
    return "none"


def _resource_base_path() -> Path:
    if getattr(sys, "frozen", False):
        # _MEIPASS is injected at runtime by PyInstaller, so it is not a real
        # attribute on sys and getattr keeps type checkers happy.
        return Path(str(getattr(sys, "_MEIPASS")))  # noqa: B009
    return Path(__file__).resolve().parent.parent


def run_migrations() -> None:
    """Upgrade the database schema to Alembic head (idempotent).

    Runs on startup everywhere except Vercel, where the daily cron
    (/api/cron/scrape) calls it instead — serverless instances must not
    race DDL migrations on cold start.
    """
    # Imported lazily: alembic is only needed when migrations actually run.
    from alembic.config import Config

    from alembic import command

    alembic_cfg = Config(str(_resource_base_path() / "alembic.ini"))
    command.upgrade(alembic_cfg, "head")


@asynccontextmanager
async def app_lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    resource_base_path = _resource_base_path()
    set_resource_base_path(resource_base_path)

    if should_run_migrations_on_startup():
        run_migrations()
    else:
        logger.info("Skipping Alembic migrations on startup.")

    db = SessionLocal()
    try:
        # Count rows without selecting columns: a deploy can land before pending
        # migrations run via cron, and selecting new columns here would break
        # startup and block that cron from ever reaching the migration step.
        track_count = db.execute(
            select(func.count()).select_from(models.Track)
        ).scalar_one()
    finally:
        db.close()

    if track_count == 0:
        logger.info("Database is empty. Starting initial scrape.")
        set_initial_scrape_in_progress(True)
        write_scrape_status("in_progress")
        scrape_thread = threading.Thread(target=initial_scrape_task)
        scrape_thread.start()

    if getattr(sys, "frozen", False):
        # Match the port the bundled server listens on (UVICORN_PORT or 8000).
        port = os.environ.get("UVICORN_PORT", "8000")
        threading.Timer(
            1.5, lambda: webbrowser.open(f"http://localhost:{port}")
        ).start()

    logger.info(
        "startup: init_ms=%.0f init_cpu_ms=%.0f",
        (time.perf_counter() - _PROCESS_START) * 1000.0,
        (time.process_time() - _PROCESS_CPU_START) * 1000.0,
    )
    print("--- Application startup complete. ---")
    yield
    print("--- Application shutting down. ---")


app = FastAPI(lifespan=app_lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1000)

# Only routes whose output is identical for every visitor (independent of
# cookies, locale and auth) are edge-cacheable. Everything else is dynamic and
# marked private/no-store so it is never stored in a shared cache.
_PUBLIC_CACHE_PATHS = frozenset({"/robots.txt", "/sitemap.xml"})
_PUBLIC_CACHE_CONTROL = "public, max-age=0, s-maxage=60, stale-while-revalidate=300"


@app.middleware("http")
async def guard_heavy_queries(request: Request, call_next) -> Response:
    """Reject absurd pagination params early with 400 so crawlers cannot force
    pathological queries (e.g. limit=notanumber, page=99999999)."""
    if request.method in ("GET", "HEAD"):
        limit = request.query_params.get("limit")
        if limit is not None and limit not in VALID_PAGE_LIMITS and not limit.isdigit():
            return JSONResponse({"detail": "Invalid limit."}, status_code=400)
        page = request.query_params.get("page")
        if page is not None:
            try:
                # Non-positive pages are clamped by the route; only reject
                # non-numeric or absurdly large values here.
                if int(page) > _MAX_PAGE:
                    raise ValueError
            except ValueError:
                return JSONResponse({"detail": "Invalid page."}, status_code=400)
    return await call_next(request)


@app.middleware("http")
async def add_cache_control_header(request: Request, call_next) -> Response:
    response = await call_next(request)
    path = request.url.path

    if path.startswith("/static/"):
        # Local/dev only: on Vercel /static is served from public/ by the CDN
        # (see vercel.json), so this branch is not reached there.
        if path == "/static/sw.js":
            response.headers["Cache-Control"] = "public, max-age=0, must-revalidate"
        else:
            response.headers["Cache-Control"] = (
                "public, max-age=0, s-maxage=86400, stale-while-revalidate=604800"
            )
        return response

    # Respect an explicit cache-control set by a route (e.g. sitemap, translations).
    if "cache-control" in response.headers:
        return response

    # Never cache error responses (e.g. guard 400s) at the edge.
    if response.status_code != 200:
        return response

    if request.method not in ("GET", "HEAD"):
        return response

    # Only truly identical-for-everyone routes are shared-cacheable.
    if path in _PUBLIC_CACHE_PATHS:
        response.headers["Cache-Control"] = _PUBLIC_CACHE_CONTROL
        return response

    # Everything else may depend on cookies/locale/auth -> never shared-cache.
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.middleware("http")
async def log_request_metrics(request: Request, call_next) -> Response:
    """Env-gated per-request telemetry.

    LOG_REQUEST_METRICS=1 -> one log line per request (short diagnostic windows).
    RECORD_METRICS_SAMPLE=N -> append ~1/N requests to the request_metrics table
    (durable, for daily aggregation; Hobby logs only retain ~1h). Both are
    fail-open. See docs/observability.md.
    """
    cold = metrics.is_cold_start()
    do_log = _env_flag("LOG_REQUEST_METRICS")
    do_record = metrics.enabled()
    if not do_log and not do_record:
        return await call_next(request)

    wall_start = time.perf_counter()
    cpu_start = time.process_time()
    response = await call_next(request)
    wall_ms = (time.perf_counter() - wall_start) * 1000.0
    cpu_ms = (time.process_time() - cpu_start) * 1000.0

    route = request.scope.get("route")
    path_template = getattr(route, "path", None) or request.url.path
    bytes_header = response.headers.get("content-length", "0")
    try:
        bytes_sent = int(bytes_header)
    except ValueError:
        bytes_sent = 0
    ua_class = _ua_class(request.headers.get("user-agent", ""))
    if do_log:
        logger.info(
            "REQ method=%s path=%s status=%s wall_ms=%.1f cpu_ms=%.1f bytes=%s "
            "ua=%s cache=%s cold=%s",
            request.method,
            path_template,
            response.status_code,
            wall_ms,
            cpu_ms,
            bytes_header,
            ua_class,
            _cache_status(response.headers.get("cache-control")),
            cold,
        )
    if do_record:
        metrics.record(
            path_template, response.status_code, ua_class, cpu_ms, bytes_sent, cold
        )
    return response


@app.get("/static/sw.js", tags=["Internal"])
async def serve_sw(_request: Request) -> Response:
    sw_path = BASE_DIR / "static" / "sw.js"
    if not sw_path.exists():
        raise HTTPException(status_code=404, detail="Service worker not found.")

    return Response(
        content=sw_path.read_text(encoding="utf-8"),
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/"},
    )


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates.env.filters["time_ago"] = time_ago_filter

app.include_router(auth.router)
app.include_router(scraping.router)
app.include_router(vocadb.router)
app.include_router(playlists.router)
app.include_router(tracks.router)
app.include_router(pages.router)
app.include_router(sitemap.router)
app.include_router(feeds.router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
