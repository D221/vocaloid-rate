from datetime import datetime, timezone
from email.utils import format_datetime
from urllib.parse import quote, unquote
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app import crud, models
from app.config import get_public_base_url
from app.dependencies import get_db

router = APIRouter(tags=["Feeds"])

FEED_LIMIT = 50
FEED_CACHE_CONTROL = "public, max-age=0, s-maxage=900, stale-while-revalidate=86400"


def _rfc822(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return format_datetime(value.astimezone(timezone.utc), usegmt=True)


def _rss_response(
    *,
    title: str,
    description: str,
    link: str,
    items: list[tuple[models.Track, datetime]],
) -> Response:
    base_url = get_public_base_url()
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = title
    ET.SubElement(channel, "link").text = link
    ET.SubElement(channel, "description").text = description
    ET.SubElement(channel, "language").text = "en"
    if items:
        ET.SubElement(channel, "lastBuildDate").text = _rfc822(
            max(seen for _, seen in items)
        )
    for track, first_seen in items:
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = track.title
        track_url = f"{base_url}/track/{track.id}"
        ET.SubElement(item, "link").text = track_url
        ET.SubElement(item, "guid", isPermaLink="true").text = track_url
        ET.SubElement(item, "pubDate").text = _rfc822(first_seen)
        ET.SubElement(
            item, "description"
        ).text = f"{track.producer} - {track.voicebank}"
    xml = ET.tostring(rss, encoding="utf-8", xml_declaration=True)
    return Response(
        content=xml,
        media_type="application/rss+xml; charset=utf-8",
        headers={"Cache-Control": FEED_CACHE_CONTROL},
    )


@router.get("/feeds/new.xml", response_class=Response)
def new_tracks_feed(db: Session = Depends(get_db)):
    base_url = get_public_base_url()
    return _rss_response(
        title="Vocaloid Rate - New Tracks",
        description="Tracks newly added to the Vocaloid chart on Vocaloid Rate.",
        link=f"{base_url}/",
        items=crud.get_new_tracks(db, limit=FEED_LIMIT),
    )


@router.get("/feeds/producer/{producer_name:path}.xml", response_class=Response)
def producer_new_tracks_feed(producer_name: str, db: Session = Depends(get_db)):
    name = unquote(producer_name)
    producer = (
        db.query(models.Producer).filter(models.Producer.name.ilike(name)).first()
    )
    if not producer:
        raise HTTPException(status_code=404, detail="Producer not found")
    base_url = get_public_base_url()
    return _rss_response(
        title=f"{producer.name} - New Tracks",
        description=f"Tracks newly added to Vocaloid Rate by {producer.name}.",
        link=f"{base_url}/producer/{quote(producer.name, safe='')}",
        items=crud.get_new_tracks(db, limit=FEED_LIMIT, producer_id=producer.id),
    )
