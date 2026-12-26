-- Platform data and what the whole database shares: users, their Telegram accounts, sealed sessions, the roles of
-- the services, num() and dt(). Applied once per start by reader/schema.py, before the user and account templates,
-- inside one transaction under the advisory lock. Names are qualified: the caller's search_path does not matter.

CREATE SCHEMA IF NOT EXISTS core;
REVOKE ALL ON SCHEMA core FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;   -- schema.pending() keys off public.chats: only the owner creates there

CREATE TABLE IF NOT EXISTS core.users (
    id          serial PRIMARY KEY,
    tg_id       bigint UNIQUE,                 -- who talks to the bot; NULL until known
    name        text NOT NULL DEFAULT '',
    is_operator boolean NOT NULL DEFAULT false,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS core.accounts (       -- a Telegram account read for a user: its data is acc_<id>
    id          serial PRIMARY KEY,
    user_id     int NOT NULL REFERENCES core.users,
    tg_id       bigint,
    name        text NOT NULL DEFAULT '',
    enabled     boolean NOT NULL DEFAULT true,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS core.sessions (       -- the Telegram session, sealed (reader/crypto.py)
    account_id  int PRIMARY KEY REFERENCES core.accounts,
    sealed      text NOT NULL,
    source_sha  text NOT NULL DEFAULT '',
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS core.logins (         -- sign-ins made by the connector, taken over by the collector
    id          serial PRIMARY KEY,
    user_id     int NOT NULL REFERENCES core.users,
    account_id  int REFERENCES core.accounts,    -- a new login of this account; NULL: whichever account it is
    tg_id       bigint NOT NULL,
    name        text NOT NULL DEFAULT '',
    sealed      text,                            -- NULL once handled
    status      text NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'done', 'rejected')),
    error       text NOT NULL DEFAULT '',        -- why it was rejected, for the owner
    created_at  timestamptz NOT NULL DEFAULT now()
);
-- apps connected by OAuth (reader/oauth.py), with MCP_ORIGIN set. None of it gets into the daily dumps (docker-compose.yml): a restored
-- copy must not give back the access that was taken away
CREATE TABLE IF NOT EXISTS core.app_clients (    -- what an app says of itself: the panel asks, the courier brings, a later question clears away
    client_id   text PRIMARY KEY,                -- the address of that document
    asked_at    timestamptz NOT NULL DEFAULT now(),
    document    text,
    error       text NOT NULL DEFAULT ''         -- why there is none, for the owner
);
CREATE TABLE IF NOT EXISTS core.app_grants (     -- one yes of the owner; deleted: the app is cut off
    id          int GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    client_id   text NOT NULL,
    name        text NOT NULL,                   -- the client's own word, never to be shown without its host
    redirect_host text NOT NULL,                 -- where the access was sent
    resource    text NOT NULL,                   -- MCP_ORIGIN/mcp of that day: with another address the access is over
    created_at  timestamptz NOT NULL DEFAULT now(),
    used_at     timestamptz                      -- NULL: the app has not come for its tokens yet
);
CREATE TABLE IF NOT EXISTS core.app_tokens (
    hash        bytea PRIMARY KEY,               -- sha256: the token itself is nowhere here
    grant_id    int NOT NULL REFERENCES core.app_grants ON DELETE CASCADE,
    kind        text NOT NULL DEFAULT 'code' CHECK (kind IN ('code', 'access', 'refresh')),
    redirect_uri text,                           -- of a code: what the app has to repeat, and what it has to prove (PKCE)
    challenge   text,
    expires_at  timestamptz NOT NULL,
    used_at     timestamptz                      -- a code and a refresh token work once
);
CREATE INDEX IF NOT EXISTS app_tokens_grant ON core.app_tokens (grant_id);
-- new messages wake an app (reader/events.py): where it wants to hear of them. One that is over stays a day, to be remembered by
CREATE TABLE IF NOT EXISTS core.app_events (
    id          text PRIMARY KEY,                -- sub_...: made of whose it is, where to and what of
    grant_id    int NOT NULL REFERENCES core.app_grants ON DELETE CASCADE,
    url         text NOT NULL,
    chat_id     bigint,                          -- NULL: every chat the owner has chosen for it (wake_chats of the accounts)
    secret      text NOT NULL,                   -- of the app: what is posted there is signed with it
    created_at  timestamptz NOT NULL DEFAULT now(),   -- it hears of what is written after that
    expires_at  timestamptz NOT NULL,
    verified_at timestamptz,                     -- the address has said that it wants this; nothing is posted before
    error       text NOT NULL DEFAULT ''         -- how the last event failed that was given up, or the question before the first; one word of courier.py
);
CREATE TABLE IF NOT EXISTS core.app_deliveries ( -- one message told to one address, for a day
    id          text PRIMARY KEY DEFAULT 'evt_' || gen_random_uuid(),   -- the same at every try: the app knows by it what it has had already
    sub_id      text NOT NULL REFERENCES core.app_events ON DELETE CASCADE,
    account_id  int NOT NULL,                    -- a private chat has the same id in two accounts
    chat_id     bigint NOT NULL,
    msg_id      bigint NOT NULL,
    at          timestamptz NOT NULL,            -- when it was written
    tries       int NOT NULL DEFAULT 0,
    next_at     timestamptz NOT NULL DEFAULT now(),
    done_at     timestamptz,                     -- taken or given up
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (sub_id, account_id, chat_id, msg_id)
);
CREATE INDEX IF NOT EXISTS app_deliveries_due ON core.app_deliveries (next_at) WHERE done_at IS NULL;
ALTER TABLE core.accounts ADD COLUMN IF NOT EXISTS label text NOT NULL DEFAULT '';   -- the owner's own name for it
CREATE UNIQUE INDEX IF NOT EXISTS accounts_tg_id ON core.accounts (tg_id) WHERE tg_id IS NOT NULL;
-- what an account is called everywhere: reader/accounts.py and the column "account" of the views in u_<id>
CREATE OR REPLACE VIEW core.account_titles AS
    SELECT id, user_id, tg_id, enabled,
           base || CASE WHEN count(*) FILTER (WHERE enabled) OVER (PARTITION BY user_id, base) > 1 THEN ' (' || id || ')' ELSE '' END AS title
    FROM (SELECT *, coalesce(nullif(label, ''), nullif(name, ''), '{account} ' || id) AS base FROM core.accounts) a;

CREATE EXTENSION IF NOT EXISTS pg_trgm SCHEMA public;
REVOKE TEMP ON DATABASE reader FROM PUBLIC;
-- open to everybody and allowed in a read-only transaction: one query of the agent could fill the disk with WAL, with
-- files of snapshots or with the queue of notifications, or take every place in the table of locks, and then no service
-- can write. By name: the arguments differ between versions of Postgres. The unlocking ones stay: asyncpg calls
-- pg_advisory_unlock_all() on every connection it takes back
DO $$ DECLARE f regprocedure; BEGIN
    FOR f IN SELECT oid FROM pg_proc WHERE proname IN ('pg_logical_emit_message', 'pg_export_snapshot', 'pg_notify')
             OR proname ~ '^pg_(try_)?advisory_(xact_)?lock' LOOP
        EXECUTE format('REVOKE EXECUTE ON FUNCTION %s FROM PUBLIC', f);
    END LOOP;
END $$;

-- numbers and dates as 1C and Excel write them in text: "1 234,50", "6 020,00 грн", "81,7%", "01.11.2026"
CREATE OR REPLACE FUNCTION public.num(t text) RETURNS numeric LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE s text;
BEGIN
    s := regexp_replace(coalesce(t, ''), '[[:space:]  ''’]', '', 'g');
    s := translate(s, '−–', '--');                          -- Unicode minus and en dash
    s := regexp_replace(s, '(грн\.?|uah|₴|\$|€|%)$', '', 'i');
    IF s ~ '^\(.*\)$' THEN s := '-' || substr(s, 2, length(s) - 2); END IF;   -- (1 234,50): negative
    s := regexp_replace(s, '\.$', '');                      -- "12."
    IF s ~ '^[-+]?[0-9]{1,3}([.,])[0-9]{3}(\1[0-9]{3})+$' THEN       -- 1.234.567 / 12,345,678: groups, no decimals
        s := regexp_replace(s, '[.,]', '', 'g');
    END IF;
    s := replace(s, ',', '.');
    s := regexp_replace(s, '\.(?=.*\.)', '', 'g');        -- 1.234.567.50 -> 1234567.50
    IF s ~ '^[-+]?[0-9]+(\.[0-9]+)?$' OR s ~ '^[-+]?\.[0-9]+$' THEN
        RETURN s::numeric;
    END IF;
    RETURN NULL;
END $$;
CREATE OR REPLACE FUNCTION public.dt(t text) RETURNS date LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE m text[];
BEGIN
    m := regexp_match(coalesce(t, ''), '^\s*([0-9]{1,2})\.([0-9]{1,2})\.([0-9]{4}|[0-9]{2})(?![0-9])');
    IF m IS NOT NULL THEN
        RETURN make_date(CASE WHEN length(m[3]) = 2 THEN 2000 + m[3]::int ELSE m[3]::int END, m[2]::int, m[1]::int);
    END IF;
    m := regexp_match(coalesce(t, ''), '^\s*([0-9]{4})-([0-9]{2})-([0-9]{2})');
    IF m IS NOT NULL THEN
        RETURN make_date(m[1]::int, m[2]::int, m[3]::int);
    END IF;
    RETURN NULL;
EXCEPTION WHEN datetime_field_overflow OR invalid_datetime_format OR numeric_value_out_of_range THEN
    RETURN NULL;
END $$;
GRANT EXECUTE ON FUNCTION public.num(text), public.dt(text) TO PUBLIC;

-- roles of the services: cluster-wide, created once; their grants are in user.sql and account.sql

-- read-only role for MCP: NOLOGIN until the collector sets the password (reader/common.py), as for every role below
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent_ro') THEN
        CREATE ROLE agent_ro NOLOGIN CONNECTION LIMIT 2;
    END IF;
END $$;
ALTER ROLE agent_ro SET default_transaction_read_only = on;
ALTER ROLE agent_ro SET statement_timeout = '30s';
DO $$ BEGIN   -- Postgres 17+: a bound on the whole transaction too
    IF current_setting('server_version_num')::int >= 170000 THEN
        EXECUTE 'ALTER ROLE agent_ro SET transaction_timeout = ''35s''';
    END IF;
END $$;
ALTER ROLE agent_ro CONNECTION LIMIT 2;
ALTER ROLE agent_ro SET temp_file_limit = '200MB';
ALTER ROLE agent_ro SET work_mem = '4MB';
ALTER ROLE agent_ro SET datestyle = 'ISO, DMY';     -- '01.11.2026'::date is the 1st of November, not January 11
ALTER ROLE agent_ro SET timezone = '{tz}';   -- date::date, date_trunc, extract(hour): days as the owner has them (TZ_NAME)
ALTER ROLE agent_ro SET log_min_messages = 'fatal';  -- an error of a query may quote a message; the agent still gets it
GRANT CONNECT ON DATABASE reader TO agent_ro;
GRANT USAGE ON SCHEMA public TO agent_ro;

-- role of the MCP server: reads the archive, changes what agents may change (rules of chats, the directory, decisions, settings), never answers
-- a request; password set by the collector
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mcp_app') THEN
        CREATE ROLE mcp_app NOLOGIN;
    END IF;
END $$;
ALTER ROLE mcp_app SET statement_timeout = '30s';
ALTER ROLE mcp_app SET work_mem = '8MB';
ALTER ROLE mcp_app SET timezone = '{tz}';
GRANT CONNECT ON DATABASE reader TO mcp_app;
GRANT USAGE ON SCHEMA public TO mcp_app;

-- role of the indexer: it parses untrusted files, so it gets only what the parsing needs; password set by the
-- collector (INDEXER_DB_PASSWORD)
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'indexer_app') THEN
        CREATE ROLE indexer_app NOLOGIN;
    END IF;
END $$;
ALTER ROLE indexer_app SET statement_timeout = '120s';
GRANT CONNECT ON DATABASE reader TO indexer_app;
GRANT USAGE ON SCHEMA public TO indexer_app;

-- role of the admin panel (reader/admin.py): counts and dates, the rules of chats, the directory of people; never the
-- text or the files of messages, nor who sent which one. Password set by the collector (ADMIN_DB_PASSWORD)
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'admin_app') THEN
        CREATE ROLE admin_app NOLOGIN;
    END IF;
END $$;
ALTER ROLE admin_app SET statement_timeout = '15s';
ALTER ROLE admin_app SET timezone = '{tz}';
GRANT CONNECT ON DATABASE reader TO admin_app;
GRANT USAGE ON SCHEMA public TO admin_app;

-- role of the recognizer: it sends files to outside services, so it sees no message text and nobody's name; only the
-- list of the user's own accounts
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'recognizer_app') THEN
        CREATE ROLE recognizer_app NOLOGIN;
    END IF;
END $$;
ALTER ROLE recognizer_app SET statement_timeout = '60s';
ALTER ROLE recognizer_app SET timezone = '{tz}';
GRANT CONNECT ON DATABASE reader TO recognizer_app;
GRANT USAGE ON SCHEMA public TO recognizer_app;

-- role of the connector: it signs in to Telegram and leaves the sealed session here; it reads back only what became of
-- it, never a session, not even its own. Password set by the collector (CONNECTOR_DB_PASSWORD)
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connector_app') THEN
        CREATE ROLE connector_app NOLOGIN;
    END IF;
END $$;
ALTER ROLE connector_app CONNECTION LIMIT 4;
ALTER ROLE connector_app SET statement_timeout = '15s';
GRANT CONNECT ON DATABASE reader TO connector_app;
GRANT USAGE ON SCHEMA core TO connector_app;
GRANT INSERT (user_id, account_id, tg_id, name, sealed), SELECT (id, status, error) ON core.logins TO connector_app;
GRANT USAGE ON SEQUENCE core.logins_id_seq TO connector_app;

-- role of the courier (reader/courier.py): it goes out to addresses that strangers name, so it sees nothing but those addresses, what it
-- has to post there and, of each account, where and when somebody has written in the chats chosen for that (wake_messages): never a word
-- of it. Password set by the collector (COURIER_DB_PASSWORD)
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'courier_app') THEN
        CREATE ROLE courier_app NOLOGIN;
    END IF;
END $$;
ALTER ROLE courier_app CONNECTION LIMIT 2;
ALTER ROLE courier_app SET statement_timeout = '15s';
GRANT CONNECT ON DATABASE reader TO courier_app;
GRANT USAGE ON SCHEMA core TO courier_app;
GRANT SELECT, UPDATE (document, error) ON core.app_clients TO courier_app;
GRANT SELECT, UPDATE (verified_at, error), DELETE ON core.app_events TO courier_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON core.app_deliveries TO courier_app;
GRANT SELECT (id, enabled) ON core.accounts TO courier_app;
GRANT SELECT (id, resource) ON core.app_grants TO courier_app;   -- which of them have access still

-- the services that work with every account: the list of accounts, and connections shared by all of them
-- (reader/accounts.py). Each limit is at least twice what the service opens, for the moment it is replaced by a new one.
-- With agent_ro, connector_app and courier_app that is half of max_connections (100); the rest is the owner's: the notifier, the
-- backup and up to 4 for the process of each account
ALTER ROLE mcp_app CONNECTION LIMIT 20;
ALTER ROLE indexer_app CONNECTION LIMIT 4;
ALTER ROLE recognizer_app CONNECTION LIMIT 6;
ALTER ROLE admin_app CONNECTION LIMIT 12;
GRANT USAGE ON SCHEMA core TO mcp_app, indexer_app, recognizer_app, admin_app;
GRANT SELECT (id, user_id, tg_id, name, label, enabled) ON core.accounts TO mcp_app, indexer_app, recognizer_app, admin_app;
GRANT SELECT ON core.account_titles TO mcp_app, indexer_app, recognizer_app, admin_app;
GRANT UPDATE (label) ON core.accounts TO admin_app;

-- connected apps: only the panel gives access, as a code that lives for minutes; the server changes it for tokens. It can take access
-- away and never give it. Neither reads back a code or a token of its own: they are stored as hashes
GRANT SELECT, INSERT (client_id), DELETE ON core.app_clients TO admin_app;
GRANT SELECT, INSERT (client_id, name, redirect_host, resource), DELETE ON core.app_grants TO admin_app;
GRANT INSERT (hash, grant_id, redirect_uri, challenge, expires_at) ON core.app_tokens TO admin_app;   -- no kind: codes only
GRANT SELECT, UPDATE (used_at), DELETE ON core.app_grants TO mcp_app;
GRANT SELECT, INSERT, UPDATE (used_at), DELETE ON core.app_tokens TO mcp_app;
-- the server keeps the subscriptions: it neither reads a secret back nor says itself that an address wants to be posted to
GRANT SELECT (id, grant_id, url, chat_id, created_at, expires_at, verified_at, error), INSERT (id, grant_id, url, chat_id, secret, expires_at),
    UPDATE (secret, created_at, expires_at), DELETE ON core.app_events TO mcp_app;
GRANT SELECT (id, grant_id, url, chat_id, created_at, expires_at, verified_at, error) ON core.app_events TO admin_app;
