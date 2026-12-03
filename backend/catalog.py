import asyncio
import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID as PG_UUID

from .db import sessions

LOG = logging.getLogger(__name__)
MIRRORS = ["https://de1.api.radio-browser.info", "https://de2.api.radio-browser.info"]
PAGE_SIZE = 3000
CHANGE_PAGE_SIZE = 1000
REFRESH_INTERVAL = 24 * 60 * 60
FULL_REFRESH_INTERVAL = 7 * 24 * 60 * 60
CHANGE_OVERLAP = timedelta(hours=1)
DIRECT_CODECS = {"MP3", "AAC", "AAC+", "OGG", "VORBIS", "OPUS", "FLAC", "MP4", "M4A"}
PLAYLIST_EXTENSIONS = (".pls", ".m3u", ".asx", ".xspf")

UPSERT = text("""
INSERT INTO station (
    id, name, country, country_code, region, language, tags, stream_url,
    latitude, longitude, votes, stream_sources, catalog_available
)
SELECT id, name, country, country_code, region, language, tags, stream_url,
    latitude, longitude, votes, stream_sources, true
FROM jsonb_to_recordset(:stations) AS data (
    id uuid, name text, country text, country_code text, region text, language text, tags text,
    stream_url text, latitude double precision, longitude double precision, votes integer,
    stream_sources jsonb
)
ON CONFLICT (id) DO UPDATE SET
    name = excluded.name, country = excluded.country, country_code = excluded.country_code,
    region = excluded.region, language = excluded.language, tags = excluded.tags,
    stream_url = excluded.stream_url, latitude = excluded.latitude, longitude = excluded.longitude,
    votes = excluded.votes, stream_sources = excluded.stream_sources, catalog_available = true
""").bindparams(bindparam("stations", type_=JSONB))

MARK_UNAVAILABLE = text("""
UPDATE station SET catalog_available = false
WHERE catalog_available AND NOT (id = ANY(:ids))
""").bindparams(bindparam("ids", type_=ARRAY(PG_UUID(as_uuid=False))))

MARK_UNAVAILABLE_IDS = text("""
UPDATE station SET catalog_available = false
WHERE catalog_available AND id = ANY(:ids)
""").bindparams(bindparam("ids", type_=ARRAY(PG_UUID(as_uuid=False))))

READ_SYNC_STATE = text("""
SELECT last_change_at, last_full_sync_at FROM catalog_sync WHERE id = 1
""")

WRITE_SYNC_STATE = text("""
INSERT INTO catalog_sync (id, last_change_at, last_full_sync_at, last_sync_at)
VALUES (1, :last_change_at, :last_full_sync_at, now())
ON CONFLICT (id) DO UPDATE SET
    last_change_at = COALESCE(excluded.last_change_at, catalog_sync.last_change_at),
    last_full_sync_at = COALESCE(excluded.last_full_sync_at, catalog_sync.last_full_sync_at),
    last_sync_at = now()
""")


def browser_sources(station):
    is_hls = station.get("hls") == 1
    if not is_hls and (station.get("codec") or "").upper() not in DIRECT_CODECS:
        return []

    sources = {}
    # Keep the published endpoint first because resolved redirects can expire.
    for url in (station.get("url"), station.get("url_resolved")):
        if not url:
            continue
        try:
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
                continue
            path = parts.path.lower()
        except ValueError:
            continue
        playlist = path.endswith(PLAYLIST_EXTENSIONS)
        hls = is_hls or path.endswith(".m3u8")
        sources[url] = {
            "url": url,
            "hls": hls,
            # Browsers block mixed content and many streams reject cross-origin
            # requests, so route HTTP, playlist, and HLS sources through the API.
            "proxy": parts.scheme == "http" or playlist or hls,
        }
    return list(sources.values())


def station_record(station):
    try:
        station_id = str(UUID(station["stationuuid"]))
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    name = (station.get("name") or "").strip()
    sources = browser_sources(station)
    if not name or not sources:
        return None
    latitude = station.get("geo_lat")
    longitude = station.get("geo_long")
    if latitude is None or longitude is None or not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        latitude = longitude = None
    direct = next(
        (
            source["url"]
            for source in sources
            if not urlsplit(source["url"]).path.lower().endswith(PLAYLIST_EXTENSIONS)
        ),
        sources[0]["url"],
    )
    return {
        "id": station_id,
        "name": name,
        "country": station.get("country") or "",
        "country_code": station.get("countrycode") or "",
        "region": station.get("state") or "",
        "language": station.get("language") or "",
        "tags": station.get("tags") or "",
        "stream_url": direct,
        "latitude": latitude,
        "longitude": longitude,
        "votes": station.get("votes") or 0,
        "stream_sources": sources,
    }


async def fetch_catalog(client, mirror):
    records = {}
    offset = 0
    while True:
        response = await client.get(
            f"{mirror}/json/stations/search",
            params={"hidebroken": "true", "order": "votes", "reverse": "true", "limit": PAGE_SIZE, "offset": offset},
        )
        response.raise_for_status()
        stations = response.json()
        if not isinstance(stations, list) or len(stations) > PAGE_SIZE:
            raise ValueError("Radio Browser returned an invalid station page")
        for station in stations:
            if record := station_record(station):
                records[record["id"]] = record
        if len(stations) < PAGE_SIZE:
            return records
        offset += len(stations)


def publish_catalog(records):
    rows = list(records.values())
    with sessions.begin() as db:
        for start in range(0, len(rows), PAGE_SIZE):
            db.execute(UPSERT, {"stations": rows[start:start + PAGE_SIZE]})
        # Preserve station IDs for favorites, even when a catalog entry goes offline.
        db.execute(MARK_UNAVAILABLE, {"ids": list(records)})


def station_changed_at(station):
    value = station.get("lastchangetime_iso8601")
    if value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            pass
    value = station.get("lastchangetime")
    if value:
        try:
            return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return None


async def fetch_changes(client, mirror, since):
    stations = []
    offset = 0
    while True:
        response = await client.get(
            f"{mirror}/json/stations/lastchange",
            params={"limit": CHANGE_PAGE_SIZE, "offset": offset},
        )
        response.raise_for_status()
        page = response.json()
        if not isinstance(page, list) or len(page) > CHANGE_PAGE_SIZE:
            raise ValueError("Radio Browser returned an invalid change page")
        if not page:
            return stations
        stations.extend(page)
        oldest = min((changed_at for station in page if (changed_at := station_changed_at(station))), default=None)
        if len(page) < CHANGE_PAGE_SIZE or (oldest is not None and oldest <= since):
            return stations
        offset += len(page)


def publish_changes(stations):
    records = {}
    unavailable = set()
    newest = None
    for station in stations:
        changed_at = station_changed_at(station)
        if changed_at and (newest is None or changed_at > newest):
            newest = changed_at
        record = station_record(station) if station.get("lastcheckok") == 1 else None
        if record:
            records[record["id"]] = record
            continue
        try:
            unavailable.add(str(UUID(station["stationuuid"])))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    rows = list(records.values())
    unavailable_ids = [station_id for station_id in unavailable if station_id not in records]
    with sessions.begin() as db:
        for start in range(0, len(rows), PAGE_SIZE):
            db.execute(UPSERT, {"stations": rows[start:start + PAGE_SIZE]})
        for start in range(0, len(unavailable_ids), PAGE_SIZE):
            db.execute(MARK_UNAVAILABLE_IDS, {"ids": unavailable_ids[start:start + PAGE_SIZE]})
    return newest


def read_sync_state():
    with sessions.begin() as db:
        return db.execute(READ_SYNC_STATE).mappings().first()


def write_sync_state(last_change_at=None, full_sync_at=None):
    with sessions.begin() as db:
        db.execute(WRITE_SYNC_STATE, {"last_change_at": last_change_at, "last_full_sync_at": full_sync_at})


async def full_refresh(client, mirror):
    started_at = datetime.now(timezone.utc)
    records = await fetch_catalog(client, mirror)
    if not records:
        raise ValueError("Radio Browser returned no eligible stations")
    await asyncio.to_thread(publish_catalog, records)
    await asyncio.to_thread(
        write_sync_state,
        last_change_at=started_at - CHANGE_OVERLAP,
        full_sync_at=started_at,
    )
    LOG.info("Imported %s available station records", len(records))


async def incremental_refresh(client, mirror, last_change_at):
    stations = await fetch_changes(client, mirror, last_change_at - CHANGE_OVERLAP)
    newest = await asyncio.to_thread(publish_changes, stations)
    await asyncio.to_thread(write_sync_state, last_change_at=newest)
    LOG.info("Applied %s station changes", len(stations))


async def sync_catalog():
    state = await asyncio.to_thread(read_sync_state)
    now = datetime.now(timezone.utc)
    full = (
        state is None
        or state["last_change_at"] is None
        or state["last_full_sync_at"] is None
        or now - state["last_full_sync_at"] >= timedelta(seconds=FULL_REFRESH_INTERVAL)
    )
    async with httpx.AsyncClient(timeout=30, headers={"User-Agent": "pan/0.1"}) as client:
        for mirror in MIRRORS:
            try:
                if full:
                    await full_refresh(client, mirror)
                else:
                    await incremental_refresh(client, mirror, state["last_change_at"])
            except (httpx.HTTPError, ValueError) as error:
                LOG.warning("Radio Browser sync failed for %s: %s", mirror, error)
                continue
            return
    raise RuntimeError("Radio Browser mirrors unavailable")


async def catalog_worker():
    while True:
        try:
            await sync_catalog()
        except Exception:
            LOG.exception("Catalog sync failed")
            await asyncio.sleep(60)
        else:
            await asyncio.sleep(REFRESH_INTERVAL)
