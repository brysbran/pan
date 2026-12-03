import asyncio
import base64
import binascii
import hashlib
import hmac
import html
import ipaddress
import logging
import os
import re
import socket
from urllib.parse import urljoin, urlsplit

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import select

from .db import sessions
from .models import Station

LOG = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (compatible; pan/0.1)"
STREAM_TOKEN_SECRET = os.getenv("STREAM_TOKEN_SECRET", "").encode() or os.urandom(32)
PLAYLIST_EXTENSIONS = (".pls", ".m3u", ".asx", ".xspf")
HLS_TYPES = {"application/vnd.apple.mpegurl", "application/x-mpegurl", "audio/x-mpegurl", "audio/mpegurl"}
PLAYLIST_TYPES = {
    "audio/x-scpls", "application/pls+xml", "audio/x-ms-wax", "video/x-ms-asf",
    "application/xspf+xml", "text/xml", "application/xml",
}
FORWARDED_HEADERS = (
    "content-type", "content-length", "content-range", "accept-ranges",
    "content-encoding", "last-modified", "etag",
)
MAX_TEXT_BYTES = 1024 * 1024
MAX_PLAYLIST_CANDIDATES = 8
MAX_PLAYLIST_DEPTH = 2
PLS_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9 ]*\d*=")
URI_ATTRIBUTE = re.compile(r'''URI=(?:"([^"]*)"|'([^']*)')''', re.IGNORECASE)
ASX_REF = re.compile(r'<ref[^>]+href\s*=\s*["\']([^"\']+)["\']', re.IGNORECASE)
XSPF_LOCATION = re.compile(r"<location[^>]*>([^<]+)</location>", re.IGNORECASE)


def sign_url(url):
    payload = base64.urlsafe_b64encode(url.encode()).rstrip(b"=").decode()
    digest = hmac.new(STREAM_TOKEN_SECRET, payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{digest}"


def unsign_url(token):
    try:
        payload, digest = token.rsplit(".", 1)
        expected = hmac.new(STREAM_TOKEN_SECRET, payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(digest, expected):
            return None
        padded = payload + "=" * (-len(payload) % 4)
        return base64.urlsafe_b64decode(padded).decode()
    except (ValueError, binascii.Error, UnicodeDecodeError):
        return None


def public_host(host):
    try:
        addresses = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return False
    if not addresses:
        return False
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address[4][0])
        except ValueError:
            return False
        if not ip.is_global:
            return False
    return True


def safe_url(url):
    try:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return False
        if parts.username is not None or parts.password is not None:
            return False
        host = parts.hostname
    except ValueError:
        return False
    return public_host(host)


def join_url(base, value):
    try:
        return urljoin(base, value)
    except ValueError:
        return None


def media_type(response):
    return response.headers.get("content-type", "").split(";", 1)[0].strip().lower()


def text_kind(url, content_type):
    try:
        path = urlsplit(url).path.lower()
    except ValueError:
        return False
    if path.endswith(".m3u8") or content_type in HLS_TYPES:
        return True
    if path.endswith(PLAYLIST_EXTENSIONS) or content_type in PLAYLIST_TYPES:
        return True
    return False


def playlist_urls(text, base):
    stripped = text.lstrip()
    values = []
    if stripped.startswith("<"):
        values.extend(ASX_REF.findall(text))
        values.extend(XSPF_LOCATION.findall(text))
    else:
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or line.startswith("["):
                continue
            if line.lower().startswith("file") and "=" in line:
                line = line.split("=", 1)[1].strip()
            elif PLS_KEY.match(line):
                continue
            if line:
                values.append(line)
    urls = []
    for value in values:
        value = html.unescape(value.strip())
        if not value:
            continue
        absolute = join_url(base, value)
        if absolute and urlsplit(absolute).scheme in ("http", "https"):
            urls.append(absolute)
    return list(dict.fromkeys(urls))


def manifest_response(text, content_type):
    return Response(
        text,
        media_type=content_type or "application/vnd.apple.mpegurl",
        headers={"Cache-Control": "no-store", "Access-Control-Allow-Origin": "*"},
    )


def rewrite_manifest(text, base):
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            lines.append("")
        elif line.startswith("#"):
            lines.append(URI_ATTRIBUTE.sub(lambda match: uri_attribute(match, base), raw))
        else:
            target = join_url(base, html.unescape(line))
            lines.append(child_url(target) if target else line)
    return "\n".join(lines) + "\n"


def uri_attribute(match, base):
    value = match.group(1) if match.group(1) is not None else match.group(2)
    target = join_url(base, html.unescape(value))
    return 'URI="' + child_url(target) + '"' if target else match.group(0)


def child_url(url):
    return "/api/stream/" + sign_url(url)


def upstream_headers(request, url):
    headers = {"User-Agent": USER_AGENT, "Accept": "*/*", "Accept-Encoding": "identity"}
    try:
        parts = urlsplit(url)
        headers["Referer"] = f"{parts.scheme}://{parts.netloc}/"
    except ValueError:
        pass
    if value := request.headers.get("range"):
        headers["Range"] = value
    if value := request.headers.get("if-range"):
        headers["If-Range"] = value
    if value := request.headers.get("if-modified-since"):
        headers["If-Modified-Since"] = value
    return headers


async def read_limited(response):
    chunks = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > MAX_TEXT_BYTES:
            raise ValueError("Stream metadata is too large")
        chunks.append(chunk)
    return b"".join(chunks)


async def proxy_url(request, url, depth=0):
    if depth > MAX_PLAYLIST_DEPTH or not await asyncio.to_thread(safe_url, url):
        raise HTTPException(502, "Stream unavailable.")

    client = httpx.AsyncClient(
        timeout=httpx.Timeout(connect=10, read=60, write=30, pool=10),
        follow_redirects=True,
    )
    try:
        response = await client.send(
            client.build_request("GET", url, headers=upstream_headers(request, url)),
            stream=True,
        )
    except httpx.HTTPError as error:
        await client.aclose()
        raise HTTPException(502, "Stream unavailable.") from error

    try:
        for hop in (*response.history, response):
            if not await asyncio.to_thread(safe_url, str(hop.url)):
                raise HTTPException(502, "Stream unavailable.")
        if response.status_code >= 400:
            raise HTTPException(502, "Stream unavailable.")

        content_type = media_type(response)
        if text_kind(str(response.url), content_type):
            try:
                body = await read_limited(response)
            except (httpx.HTTPError, ValueError) as error:
                raise HTTPException(502, "Stream unavailable.") from error
            await response.aclose()
            await client.aclose()
            text = body.decode("utf-8", "replace").lstrip("\ufeff")
            if "#EXT-X-" in text.upper():
                return manifest_response(rewrite_manifest(text, str(response.url)), content_type)
            for candidate in playlist_urls(text, str(response.url))[:MAX_PLAYLIST_CANDIDATES]:
                try:
                    return await proxy_url(request, candidate, depth + 1)
                except HTTPException:
                    continue
            raise HTTPException(502, "Stream unavailable.")

        if content_type == "text/html":
            raise HTTPException(502, "Stream unavailable.")

        headers = {}
        for name in FORWARDED_HEADERS:
            if value := response.headers.get(name):
                headers[name] = value
        headers["Cache-Control"] = "no-store"
        headers["Access-Control-Allow-Origin"] = "*"

        chunks = response.aiter_raw()

        async def body():
            try:
                async for chunk in chunks:
                    yield chunk
            finally:
                await response.aclose()
                await client.aclose()

        return StreamingResponse(body(), status_code=response.status_code, headers=headers)
    except BaseException:
        await response.aclose()
        await client.aclose()
        raise


async def proxy_station_stream(station_id, index, request):
    if index < 0:
        raise HTTPException(404, "Station stream unavailable.")
    with sessions.begin() as db:
        sources = db.scalar(select(Station.stream_sources).where(Station.id == station_id))
    if not isinstance(sources, list) or index >= len(sources):
        raise HTTPException(404, "Station stream unavailable.")
    source = sources[index]
    url = source.get("url") if isinstance(source, dict) else None
    if not url:
        raise HTTPException(404, "Station stream unavailable.")
    return await proxy_url(request, url)


async def proxy_signed_stream(token, request):
    url = unsign_url(token)
    if not url:
        raise HTTPException(404, "Stream unavailable.")
    return await proxy_url(request, url)
