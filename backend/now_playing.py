import re
from functools import lru_cache
from time import monotonic
from urllib.parse import urlsplit

import httpx

REFRESH_SECONDS = 20


def metadata_source(stream_url):
    stream = urlsplit(stream_url)
    host = stream.hostname or ""
    path = re.sub(r"\.(?:pls|m3u|asx|xspf)$", "", stream.path, flags=re.IGNORECASE)

    if host == "stream.laut.fm" or host.endswith(".stream.laut.fm"):
        if match := re.fullmatch(r"/([a-z0-9_-]+)", path, re.IGNORECASE):
            return "laut", match[1].lower()

    if host == "somafm.com" or re.fullmatch(r"ice\d*\.somafm\.com", host):
        if match := re.fullmatch(r"/([a-z0-9]+)(?:-\d+(?:-mp3)?)?", path, re.IGNORECASE):
            return "soma", match[1].lower()

    return None


def clean(value):
    return " ".join(value.split())[:250] if isinstance(value, str) else ""


@lru_cache(maxsize=1024)
def read_track(provider, channel, _refresh_window):
    if provider == "laut":
        url = f"https://api.laut.fm/station/{channel}/current_song"
    else:
        url = f"https://somafm.com/songs/{channel}.json"

    try:
        response = httpx.get(url, timeout=5, headers={"User-Agent": "pan/0.1"})
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError):
        return None

    if not isinstance(data, dict):
        return None

    if provider == "soma":
        songs = data.get("songs")
        if not isinstance(songs, list) or not songs or not isinstance(songs[0], dict):
            return None
        data = songs[0]

    title = clean(data.get("title"))
    if not title:
        return None
    artist = data.get("artist")
    if isinstance(artist, dict):
        artist = artist.get("name")
    return {"title": title, "artist": clean(artist), "album": clean(data.get("album"))}


def current_track(stream_url):
    if source := metadata_source(stream_url):
        return read_track(*source, int(monotonic() // REFRESH_SECONDS))
    return None
