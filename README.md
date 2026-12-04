# pan

Explore a globe of live stations, listen in the browser, and save stations to your profile. The leaderboard ranks stations by listeners currently playing a stream in this app.

## Run with Docker

With Docker Desktop running, start the frontend, API, and database from the project directory:

```powershell
docker compose up --build -d --wait
```

Open http://localhost:5173. The API docs are at http://localhost:5173/docs. The first run pulls the base images and builds the app.

To stop the stack, run `docker compose down`. The `pan_data` volume keeps accounts and saved stations.

## Local development

For hot reload, start just PostgreSQL in Docker and run the API and frontend locally. Requires Node.js 22 and Python 3.11+.

```powershell
docker compose up -d db
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --port 8000
```

In a second terminal:

```powershell
cd frontend
npm ci
npm run dev
```

Open http://localhost:5173. FastAPI serves its API docs at http://127.0.0.1:8000/docs.

For an existing PostgreSQL instance, create a database if needed and set `DATABASE_URL` before starting FastAPI. The API applies Alembic migrations at startup. The initial migration also adopts databases created by earlier versions of Pan and preserves their existing rows. To run migrations separately from the API, run `python -m alembic -c backend/alembic.ini upgrade head` from the project directory.

Radio Browser imports in the background on first start, then checks for changed stations once a day. Only new or updated station records are written; a full reconciliation runs weekly to pick up stations that went offline or came back. Stations that leave the directory stay in saved lists. The player tries alternate stream URLs when available. HTTP streams, playlist links, and HLS streams are routed through the API so mixed-content and CORS restrictions do not block playback. Stations with missing coordinates remain searchable. The map uses Natural Earth geography. Country and capital labels appear first, followed by state and province boundaries and more city names as you zoom in.

Starting at zoom level 5, the map loads [Mapterhorn elevation tiles](https://mapterhorn.com/data-access/) to shade mountains and valleys beneath station markers and place labels.

Now playing shows station-provided title and artist in the station details and player, refreshing every 20 seconds. The first providers are laut.fm and SomaFM. Availability depends on each station's feed.

Listeners are counted when browser playback starts. The player sends a heartbeat every 15 seconds. Stale sessions expire from the leaderboard after 45 seconds. Signed-in listeners are counted once per account, and guests once per browser session.

Accounts use email and password with server-side sessions. A permanent account ID identifies favorites and can also be used when OAuth is added. For HTTPS hosting, set `SECURE_COOKIES=true` and route `/api` to FastAPI from the same origin as the frontend. Build the production frontend with `npm run build` in the frontend directory.
