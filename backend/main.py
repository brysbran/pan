import asyncio
import hashlib
import os
import secrets
from contextlib import asynccontextmanager, suppress
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, EmailStr, StringConstraints
from psycopg.errors import UniqueViolation
from pwdlib import PasswordHash

from .catalog import catalog_worker
from .db import create_tables, database
from .now_playing import current_track

PASSWORD = PasswordHash.recommended()
DUMMY_PASSWORD = PASSWORD.hash(secrets.token_urlsafe(24))
AUTH_COOKIE = "pan_session"
GUEST_COOKIE = "pan_guest"
LEGACY_AUTH_COOKIE = "radio_session"
LEGACY_GUEST_COOKIE = "radio_guest"
SECURE_COOKIES = os.getenv("SECURE_COOKIES", "false").lower() == "true"
SESSION_SECONDS = 30 * 24 * 60 * 60


@asynccontextmanager
async def lifespan(_app):
    await asyncio.to_thread(create_tables)
    refresh = asyncio.create_task(catalog_worker()) if os.getenv("PAN_CATALOG_SYNC", "true") == "true" else None
    try:
        yield
    finally:
        if refresh:
            refresh.cancel()
            with suppress(asyncio.CancelledError):
                await refresh


app = FastAPI(title="pan", lifespan=lifespan)


class Credentials(BaseModel):
    email: EmailStr
    password: Annotated[str, StringConstraints(min_length=8, max_length=128)]


class Registration(Credentials):
    display_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class Playback(BaseModel):
    playback_id: UUID
    station_id: UUID


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def set_cookie(response, name, token):
    response.set_cookie(name, token, max_age=SESSION_SECONDS, httponly=True, secure=SECURE_COOKIES, samesite="lax")


def auth_token(request):
    return request.cookies.get(AUTH_COOKIE) or request.cookies.get(LEGACY_AUTH_COOKIE)


def current_user(connection, request):
    token = auth_token(request)
    if token:
        return connection.execute(
            """SELECT account.id, email, display_name FROM account_session
               JOIN account ON account.id = account_session.account_id
               WHERE token_hash = %s AND expires_at > now()""",
            (token_hash(token),),
        ).fetchone()
    return None


def require_user(connection, request):
    if user := current_user(connection, request):
        return user
    raise HTTPException(401, "Sign in to manage saved stations.")


def guest_listener(request):
    guest = request.cookies.get(GUEST_COOKIE) or request.cookies.get(LEGACY_GUEST_COOKIE)
    if guest:
        return f"guest:{token_hash(guest)}"
    return None


def listener_id(connection, request):
    if user := current_user(connection, request):
        return f"user:{user['id']}"
    if guest := guest_listener(request):
        return guest
    raise HTTPException(409, "Open the app to start a listening session.")


def create_session(connection, request, response, user):
    old_token = auth_token(request)
    if old_token:
        connection.execute("DELETE FROM account_session WHERE token_hash = %s", (token_hash(old_token),))
    connection.execute("DELETE FROM account_session WHERE expires_at <= now()")
    if guest := guest_listener(request):
        connection.execute("DELETE FROM listening WHERE listener = %s", (guest,))
    token = secrets.token_urlsafe(32)
    connection.execute(
        "INSERT INTO account_session VALUES (%s, %s, now() + interval '30 days')",
        (token_hash(token), user["id"]),
    )
    set_cookie(response, AUTH_COOKIE, token)
    response.delete_cookie(LEGACY_AUTH_COOKIE)


@app.get("/api/health")
def health():
    with database() as connection:
        connection.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/api/session")
def session(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if not request.cookies.get(GUEST_COOKIE):
        guest = request.cookies.get(LEGACY_GUEST_COOKIE) or secrets.token_urlsafe(32)
        set_cookie(response, GUEST_COOKIE, guest)
        response.delete_cookie(LEGACY_GUEST_COOKIE)
    with database() as connection:
        user = current_user(connection, request)
    if not request.cookies.get(AUTH_COOKIE) and (legacy_token := request.cookies.get(LEGACY_AUTH_COOKIE)):
        if user:
            set_cookie(response, AUTH_COOKIE, legacy_token)
        response.delete_cookie(LEGACY_AUTH_COOKIE)
    return {"user": user}


@app.post("/api/register", status_code=201)
def register(form: Registration, request: Request, response: Response):
    password_hash = PASSWORD.hash(form.password)
    user = {"id": uuid4(), "email": form.email.lower(), "display_name": form.display_name}
    try:
        with database() as connection:
            connection.execute(
                "INSERT INTO account (id, email, display_name, password_hash) VALUES (%s, %s, %s, %s)",
                (user["id"], user["email"], user["display_name"], password_hash),
            )
            create_session(connection, request, response, user)
    except UniqueViolation:
        raise HTTPException(409, "An account already exists for this email.") from None
    return {"user": user}


@app.post("/api/login")
def login(form: Credentials, request: Request, response: Response):
    with database() as connection:
        user = connection.execute(
            "SELECT id, email, display_name, password_hash FROM account WHERE email = %s",
            (form.email.lower(),),
        ).fetchone()
        password_hash = user.pop("password_hash") if user else DUMMY_PASSWORD
        if not PASSWORD.verify(form.password, password_hash) or not user:
            raise HTTPException(401, "Email or password is incorrect.")
        create_session(connection, request, response, user)
    return {"user": user}


@app.post("/api/logout", status_code=204)
def logout(request: Request, response: Response):
    if token := auth_token(request):
        with database() as connection:
            if user := current_user(connection, request):
                connection.execute("DELETE FROM listening WHERE listener = %s", (f"user:{user['id']}",))
            connection.execute("DELETE FROM account_session WHERE token_hash = %s", (token_hash(token),))
    response.delete_cookie(AUTH_COOKIE, secure=SECURE_COOKIES, httponly=True, samesite="lax")
    response.delete_cookie(LEGACY_AUTH_COOKIE)


@app.get("/api/stations")
def stations(
    q: str = Query("", max_length=120),
    country: str = Query("", max_length=2),
    offset: int = Query(0, ge=0),
    limit: int = Query(30, ge=1, le=60),
):
    search = q.strip().lower()
    with database() as connection:
        matches = connection.execute(
            """SELECT * FROM station
               WHERE (%s = '' OR country_code = %s)
                 AND strpos(lower(concat_ws(' ', name, country, region, language, tags)), %s) > 0
               ORDER BY (lower(name) = %s) DESC, votes DESC, id
               LIMIT %s OFFSET %s""",
            (country, country.upper(), search, search, limit + 1, offset),
        ).fetchall()
    return {"stations": matches[:limit], "has_more": len(matches) > limit}


@app.get("/api/stations/map")
def map_stations(q: str = Query("", max_length=120)):
    with database() as connection:
        points = connection.execute(
            """SELECT id, name, latitude, longitude FROM station
               WHERE latitude IS NOT NULL AND longitude IS NOT NULL
                 AND strpos(lower(concat_ws(' ', name, country, region, language, tags)), %s) > 0""",
            (q.strip().lower(),),
        ).fetchall()
    return points


@app.get("/api/stations/{station_id}")
def station_details(station_id: UUID):
    with database() as connection:
        station = connection.execute("SELECT * FROM station WHERE id = %s", (station_id,)).fetchone()
    if not station:
        raise HTTPException(404, "Station unavailable.")
    return station


@app.get("/api/stations/{station_id}/now-playing")
def now_playing(station_id: UUID, response: Response):
    with database() as connection:
        station = connection.execute("SELECT stream_url FROM station WHERE id = %s", (station_id,)).fetchone()
    if not station:
        raise HTTPException(404, "Station unavailable.")
    response.headers["Cache-Control"] = "no-store"
    return current_track(station["stream_url"])


@app.get("/api/favorites")
def favorites(request: Request):
    with database() as connection:
        user = require_user(connection, request)
        return connection.execute(
            """SELECT station.* FROM favorite JOIN station ON station.id = favorite.station_id
               WHERE account_id = %s ORDER BY saved_at DESC""", (user["id"],)
        ).fetchall()


@app.put("/api/favorites/{station_id}", status_code=204)
def save_station(station_id: UUID, request: Request):
    with database() as connection:
        user = require_user(connection, request)
        if not connection.execute("SELECT 1 FROM station WHERE id = %s", (station_id,)).fetchone():
            raise HTTPException(404, "Station unavailable.")
        connection.execute(
            "INSERT INTO favorite (account_id, station_id) VALUES (%s, %s) ON CONFLICT DO NOTHING",
            (user["id"], station_id),
        )


@app.delete("/api/favorites/{station_id}", status_code=204)
def remove_station(station_id: UUID, request: Request):
    with database() as connection:
        user = require_user(connection, request)
        connection.execute("DELETE FROM favorite WHERE account_id = %s AND station_id = %s", (user["id"], station_id))


@app.post("/api/listening", status_code=204)
def heartbeat(playback: Playback, request: Request):
    with database() as connection:
        listener = listener_id(connection, request)
        if not connection.execute("SELECT 1 FROM station WHERE id = %s", (playback.station_id,)).fetchone():
            raise HTTPException(404, "Station unavailable.")
        connection.execute(
            """INSERT INTO listening (listener, playback_id, station_id) VALUES (%s, %s, %s)
               ON CONFLICT (listener, playback_id) DO UPDATE SET last_seen = now()""",
            (listener, playback.playback_id, playback.station_id),
        )


@app.delete("/api/listening/{playback_id}", status_code=204)
def stop_listening(playback_id: UUID, request: Request):
    with database() as connection:
        listener = listener_id(connection, request)
        connection.execute("DELETE FROM listening WHERE listener = %s AND playback_id = %s", (listener, playback_id))


@app.get("/api/leaderboard")
def leaderboard():
    with database() as connection:
        connection.execute("DELETE FROM listening WHERE last_seen < now() - interval '5 minutes'")
        return connection.execute(
            """WITH active AS (
                   SELECT DISTINCT ON (listener) listener, station_id
                   FROM listening WHERE last_seen > now() - interval '45 seconds'
                   ORDER BY listener, started_at DESC, playback_id
               ), counts AS (
                   SELECT station_id, count(*) AS listeners FROM active GROUP BY station_id
               )
               SELECT station.*, counts.listeners FROM counts JOIN station ON station.id = counts.station_id
               ORDER BY counts.listeners DESC, station.name, station.id LIMIT 20"""
        ).fetchall()
