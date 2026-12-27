import json
import re
from datetime import datetime, timezone
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import crud, models
from app.auth import get_optional_current_user
from app.config import get_public_base_url
from app.constants import ENTITY_PAGE_LIMIT, VALID_PAGE_LIMITS
from app.dependencies import (
    Translations,
    get_db,
    get_slim_mode,
    get_translations,
    locale_template_response,
)
from app.services.producer_profiles import (
    get_producer_profile,
    get_voicebank_profile,
)
from app.services.scraping import is_initial_scrape_in_progress
from app.services.vocadb_songs import get_related_songs, get_song
from app.utils.view_helpers import (
    build_limit_offset,
    collect_producers_and_voicebanks,
    get_user_filter_options,
    limit_ceiling,
    serialize_tracks,
)

router = APIRouter(tags=["Pages"])


def _main_module():
    from app import main

    return main


def _require_current_user(current_user: models.User | None) -> models.User:
    if current_user is None:
        raise HTTPException(status_code=307, headers={"location": "/login"})
    return current_user


def _get_locale(translations: Translations) -> str:
    return translations.info()["language"]


def _tracks_by_newest(tracks: list[models.Track]) -> list[models.Track]:
    return sorted(
        tracks,
        key=lambda track: track.published_date or datetime.min,
        reverse=True,
    )


def _cached_profile_images(entities: list) -> dict[int, str]:
    """Avatar map from already cached profiles; never calls VocaDB."""
    images: dict[int, str] = {}
    for entity in entities:
        if not entity.vocadb_data:
            continue
        try:
            profile = json.loads(entity.vocadb_data)
        except ValueError:
            continue
        if isinstance(profile, dict) and profile.get("image_url"):
            images[entity.id] = profile["image_url"]
    return images


async def _render_page(
    template_name: str,
    request: Request,
    translations: Translations,
    context: dict,
):
    return await locale_template_response(
        template_name,
        context,
        request=request,
        translations=translations,
    )


@router.get("/rated_tracks")
async def read_rated_tracks(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    page: int = 1,
    limit: str = "all",
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    sort_by: str | None = None,
    sort_dir: str = "asc",
    exact_rating_filter: int | None = None,
    translations: Translations = Depends(get_translations),
):
    if current_user is None:
        return RedirectResponse(url="/login")
    user = _require_current_user(current_user)

    locale = _get_locale(translations)
    if not sort_by:
        sort_by = "rating"
        sort_dir = "desc"

    filters = {
        "title_filter": title_filter,
        "producer_filter": producer_filter,
        "voicebank_filter": voicebank_filter,
        "exact_rating_filter": exact_rating_filter,
    }

    total_tracks = crud.get_tracks_count(
        db,
        user_id=user.id,
        rated_filter="rated",
        title_filter=title_filter,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        exact_rating_filter=exact_rating_filter,
        rank_filter="all",
        locale=locale,
    )

    limit_val, total_pages, skip = build_limit_offset(
        limit, total_tracks, page, ceiling=limit_ceiling(current_user)
    )

    tracks = crud.get_tracks(
        db,
        user_id=user.id,
        skip=skip,
        limit=limit_val,
        rated_filter="rated",
        title_filter=title_filter,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        sort_by=sort_by,
        sort_dir=sort_dir,
        exact_rating_filter=exact_rating_filter,
        rank_filter="all",
        locale=locale,
    )

    all_producers, all_voicebanks = get_user_filter_options(db, locale)
    stats = crud.get_rating_statistics(db, user_id=user.id, locale=locale)

    context = {
        "request": request,
        "_": translations.gettext,
        "tracks": tracks,
        "tracks_json": serialize_tracks(tracks),
        "all_producers": all_producers,
        "all_voicebanks": all_voicebanks,
        "stats": stats,
        "filters": filters,
        "pagination": {
            "page": page,
            "limit": limit,
            "total_pages": total_pages,
            "total_tracks": total_tracks,
        },
    }

    return await _render_page("rated.html", request, translations, context)


@router.get("/robots.txt", response_class=Response)
async def get_robots_txt():
    base_url = get_public_base_url()
    content = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /_/\n"
        "Disallow: /api/\n"
        "Disallow: /*?limit=all\n"
        "Disallow: /*?lang=\n"
        f"Sitemap: {base_url}/sitemap.xml\n"
    )
    return Response(content=content, media_type="text/plain")


@router.get("/about")
async def view_about_page(
    request: Request,
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
):
    _ = translations.gettext
    context = {
        "request": request,
        "current_user": current_user,
        "_": _,
        "title": _("About Vocaloid Rate"),
        "subtitle": _("A searchable Vocaloid music rating and playlist tracker."),
        "meta_title": _("About Vocaloid Rate"),
        "meta_description": _(
            "Learn how Vocaloid Rate helps fans discover, rate, and organize "
            "Vocaloid songs, producers, voicebanks, and public playlists."
        ),
    }
    return await _render_page("about.html", request, translations, context)


@router.get("/tags")
async def view_tags_index(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
):
    _ = translations.gettext
    tag_counts = crud.get_tag_counts(db)
    context = {
        "request": request,
        "current_user": current_user,
        "_": _,
        "locale": _get_locale(translations),
        "title": _("Tags"),
        "tag_counts": tag_counts,
        "meta_description": _("Browse tracks by their VocaDB tag."),
    }
    return await _render_page("tags_index.html", request, translations, context)


@router.get("/tag/{tag_name:path}")
async def view_tag_page(
    tag_name: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    page: int = 1,
    limit: str = "all",
    translations: Translations = Depends(get_translations),
):
    _ = translations.gettext
    locale = _get_locale(translations)
    if not crud.tag_exists(db, tag_name):
        raise HTTPException(status_code=404, detail="Tag not found")

    total_tracks = crud.get_tracks_count(
        db,
        user_id=current_user.id if current_user else None,
        tag_filter=tag_name,
        locale=locale,
    )
    limit_val, total_pages, skip = build_limit_offset(
        limit, total_tracks, page, ceiling=limit_ceiling(current_user)
    )
    tracks = crud.get_tracks(
        db,
        user_id=current_user.id if current_user else None,
        skip=skip,
        limit=limit_val,
        tag_filter=tag_name,
        locale=locale,
    )

    title = _("Tracks tagged “%(tag)s”") % {"tag": tag_name}
    meta_description = _("Tracks tagged “%(tag)s” on Vocaloid Rate.") % {
        "tag": tag_name
    }
    count_label = _("track") if total_tracks == 1 else _("tracks")
    count_text = f"{total_tracks} {count_label}"

    context = {
        "request": request,
        "current_user": current_user,
        "_": _,
        "locale": locale,
        "title": title,
        "tag_name": tag_name,
        "tracks": tracks,
        "meta_description": meta_description,
        "count_text": count_text,
        "pagination": {
            "page": page,
            "limit": limit,
            "total_pages": total_pages,
            "total_tracks": total_tracks,
        },
    }
    return await _render_page("tag_view.html", request, translations, context)


@router.get("/playlists")
async def view_playlists_page(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
):
    if current_user:
        playlists = crud.get_playlists(db, user_id=current_user.id)
    else:
        # Show all public playlists for guests
        playlists = db.query(models.Playlist).filter(models.Playlist.is_public).all()

    context = {
        "request": request,
        "current_user": current_user,
        "_": translations.gettext,
        "playlists": playlists,
    }
    return await _render_page("playlists.html", request, translations, context)


@router.get("/playlist/{playlist_id}")
async def view_playlist_detail_page(
    playlist_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    page: int = 1,
    limit: str = "all",
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    sort_by: str | None = None,
    sort_dir: str = "asc",
    translations: Translations = Depends(get_translations),
):
    locale = _get_locale(translations)
    db_playlist = crud.get_playlist(db, playlist_id)
    if not db_playlist:
        raise HTTPException(status_code=404, detail="Playlist not found")

    # Access control: Owner OR Public
    is_owner = current_user and db_playlist.user_id == current_user.id
    if not db_playlist.is_public and not is_owner:
        raise HTTPException(
            status_code=403, detail="Not authorized to view this playlist"
        )

    filters = {
        "title_filter": title_filter,
        "producer_filter": producer_filter,
        "voicebank_filter": voicebank_filter,
    }

    total_tracks = crud.get_playlist_tracks_count(
        db,
        playlist_id=playlist_id,
        user_id=db_playlist.user_id,
        locale=locale,
        **filters,
    )
    limit_val, total_pages, skip = build_limit_offset(
        limit, total_tracks, page, ceiling=limit_ceiling(current_user)
    )

    tracks_in_playlist = crud.get_playlist_tracks_filtered(
        db,
        playlist_id=playlist_id,
        user_id=db_playlist.user_id,
        skip=skip,
        limit=limit_val,
        sort_by=sort_by,
        sort_dir=sort_dir,
        locale=locale,
        **filters,
    )

    all_playlist_tracks = [pt.track for pt in db_playlist.playlist_tracks if pt.track]
    all_producers, all_voicebanks = collect_producers_and_voicebanks(
        all_playlist_tracks, locale
    )

    context = {
        "request": request,
        "current_user": current_user,
        "_": translations.gettext,
        "playlist": db_playlist,
        "tracks": tracks_in_playlist,
        "tracks_json": serialize_tracks(tracks_in_playlist),
        "all_producers": all_producers,
        "all_voicebanks": all_voicebanks,
        "filters": filters,
        "pagination": {
            "page": page,
            "limit": limit,
            "total_pages": total_pages,
            "total_tracks": total_tracks,
        },
    }

    return await _render_page("playlist_view.html", request, translations, context)


@router.get("/playlist/edit/{playlist_id}")
async def edit_playlist_page(
    playlist_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    q: str | None = None,
    translations: Translations = Depends(get_translations),
):
    user = _require_current_user(current_user)

    db_playlist = crud.get_playlist(db, playlist_id)
    if not db_playlist:
        raise HTTPException(status_code=404, detail="Playlist not found")
    if db_playlist.user_id != user.id:
        raise HTTPException(
            status_code=403, detail="Not authorized to edit this playlist"
        )

    search = (q or "").strip() or None
    all_tracks = crud.get_candidate_tracks(db, search=search, limit=100)
    context = {
        "request": request,
        "current_user": user,
        "_": translations.gettext,
        "playlist": db_playlist,
        "all_tracks": all_tracks,
        "tracks_json": serialize_tracks(all_tracks),
        "candidate_query": search or "",
    }

    return await _render_page("playlist_edit.html", request, translations, context)


@router.get("/playlist/edit/{playlist_id}/candidate-tracks")
async def playlist_candidate_tracks(
    playlist_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    q: str | None = None,
    translations: Translations = Depends(get_translations),
):
    """htmx partial: live-searchable candidate tracks for the playlist editor."""
    user = _require_current_user(current_user)

    db_playlist = crud.get_playlist(db, playlist_id)
    if not db_playlist:
        raise HTTPException(status_code=404, detail="Playlist not found")
    if db_playlist.user_id != user.id:
        raise HTTPException(
            status_code=403, detail="Not authorized to edit this playlist"
        )

    search = (q or "").strip() or None
    all_tracks = crud.get_candidate_tracks(db, search=search, limit=100)
    context = {
        "request": request,
        "current_user": user,
        "_": translations.gettext,
        "all_tracks": all_tracks,
    }

    return await _render_page(
        "partials/playlist_candidate_tracks.html", request, translations, context
    )


@router.get("/options")
async def read_options(
    request: Request,
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
):
    context = {
        "request": request,
        "current_user": current_user,
        "_": translations.gettext,
    }
    return await _render_page("options.html", request, translations, context)


@router.get("/login")
async def login_page(
    request: Request,
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
):
    if _main_module().is_local_auth_mode() or current_user:
        return RedirectResponse(url="/")

    context = {
        "request": request,
        "current_user": None,
        "_": translations.gettext,
    }
    return await _render_page("login.html", request, translations, context)


@router.get("/register")
async def register_page(
    request: Request,
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
):
    if _main_module().is_local_auth_mode() or current_user:
        return RedirectResponse(url="/")

    context = {
        "request": request,
        "current_user": None,
        "_": translations.gettext,
    }
    return await _render_page("register.html", request, translations, context)


@router.get("/")
async def read_root(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    page: int = 1,
    limit: str | None = None,
    rated_filter: str | None = None,
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    sort_by: str | None = None,
    sort_dir: str = "asc",
    rank_filter: str = "ranked",
    translations: Translations = Depends(get_translations),
    is_slim_mode: bool = Depends(get_slim_mode),
):
    user_id = current_user.id if current_user else None
    locale = _get_locale(translations)
    page = max(1, page)
    if is_initial_scrape_in_progress():
        return await _render_page(
            "scraping.html",
            request,
            translations,
            {
                "request": request,
                "current_user": current_user,
                "_": translations.gettext,
            },
        )

    filters = {
        "rated_filter": rated_filter,
        "title_filter": title_filter,
        "producer_filter": producer_filter,
        "voicebank_filter": voicebank_filter,
        "rank_filter": rank_filter,
    }

    cookie_limit = request.cookies.get("default_page_size")
    effective_limit = limit if limit is not None else cookie_limit
    if effective_limit not in VALID_PAGE_LIMITS:
        effective_limit = "100"

    total_tracks = crud.get_tracks_count(
        db,
        user_id=user_id,
        rated_filter=rated_filter,
        title_filter=title_filter,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        rank_filter=rank_filter,
        locale=locale,
    )

    limit_val, total_pages, skip = build_limit_offset(
        effective_limit, total_tracks, page, ceiling=limit_ceiling(current_user)
    )

    tracks = crud.get_tracks(
        db,
        user_id=user_id,
        skip=skip,
        limit=limit_val,
        rated_filter=rated_filter,
        title_filter=title_filter,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        sort_by=sort_by,
        sort_dir=sort_dir,
        rank_filter=rank_filter,
        locale=locale,
    )

    all_producers, all_voicebanks = get_user_filter_options(db, locale)
    available_dates = crud.get_available_dates(db)

    last_update = crud.get_last_update_time(db)
    update_age_days = None
    is_db_outdated = False
    if last_update:
        if last_update.updated_at.tzinfo is None:
            last_update.updated_at = last_update.updated_at.replace(tzinfo=timezone.utc)

        update_age = datetime.now(timezone.utc) - last_update.updated_at
        update_age_days = update_age.days
        if update_age.total_seconds() > 24 * 3600:
            is_db_outdated = True

    context = {
        "request": request,
        "current_user": current_user,
        "_": translations.gettext,
        "is_slim_mode": is_slim_mode,
        "tracks": tracks,
        "tracks_json": serialize_tracks(tracks),
        "all_producers": all_producers,
        "all_voicebanks": all_voicebanks,
        "available_dates": available_dates,
        "last_update": last_update,
        "is_db_outdated": is_db_outdated,
        "update_age_days": update_age_days,
        "filters": filters,
        "pagination": {
            "page": page,
            "limit": effective_limit,
            "total_pages": total_pages,
            "total_tracks": total_tracks,
        },
    }

    return await _render_page("index.html", request, translations, context)


@router.get("/recently_added")
async def read_recently_added(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    page: int = 1,
    limit: str | None = None,
    title_filter: str | None = None,
    producer_filter: str | None = None,
    voicebank_filter: str | None = None,
    translations: Translations = Depends(get_translations),
):
    user_id = current_user.id if current_user else None
    locale = _get_locale(translations)
    page = max(1, page)
    filters = {
        "title_filter": title_filter,
        "producer_filter": producer_filter,
        "voicebank_filter": voicebank_filter,
    }

    cookie_limit = request.cookies.get("default_page_size")
    effective_limit = limit if limit is not None else cookie_limit
    if effective_limit not in VALID_PAGE_LIMITS:
        effective_limit = "100"

    total_tracks = crud.get_recently_added_tracks_count(
        db,
        title_filter=title_filter,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        locale=locale,
    )

    limit_val, total_pages, skip = build_limit_offset(
        effective_limit, total_tracks, page, ceiling=limit_ceiling(current_user)
    )

    tracks = crud.get_recently_added_tracks(
        db,
        skip=skip,
        limit=limit_val,
        title_filter=title_filter,
        producer_filter=producer_filter,
        voicebank_filter=voicebank_filter,
        locale=locale,
        user_id=user_id,
    )

    all_producers, all_voicebanks = get_user_filter_options(db, locale)

    context = {
        "request": request,
        "current_user": current_user,
        "_": translations.gettext,
        "tracks": tracks,
        "tracks_json": serialize_tracks(tracks),
        "all_producers": all_producers,
        "all_voicebanks": all_voicebanks,
        "filters": filters,
        "pagination": {
            "page": page,
            "limit": effective_limit,
            "total_pages": total_pages,
            "total_tracks": total_tracks,
        },
        "is_recently_added_page": True,
    }

    return await _render_page("recently_added.html", request, translations, context)


_MOVER_PERIODS = {"week": 7, "month": 30, "quarter": 90}


@router.get("/movers")
async def view_movers_page(
    request: Request,
    period: str = "week",
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
):
    _ = translations.gettext
    if period not in _MOVER_PERIODS:
        period = "week"
    movers = crud.get_chart_movers(db, _MOVER_PERIODS[period])
    sections = [
        {
            "title": _("Biggest Rises"),
            "kind": "up",
            "rows": [
                {"track": track, "delta": delta} for track, delta in movers["rises"]
            ],
        },
        {
            "title": _("Biggest Falls"),
            "kind": "down",
            "rows": [
                {"track": track, "delta": delta} for track, delta in movers["falls"]
            ],
        },
        {
            "title": _("New Entries"),
            "kind": "new",
            "rows": [{"track": track} for track in movers["new"]],
        },
        {
            "title": _("Dropped Out"),
            "kind": "out",
            "rows": [
                {"track": track, "prev_rank": prev} for track, prev in movers["dropped"]
            ],
        },
    ]
    context = {
        "request": request,
        "current_user": current_user,
        "_": _,
        "sections": sections,
        "period": period,
        "periods": [
            ("week", _("1 Week")),
            ("month", _("1 Month")),
            ("quarter", _("3 Months")),
        ],
        "title": _("Chart Movers"),
        "meta_description": _(
            "Biggest chart rises, falls, new entries and drop-outs in the Vocaloid chart."
        ),
    }
    return await _render_page("movers.html", request, translations, context)


@router.get("/recommendations")
async def read_recommendations(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    recent_bias: str = "off",
    translations: Translations = Depends(get_translations),
):
    if current_user is None:
        return RedirectResponse(url="/login")
    user = _require_current_user(current_user)

    recent_bias = recent_bias.lower()
    if recent_bias not in {"off", "light", "strong"}:
        recent_bias = "off"

    locale = _get_locale(translations)
    stats = crud.get_rating_statistics(db, user_id=user.id, locale=locale)
    recommended_tracks = crud.get_recommended_tracks(
        db,
        user_id=user.id,
        locale=locale,
        recent_bias=recent_bias,
    )

    context = {
        "request": request,
        "current_user": user,
        "_": translations.gettext,
        "stats": stats,
        "recommended_tracks": recommended_tracks,
        "tracks_json": serialize_tracks(recommended_tracks),
        "recent_bias": recent_bias,
    }

    return await _render_page("recommendations.html", request, translations, context)


@router.get("/explore")
async def view_explore_page(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
):
    _ = translations.gettext
    tag_counts = crud.get_tag_counts(db)[:8]
    context = {
        "request": request,
        "current_user": current_user,
        "_": _,
        "tag_counts": tag_counts,
    }
    return await _render_page("explore.html", request, translations, context)


@router.get("/profiles")
async def view_profiles_index(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
):
    main = _main_module()
    if main.is_local_auth_mode():
        return RedirectResponse(url="/explore")

    _ = translations.gettext
    users = crud.get_public_users(db)
    context = {
        "request": request,
        "current_user": current_user,
        "title": _("Public Profiles"),
        "subtitle": _("Discover public user profiles and their favorite tracks."),
        "type": "user",
        "entities": users,
        "meta_title": _("Public Profiles"),
        "meta_description": _("Browse public user profiles."),
        "_": _,
    }
    return await _render_page("profiles_index.html", request, translations, context)


@router.get("/producers")
async def view_producers_index(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
    sort: str | None = None,
):
    _ = translations.gettext
    producers = db.query(models.Producer).order_by(models.Producer.name).all()
    # Avatars come only from profiles already cached (detail-page views and
    # the daily cron backfill) - the index itself never calls VocaDB.
    images = _cached_profile_images(producers)
    counts: dict[int, int] = {}
    for row in (
        db.query(
            models.track_producers.c.producer_id,
            func.count(models.track_producers.c.track_id),
        )
        .group_by(models.track_producers.c.producer_id)
        .all()
    ):
        counts[int(row[0])] = int(row[1])
    sort_mode = "tracks" if sort == "tracks" else "name"
    if sort_mode == "tracks":
        producers.sort(key=lambda p: (-counts.get(p.id, 0), p.name.casefold()))
    context = {
        "request": request,
        "current_user": current_user,
        "_": _,
        "entities": producers,
        "images": images,
        "counts": counts,
        "sort": sort_mode,
        "type": "producer",
        "title": _("Vocaloid Producers"),
        "subtitle": _(
            "Browse Vocaloid producers with track pages sorted by newest songs."
        ),
        "meta_title": _("Vocaloid Producers"),
        "meta_description": _(
            "Browse Vocaloid producers on Vocaloid Rate and open producer pages "
            "with their songs sorted by newest uploads."
        ),
    }
    return await _render_page("entity_index.html", request, translations, context)


# :path on both entity routes: names containing "/" (e.g. "Jamie Paige /
# JamieP", voicebank "Leo/need") must resolve — Jinja's urlencode leaves "/"
# literal and Starlette decodes %2F before routing, so [^/]+ would 404 them.
@router.get("/track/{track_id}")
async def view_track_page(
    track_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
):
    _ = translations.gettext
    track = crud.get_track_for_user(
        db, track_id, current_user.id if current_user else None
    )
    if not track:
        raise HTTPException(status_code=404, detail="Track not found")

    get_song(db, track)
    song = track.vocadb_info or {}
    if getattr(track, "_vocadb_fetch_failed", False):
        related = song.get("related") or []
    else:
        related = get_related_songs(db, track)
    related_song_ids = [
        related_song["song_id"] for group in related for related_song in group["songs"]
    ]
    local_track_ids: dict[int, int] = {}
    if related_song_ids:
        rows = (
            db.query(models.Track.vocadb_song_id, models.Track.id)
            .filter(models.Track.vocadb_song_id.in_(related_song_ids))
            .all()
        )
        local_track_ids = {
            song_id: local_id for song_id, local_id in rows if song_id is not None
        }

    context = {
        "request": request,
        "current_user": current_user,
        "_": _,
        "locale": _get_locale(translations),
        "tracks": [track],
        "track": track,
        "song": song,
        "related": related,
        "local_track_ids": local_track_ids,
        "title": _("%(title)s by %(producer)s")
        % {"title": track.title, "producer": track.producer},
        "meta_description": _(
            "Listen to %(title)s by %(producer)s featuring %(voicebank)s "
            "on Vocaloid Rate."
        )
        % {
            "title": track.title,
            "producer": track.producer,
            "voicebank": track.voicebank,
        },
    }
    return await _render_page("track_view.html", request, translations, context)


@router.get("/producer/{producer_name:path}")
async def view_producer_page(
    producer_name: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
):
    _ = translations.gettext
    # Use ilike for case-insensitive lookup
    producer = (
        db.query(models.Producer)
        .filter(models.Producer.name.ilike(unquote(producer_name)))
        .first()
    )
    if not producer:
        raise HTTPException(status_code=404, detail="Producer not found")

    tracks = _tracks_by_newest(producer.tracks)[:ENTITY_PAGE_LIMIT]
    profile = get_producer_profile(db, producer)
    profile_image = (profile or {}).get("image_url")
    # JSON-LD/meta want plain text: unwrap markdown links to their labels.
    description = re.sub(
        r"\[([^\]]+)\]\([^)]+\)", r"\1", (profile or {}).get("description") or ""
    ) or _("Vocaloid producer %(name)s on Vocaloid Rate.") % {"name": producer.name}
    entity_json_ld = {
        "@context": "https://schema.org",
        "@type": "MusicGroup",
        "name": producer.name,
        "description": description,
        "genre": "Vocaloid",
        **({"image": profile_image} if profile_image else {}),
        "track": [
            {
                "@type": "MusicRecording",
                "name": track.title,
                "url": track.link,
                "image": track.image_url,
            }
            for track in tracks[:10]
        ],
    }
    context = {
        "request": request,
        "current_user": current_user,
        "_": _,
        "entity": producer,
        "type": "producer",
        "tracks": tracks,
        "profile": profile,
        "entity_json_ld": json.dumps(entity_json_ld),
        "title": _("%(name)s Vocaloid Songs") % {"name": producer.name},
        "subtitle": _("Newest Vocaloid tracks by %(name)s.") % {"name": producer.name},
        "meta_title": _("%(name)s Vocaloid Songs") % {"name": producer.name},
        "meta_description": (
            description[:160]
            if profile and profile.get("description")
            else _(
                "Browse %(name)s Vocaloid songs on Vocaloid Rate, "
                "sorted by newest uploads."
            )
            % {"name": producer.name}
        ),
    }
    return await _render_page("entity_view.html", request, translations, context)


@router.get("/voicebanks")
async def view_voicebanks_index(
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
    sort: str | None = None,
):
    _ = translations.gettext
    voicebanks = db.query(models.Voicebank).order_by(models.Voicebank.name).all()
    images = _cached_profile_images(voicebanks)
    counts: dict[int, int] = {}
    for row in (
        db.query(
            models.track_voicebanks.c.voicebank_id,
            func.count(models.track_voicebanks.c.track_id),
        )
        .group_by(models.track_voicebanks.c.voicebank_id)
        .all()
    ):
        counts[int(row[0])] = int(row[1])
    sort_mode = "tracks" if sort == "tracks" else "name"
    if sort_mode == "tracks":
        voicebanks.sort(key=lambda v: (-counts.get(v.id, 0), v.name.casefold()))
    context = {
        "request": request,
        "current_user": current_user,
        "_": _,
        "entities": voicebanks,
        "images": images,
        "counts": counts,
        "sort": sort_mode,
        "type": "voicebank",
        "title": _("Vocaloid Voicebanks"),
        "subtitle": _(
            "Browse Vocaloid voicebanks with track pages sorted by newest songs."
        ),
        "meta_title": _("Vocaloid Voicebanks"),
        "meta_description": _(
            "Browse Vocaloid voicebanks on Vocaloid Rate and open voicebank pages "
            "with their songs sorted by newest uploads."
        ),
    }
    return await _render_page("entity_index.html", request, translations, context)


@router.get("/voicebank/{name:path}")
async def view_voicebank_page(
    name: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
):
    _ = translations.gettext
    voicebank = (
        db.query(models.Voicebank)
        .filter(models.Voicebank.name.ilike(unquote(name)))
        .first()
    )
    if not voicebank:
        raise HTTPException(status_code=404, detail="Voicebank not found")

    tracks = _tracks_by_newest(voicebank.tracks)[:ENTITY_PAGE_LIMIT]
    profile = get_voicebank_profile(db, voicebank)
    profile_image = (profile or {}).get("image_url")
    # JSON-LD/meta want plain text: unwrap markdown links to their labels.
    description = re.sub(
        r"\[([^\]]+)\]\([^)]+\)", r"\1", (profile or {}).get("description") or ""
    ) or _("Vocaloid voicebank %(name)s tracks on Vocaloid Rate.") % {
        "name": voicebank.name
    }
    entity_json_ld = {
        "@context": "https://schema.org",
        "@type": "MusicGroup",
        "name": voicebank.name,
        "description": description,
        "genre": "Vocaloid",
        **({"image": profile_image} if profile_image else {}),
        "track": [
            {
                "@type": "MusicRecording",
                "name": track.title,
                "url": track.link,
                "image": track.image_url,
            }
            for track in tracks[:10]
        ],
    }
    context = {
        "request": request,
        "current_user": current_user,
        "_": _,
        "entity": voicebank,
        "type": "voicebank",
        "tracks": tracks,
        "profile": profile,
        "entity_json_ld": json.dumps(entity_json_ld),
        "title": _("%(name)s Vocaloid Songs") % {"name": voicebank.name},
        "subtitle": _("Newest Vocaloid tracks featuring %(name)s.")
        % {"name": voicebank.name},
        "meta_description": (
            description[:160]
            if profile and profile.get("description")
            else _(
                "Browse %(name)s Vocaloid songs on Vocaloid Rate, "
                "sorted by newest uploads."
            )
            % {"name": voicebank.name}
        ),
    }
    return await _render_page("entity_view.html", request, translations, context)


@router.get("/user/{username}")
async def view_user_profile(
    username: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    translations: Translations = Depends(get_translations),
):
    _ = translations.gettext
    locale = _get_locale(translations)

    user = db.query(models.User).filter(models.User.username.ilike(username)).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    # If user profile is private, allow access ONLY if the logged-in user is the owner
    if not user.is_profile_public and (
        current_user is None or current_user.id != user.id
    ):
        raise HTTPException(status_code=403, detail="This profile is private")

    # Get stats
    stats = crud.get_rating_statistics(db, user_id=user.id, locale=locale)

    # Get public playlists
    playlists = (
        db.query(models.Playlist)
        .filter(models.Playlist.user_id == user.id, models.Playlist.is_public)
        .all()
    )

    # Get top rated tracks (rating >= 8)
    top_tracks = (
        db.query(models.Track)
        .join(models.Rating)
        .filter(models.Rating.user_id == user.id, models.Rating.rating >= 8)
        .order_by(models.Rating.rating.desc(), models.Rating.updated_at.desc())
        .limit(20)
        .all()
    )

    context = {
        "request": request,
        "current_user": current_user,
        "_": _,
        "profile_user": user,
        "stats": stats,
        "playlists": playlists,
        "tracks": top_tracks,
        "title": _("%(username)s's Vocaloid Profile") % {"username": user.username},
        "meta_title": _("%(username)s's Vocaloid Profile - Vocaloid Rate")
        % {"username": user.username},
        "meta_description": _(
            "Explore %(username)s's favorite Vocaloid producers, voicebanks, ratings, and public playlists on Vocaloid Rate."
        )
        % {"username": user.username},
    }

    return await _render_page("user_profile.html", request, translations, context)


@router.get("/history/{date}")
async def view_historical_ranking(
    date: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: models.User | None = Depends(get_optional_current_user),
    page: int = 1,
    limit: str | None = None,
    translations: Translations = Depends(get_translations),
):
    """View historical ranking for a specific date."""
    from datetime import datetime

    _ = translations.gettext

    try:
        target_date = datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(
            status_code=400, detail="Invalid date format. Use YYYY-MM-DD."
        )

    page = max(1, page)
    cookie_limit = request.cookies.get("default_page_size")
    effective_limit = limit if limit is not None else cookie_limit
    if effective_limit not in VALID_PAGE_LIMITS:
        effective_limit = "100"

    total_tracks = crud.get_tracks_as_of_count(db, target_date)

    limit_val: int | None = None
    if effective_limit.isdigit():
        limit_val = int(effective_limit)

    # Clamp "all"/oversized limits for anonymous callers.
    ceiling = limit_ceiling(current_user)
    if ceiling is not None and (limit_val is None or limit_val > ceiling):
        limit_val = ceiling

    total_pages = 1
    if limit_val is not None:
        total_pages = max(1, (total_tracks + limit_val - 1) // limit_val)

    skip = (page - 1) * limit_val if limit_val is not None else 0

    # Get tracks as of that date
    tracks = crud.get_tracks_as_of(db, target_date, skip=skip, limit=limit_val)

    # Get available dates for the date picker
    available_dates = crud.get_available_dates(db)

    context = {
        "request": request,
        "current_user": current_user,
        "_": _,
        "tracks": tracks,
        "target_date": date,
        "available_dates": available_dates,
        "title": _("Historical Ranking: ") + date,
        "is_historical": True,
        "pagination": {
            "page": page,
            "limit": effective_limit,
            "total_pages": total_pages,
            "total_tracks": total_tracks,
        },
    }

    return await _render_page("historical.html", request, translations, context)
