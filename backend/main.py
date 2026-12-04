import asyncio
import hashlib
import os
import secrets
from contextlib import asynccontextmanager, suppress
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, EmailStr, StringConstraints
from psycopg.errors import UniqueViolation
from pwdlib import PasswordHash
from sqlalchemy import Text, delete, func, select, text
from sqlalchemy.dialects.postgresql import ARRAY, insert
from sqlalchemy.exc import IntegrityError

from .catalog import catalog_worker
from .db import migrate_database, sessions
from .models import Account, AccountSession, Favorite, Listening, Station
from .now_playing import current_track
from .streams import proxy_signed_stream, proxy_station_stream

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
    await asyncio.to_thread(migrate_database)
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


def public_user(account):
    return {"id": account.id, "email": account.email, "display_name": account.display_name}


def current_user(db, request):
    token = auth_token(request)
    if token:
        return db.scalar(
            select(Account)
            .join(AccountSession)
            .where(AccountSession.token_hash == token_hash(token), AccountSession.expires_at > func.now())
        )
    return None


def require_user(db, request):
    if user := current_user(db, request):
        return user
    raise HTTPException(401, "Sign in to manage saved stations.")


def guest_listener(request):
    guest = request.cookies.get(GUEST_COOKIE) or request.cookies.get(LEGACY_GUEST_COOKIE)
    if guest:
        return f"guest:{token_hash(guest)}"
    return None


def listener_id(db, request):
    if user := current_user(db, request):
        return f"user:{user.id}"
    if guest := guest_listener(request):
        return guest
    raise HTTPException(409, "Open the app to start a listening session.")


def create_session(db, request, response, user):
    old_token = auth_token(request)
    if old_token:
        db.execute(delete(AccountSession).where(AccountSession.token_hash == token_hash(old_token)))
    db.execute(delete(AccountSession).where(AccountSession.expires_at <= func.now()))
    if guest := guest_listener(request):
        db.execute(delete(Listening).where(Listening.listener == guest))
    token = secrets.token_urlsafe(32)
    db.add(AccountSession(
        token_hash=token_hash(token),
        account_id=user.id,
        expires_at=func.now() + text("interval '30 days'"),
    ))
    set_cookie(response, AUTH_COOKIE, token)
    response.delete_cookie(LEGACY_AUTH_COOKIE)


@app.get("/api/health")
def health():
    with sessions.begin() as db:
        db.execute(select(1))
    return {"status": "ok"}


@app.get("/api/session")
def session(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if not request.cookies.get(GUEST_COOKIE):
        guest = request.cookies.get(LEGACY_GUEST_COOKIE) or secrets.token_urlsafe(32)
        set_cookie(response, GUEST_COOKIE, guest)
        response.delete_cookie(LEGACY_GUEST_COOKIE)
    with sessions.begin() as db:
        user = current_user(db, request)
    if not request.cookies.get(AUTH_COOKIE) and (legacy_token := request.cookies.get(LEGACY_AUTH_COOKIE)):
        if user:
            set_cookie(response, AUTH_COOKIE, legacy_token)
        response.delete_cookie(LEGACY_AUTH_COOKIE)
    return {"user": public_user(user) if user else None}


@app.post("/api/register", status_code=201)
def register(form: Registration, request: Request, response: Response):
    user = Account(
        id=uuid4(),
        email=form.email.lower(),
        display_name=form.display_name,
        password_hash=PASSWORD.hash(form.password),
    )
    try:
        with sessions.begin() as db:
            db.add(user)
            db.flush()
            create_session(db, request, response, user)
    except IntegrityError as error:
        if not isinstance(error.orig, UniqueViolation):
            raise
        raise HTTPException(409, "An account already exists for this email.") from None
    return {"user": public_user(user)}


@app.post("/api/login")
def login(form: Credentials, request: Request, response: Response):
    with sessions.begin() as db:
        user = db.scalar(select(Account).where(Account.email == form.email.lower()))
        password_hash = user.password_hash if user else DUMMY_PASSWORD
        if not PASSWORD.verify(form.password, password_hash) or not user:
            raise HTTPException(401, "Email or password is incorrect.")
        create_session(db, request, response, user)
    return {"user": public_user(user)}


@app.post("/api/logout", status_code=204)
def logout(request: Request, response: Response):
    if token := auth_token(request):
        with sessions.begin() as db:
            if user := current_user(db, request):
                db.execute(delete(Listening).where(Listening.listener == f"user:{user.id}"))
            db.execute(delete(AccountSession).where(AccountSession.token_hash == token_hash(token)))
    response.delete_cookie(AUTH_COOKIE, secure=SECURE_COOKIES, httponly=True, samesite="lax")
    response.delete_cookie(LEGACY_AUTH_COOKIE)


StationPreset = Literal["college", "community", "news-talk", "jazz", "classical", "rock", "pop"]
PRESET_TAGS: dict[StationPreset, tuple[str, ...]] = {
    "college": (
        "college", "college radio", "campus radio", "student radio", "student",
        "university", "university radio", "radio universitaria", "universitaria",
    ),
    "community": ("community", "community radio", "community radio station"),
    "news-talk": (
        "news", "local news", "world news", "international news", "news talk",
        "talk", "talk radio", "local talk", "talk & speech",
    ),
    "jazz": ("jazz", "smooth jazz", "classic jazz", "jazz fusion", "vocal jazz", "latin jazz"),
    "classical": ("classical", "classical music", "classical piano", "classical guitar", "classical baroque"),
    "rock": ("rock", "classic rock", "alternative rock", "indie rock", "hard rock", "college rock"),
    "pop": ("pop", "pop music", "dance pop", "indie pop", "synthpop", "k-pop"),
}


def station_search(search: str, preset: StationPreset | None):
    matches = Station.catalog_available
    if search:
        fields = func.concat_ws(" ", Station.name, Station.country, Station.region, Station.language, Station.tags)
        matches = matches & (func.strpos(func.lower(fields), search) > 0)
    if preset:
        tags = func.regexp_split_to_array(func.lower(func.btrim(Station.tags)), r"\s*,\s*", type_=ARRAY(Text))
        matches = matches & tags.overlap(list(PRESET_TAGS[preset]))
    return matches


@app.get("/api/stations")
def stations(
    q: str = Query("", max_length=120),
    country: str = Query("", max_length=2),
    offset: int = Query(0, ge=0),
    limit: int = Query(30, ge=1, le=60),
    preset: StationPreset | None = None,
):
    search = q.strip().lower()
    query = select(Station).where(station_search(search, preset))
    if country:
        query = query.where(Station.country_code == country.upper())
    with sessions.begin() as db:
        total = db.scalar(select(func.count()).select_from(query.subquery()))
        matches = db.scalars(
            query.order_by((func.lower(Station.name) == search).desc(), Station.votes.desc(), Station.id)
            .limit(limit + 1).offset(offset)
        ).all()
    return {"stations": matches[:limit], "has_more": len(matches) > limit, "total": total}


@app.get("/api/stations/map")
def map_stations(q: str = Query("", max_length=120), preset: StationPreset | None = None):
    query = select(Station.id, Station.name, Station.latitude, Station.longitude).where(
        Station.latitude.is_not(None),
        Station.longitude.is_not(None),
        station_search(q.strip().lower(), preset),
    )
    with sessions.begin() as db:
        return [dict(point) for point in db.execute(query).mappings()]


@app.get("/api/stations/{station_id}")
def station_details(station_id: UUID):
    with sessions.begin() as db:
        station = db.get(Station, station_id)
    if not station:
        raise HTTPException(404, "Station unavailable.")
    return station


@app.get("/api/stations/{station_id}/stream/{index}")
async def station_stream(station_id: UUID, index: int, request: Request):
    return await proxy_station_stream(station_id, index, request)


@app.get("/api/stream/{token}")
async def stream_child(token: str, request: Request):
    return await proxy_signed_stream(token, request)


@app.get("/api/stations/{station_id}/now-playing")
def now_playing(station_id: UUID, response: Response):
    with sessions.begin() as db:
        stream_url = db.scalar(select(Station.stream_url).where(Station.id == station_id))
    if stream_url is None:
        raise HTTPException(404, "Station unavailable.")
    response.headers["Cache-Control"] = "no-store"
    return current_track(stream_url)


@app.get("/api/favorites")
def favorites(request: Request):
    with sessions.begin() as db:
        user = require_user(db, request)
        return db.scalars(
            select(Station).join(Favorite).where(Favorite.account_id == user.id).order_by(Favorite.saved_at.desc())
        ).all()


@app.put("/api/favorites/{station_id}", status_code=204)
def save_station(station_id: UUID, request: Request):
    with sessions.begin() as db:
        user = require_user(db, request)
        if db.scalar(select(Station.id).where(Station.id == station_id)) is None:
            raise HTTPException(404, "Station unavailable.")
        db.execute(insert(Favorite).values(account_id=user.id, station_id=station_id).on_conflict_do_nothing())


@app.delete("/api/favorites/{station_id}", status_code=204)
def remove_station(station_id: UUID, request: Request):
    with sessions.begin() as db:
        user = require_user(db, request)
        db.execute(delete(Favorite).where(Favorite.account_id == user.id, Favorite.station_id == station_id))


@app.post("/api/listening", status_code=204)
def heartbeat(playback: Playback, request: Request):
    with sessions.begin() as db:
        listener = listener_id(db, request)
        if db.scalar(select(Station.id).where(Station.id == playback.station_id)) is None:
            raise HTTPException(404, "Station unavailable.")
        db.execute(
            insert(Listening)
            .values(listener=listener, playback_id=playback.playback_id, station_id=playback.station_id)
            .on_conflict_do_update(index_elements=[Listening.listener, Listening.playback_id], set_={"last_seen": func.now()})
        )


@app.delete("/api/listening/{playback_id}", status_code=204)
def stop_listening(playback_id: UUID, request: Request):
    with sessions.begin() as db:
        listener = listener_id(db, request)
        db.execute(delete(Listening).where(Listening.listener == listener, Listening.playback_id == playback_id))


@app.get("/api/leaderboard")
def leaderboard():
    with sessions.begin() as db:
        db.execute(delete(Listening).where(Listening.last_seen < func.now() - text("interval '5 minutes'")))
        ranking = db.execute(
            text("""WITH active AS (
                   SELECT DISTINCT ON (listener) listener, station_id
                   FROM listening WHERE last_seen > now() - interval '45 seconds'
                   ORDER BY listener, started_at DESC, playback_id
               ), counts AS (
                   SELECT station_id, count(*) AS listeners FROM active GROUP BY station_id
               )
               SELECT station.*, counts.listeners FROM counts JOIN station ON station.id = counts.station_id
               ORDER BY counts.listeners DESC, station.name, station.id LIMIT 20""")
        ).mappings()
        return [dict(station) for station in ranking]
