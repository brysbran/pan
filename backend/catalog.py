import asyncio
import logging
from uuid import UUID
from urllib.parse import urlsplit

import httpx
from psycopg.types.json import Jsonb

from .db import database

LOG = logging.getLogger(__name__)
MIRRORS = ["https://de1.api.radio-browser.info", "https://de2.api.radio-browser.info"]
UPSERT = """
INSERT INTO station
SELECT id, name, country, country_code, region, language, tags, stream_url, latitude, longitude, votes
FROM jsonb_to_recordset(%s) AS data (
    id uuid, name text, country text, country_code text, region text, language text, tags text,
    stream_url text, latitude double precision, longitude double precision, votes integer
)
ON CONFLICT (id) DO UPDATE SET
    name = excluded.name, country = excluded.country, country_code = excluded.country_code,
    region = excluded.region, language = excluded.language, tags = excluded.tags,
    stream_url = excluded.stream_url, latitude = excluded.latitude,
    longitude = excluded.longitude, votes = excluded.votes
"""


def browser_stream(station):
    if station.get("hls") or station.get("codec", "").upper() not in {"MP3", "AAC", "AAC+"}:
        return None
    # Prefer the published URL. The resolver can return short-lived redirect URLs.
    for url in (station.get("url"), station.get("url_resolved")):
        if not url:
            continue
        parts = urlsplit(url)
        if parts.scheme == "https" and parts.hostname and not parts.username:
            if not parts.path.lower().endswith((".pls", ".m3u", ".m3u8", ".asx", ".xspf")):
                return url
    return None


def import_batch(stations):
    records = {}
    for station in stations:
        try:
            station_id = str(UUID(station["stationuuid"]))
            url = browser_stream(station)
        except (KeyError, TypeError, ValueError):
            continue
        name = station.get("name", "").strip()
        if not name or not url:
            continue
        latitude = station.get("geo_lat")
        longitude = station.get("geo_long")
        if latitude is None or longitude is None or not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
            latitude = longitude = None
        records[station_id] = {
            "id": station_id,
            "name": name,
            "country": station.get("country", ""),
            "country_code": station.get("countrycode", ""),
            "region": station.get("state", ""),
            "language": station.get("language", ""),
            "tags": station.get("tags", ""),
            "stream_url": url,
            "latitude": latitude,
            "longitude": longitude,
            "votes": station.get("votes", 0),
        }
    if records:
        with database() as connection:
            connection.execute(UPSERT, (Jsonb(list(records.values())),))
    return len(records)


async def fetch_batch(client, **filters):
    for mirror in MIRRORS:
        try:
            response = await client.get(
                f"{mirror}/json/stations/search",
                params={"hidebroken": "true", "is_https": "true", "order": "votes", "reverse": "true", **filters},
            )
            response.raise_for_status()
            if isinstance(stations := response.json(), list):
                return stations
        except (httpx.HTTPError, ValueError):
            LOG.warning("Radio Browser request failed for %s", mirror)
    raise RuntimeError("Radio Browser mirrors unavailable")


async def refresh_catalog():
    async with httpx.AsyncClient(timeout=30, headers={"User-Agent": "pan/0.1"}) as client:
        # Import the most popular stations quickly, then fill out geographically indexed coverage.
        for filters in ({"limit": 1500}, {"limit": 8500, "has_geo_info": "true"}, {"limit": 5000, "has_geo_info": "false"}):
            stations = await fetch_batch(client, **filters)
            imported = await asyncio.to_thread(import_batch, stations)
            LOG.info("Refreshed %s station records", imported)


async def catalog_worker():
    while True:
        try:
            await refresh_catalog()
        except Exception:
            LOG.exception("Catalog refresh failed")
            await asyncio.sleep(60)
        else:
            await asyncio.sleep(6 * 60 * 60)
