CREATE TABLE IF NOT EXISTS station (
    id uuid PRIMARY KEY,
    name text NOT NULL,
    country text NOT NULL,
    country_code text NOT NULL,
    region text NOT NULL,
    language text NOT NULL,
    tags text NOT NULL,
    stream_url text NOT NULL,
    latitude double precision,
    longitude double precision,
    votes integer NOT NULL
);

CREATE INDEX IF NOT EXISTS station_popularity ON station (votes DESC, id);

CREATE TABLE IF NOT EXISTS account (
    id uuid PRIMARY KEY,
    email text NOT NULL UNIQUE,
    display_name text NOT NULL,
    password_hash text NOT NULL
);

CREATE TABLE IF NOT EXISTS account_session (
    token_hash text PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES account (id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS favorite (
    account_id uuid NOT NULL REFERENCES account (id) ON DELETE CASCADE,
    station_id uuid NOT NULL REFERENCES station (id) ON DELETE CASCADE,
    saved_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (account_id, station_id)
);

CREATE TABLE IF NOT EXISTS listening (
    listener text NOT NULL,
    playback_id uuid NOT NULL,
    station_id uuid NOT NULL REFERENCES station (id) ON DELETE CASCADE,
    started_at timestamptz NOT NULL DEFAULT now(),
    last_seen timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (listener, playback_id)
);

CREATE INDEX IF NOT EXISTS listening_last_seen ON listening (last_seen);
