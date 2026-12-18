import logging
import os
import time

from dotenv import load_dotenv
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request

load_dotenv()

from app import models
from app.auth import get_current_user
from app.config import is_local_mode
from app.services.metrics import prune as prune_request_metrics
from app.services.producer_profiles import (
    count_stale_profiles,
    refresh_stale_profiles,
)
from app.services.scraping import (
    read_scrape_status,
    scrape_and_populate_task,
    write_scrape_status,
)
from app.services.vocadb_songs import backfill_song_data, count_stale_songs

logger = logging.getLogger(__name__)

# Leave headroom under the 300s Hobby Fluid Compute limit for migrations,
# in-flight request timeout and commits after the budget expires.
VOCADB_CRON_BUDGET_SECONDS = 240.0
_VOCADB_PROFILE_SHARE = 0.4

router = APIRouter(tags=["Scraping"])


def require_cron_secret(request: Request) -> None:
    """Authorise scheduled calls via CRON_SECRET; shared by every cron endpoint."""
    cron_secret = os.environ.get("CRON_SECRET")
    if not cron_secret:
        raise HTTPException(
            status_code=503,
            detail="CRON_SECRET is not configured for scheduled tasks.",
        )
    if request.headers.get("Authorization") != f"Bearer {cron_secret}":
        raise HTTPException(status_code=401, detail="Unauthorized")


@router.post("/scrape")
def scrape_and_populate(
    background_tasks: BackgroundTasks,
    current_user: models.User = Depends(get_current_user),
):
    if not (current_user.is_admin or is_local_mode()):
        raise HTTPException(
            status_code=403, detail="Only admins can trigger scraping in cloud mode."
        )

    write_scrape_status("idle")
    background_tasks.add_task(scrape_and_populate_task)
    return {"message": "Scraping has been started in the background."}


@router.get("/api/cron/scrape")
def cron_scrape(
    background_tasks: BackgroundTasks, _: None = Depends(require_cron_secret)
):
    # Migrations first: on Vercel this daily cron is the only migration
    # trigger (startup migrations are disabled there), and background tasks
    # run sequentially, so the schema is current before anything else.
    from app.main import run_migrations

    background_tasks.add_task(run_migrations)
    background_tasks.add_task(prune_request_metrics)
    background_tasks.add_task(scrape_and_populate_task)
    return {"message": "Scraping task has been queued."}


@router.get("/api/cron/vocadb")
def cron_vocadb(_: None = Depends(require_cron_secret)):
    """Bounded VocaDB cache backfill/refresh for Hobby's scheduled runs."""
    # Migrations first: this cron can fire before the daily scrape cron, and
    # the VocaDB cache columns/tables may be new after a deploy.
    from app.main import run_migrations

    started = time.monotonic()
    run_migrations()
    budget_start = time.monotonic()
    deadline = budget_start + VOCADB_CRON_BUDGET_SECONDS
    profiles = refresh_stale_profiles(
        deadline=budget_start + VOCADB_CRON_BUDGET_SECONDS * _VOCADB_PROFILE_SHARE
    )
    songs = backfill_song_data(deadline=deadline)
    remaining_profiles = count_stale_profiles()
    remaining_songs = count_stale_songs()
    logger.info(
        "cron_vocadb profiles=%s songs=%s remaining_profiles=%s "
        "remaining_songs=%s elapsed=%.1fs",
        profiles,
        songs,
        remaining_profiles,
        remaining_songs,
        time.monotonic() - started,
    )
    return {
        "profiles_attempted": profiles,
        "songs_attempted": songs,
        "remaining_profiles": remaining_profiles,
        "remaining_songs": remaining_songs,
        "elapsed_seconds": round(time.monotonic() - started, 1),
    }


@router.get("/api/cron/bot-bsky")
def cron_bot_bsky(
    background_tasks: BackgroundTasks, _: None = Depends(require_cron_secret)
):
    # Imported lazily: atproto (and its cryptography/libipld/httpx tree) is only
    # needed by this endpoint, so it must not be imported on every cold start.
    from scripts.bot_daily_top import run_bsky_bot

    background_tasks.add_task(run_bsky_bot)
    return {"message": "Bluesky bot task has been queued."}


@router.get("/api/scrape-status")
def get_scrape_status():
    return {"status": read_scrape_status()}
