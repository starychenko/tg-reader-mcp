-- Read-only Telegram reader: chats of the owner's "read" folder, their messages, digest items.
-- Runs on every start of every container: the advisory lock serialises concurrent first runs.
SELECT pg_advisory_xact_lock(4242);

CREATE TABLE IF NOT EXISTS chats (
    id            bigint PRIMARY KEY,        -- marked id (-100... supergroups/channels, -N basic groups, N users)
    title         text NOT NULL DEFAULT '',
    kind          text NOT NULL DEFAULT '',  -- group | supergroup | channel | user
    enabled       boolean NOT NULL DEFAULT false,  -- in the folder right now
    synced_msg_id bigint,                    -- catch-up watermark: advanced only by polling, never by live events
    updated_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS people (
    id        bigint PRIMARY KEY,            -- marked id, same as messages.sender_id
    name      text NOT NULL,
    username  text
);

CREATE TABLE IF NOT EXISTS messages (
    chat_id     bigint NOT NULL REFERENCES chats(id),
    msg_id      bigint NOT NULL,
    date        timestamptz NOT NULL,        -- sent in Telegram
    stored_at   timestamptz NOT NULL DEFAULT now(),  -- first stored or text last changed: digest windows use it
    sender_id   bigint,
    sender_name text,
    mentioned   boolean NOT NULL DEFAULT false,  -- Telegram's own flag: the owner was mentioned or replied to
    text        text NOT NULL DEFAULT '',
    media       text,
    reply_to    bigint,
    topic_id    bigint,
    fwd_from    text,
    edited_at   timestamptz,
    deleted     boolean NOT NULL DEFAULT false,
    PRIMARY KEY (chat_id, msg_id)
);
CREATE INDEX IF NOT EXISTS messages_date ON messages (date);

-- what the digest found: kept open across digests until closed with evidence or expired
CREATE TABLE IF NOT EXISTS items (
    id          serial PRIMARY KEY,
    chat_id     bigint NOT NULL,
    msg_id      bigint NOT NULL,
    kind        text NOT NULL,
    text        text NOT NULL,
    due         text,
    status      text NOT NULL DEFAULT 'open',    -- open | closed | expired
    created_at  timestamptz NOT NULL DEFAULT now(),
    closed_at   timestamptz,
    closed_by   bigint,                          -- msg_id of the evidence in the same chat
    UNIQUE (chat_id, msg_id, kind)
);

CREATE TABLE IF NOT EXISTS digests (
    id          serial PRIMARY KEY,
    created_at  timestamptz NOT NULL DEFAULT now(),
    period_from timestamptz NOT NULL,
    period_to   timestamptz NOT NULL,
    messages    int NOT NULL,
    cut         int NOT NULL DEFAULT 0,
    text        text NOT NULL,
    sent        boolean NOT NULL DEFAULT false,
    model       text,
    tokens_in   int,
    tokens_out  int
);

CREATE TABLE IF NOT EXISTS state (
    key        text PRIMARY KEY,
    value      text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- earlier version of this schema (17.12): columns added later
ALTER TABLE chats ADD COLUMN IF NOT EXISTS synced_msg_id bigint;
ALTER TABLE chats DROP COLUMN IF EXISTS backfill_days;
ALTER TABLE chats DROP COLUMN IF EXISTS backfilled;
ALTER TABLE messages ADD COLUMN IF NOT EXISTS stored_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE messages ADD COLUMN IF NOT EXISTS mentioned boolean NOT NULL DEFAULT false;
ALTER TABLE digests ADD COLUMN IF NOT EXISTS cut int NOT NULL DEFAULT 0;
ALTER TABLE digests DROP COLUMN IF EXISTS items;
ALTER TABLE state ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();
CREATE INDEX IF NOT EXISTS messages_stored ON messages (stored_at);

-- 17.12 v3: rules, dialogs, attachments
CREATE TABLE IF NOT EXISTS chat_rules (
    chat_id    bigint PRIMARY KEY,
    mode       text NOT NULL CHECK (mode IN ('include', 'exclude')),
    note       text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS dialogs (            -- every chat of the account, refreshed by the collector
    id        bigint PRIMARY KEY,
    title     text NOT NULL,
    kind      text NOT NULL,
    username  text,
    folders   text[] NOT NULL DEFAULT '{}',
    last_date timestamptz,
    unread    int,
    archived  boolean NOT NULL DEFAULT false
);
ALTER TABLE messages ADD COLUMN IF NOT EXISTS out boolean NOT NULL DEFAULT false;
ALTER TABLE messages ADD COLUMN IF NOT EXISTS media_kind text;
ALTER TABLE messages ADD COLUMN IF NOT EXISTS media_size bigint;
ALTER TABLE messages ADD COLUMN IF NOT EXISTS media_status text;   -- pending|stored|too_big|skipped|failed|gone|evicted
ALTER TABLE messages ADD COLUMN IF NOT EXISTS media_path text;     -- relative to MEDIA_DIR
ALTER TABLE messages ADD COLUMN IF NOT EXISTS media_mime text;
ALTER TABLE messages ADD COLUMN IF NOT EXISTS media_name text;
ALTER TABLE messages ADD COLUMN IF NOT EXISTS media_tries int NOT NULL DEFAULT 0;
ALTER TABLE chats ADD COLUMN IF NOT EXISTS backfill_low bigint;
ALTER TABLE chats ADD COLUMN IF NOT EXISTS backfill_done boolean NOT NULL DEFAULT true;  -- chats before v3 were done
UPDATE messages SET media_name = substring(media FROM '^файл: (.*)$')
    WHERE media_name IS NULL AND media_status = 'stored' AND media LIKE 'файл: %';
CREATE INDEX IF NOT EXISTS messages_media_pending ON messages (date) WHERE media_status = 'pending';
CREATE EXTENSION IF NOT EXISTS pg_trgm;
-- search_saved looks in text, the attachment label and recognized words together: the index is on exactly that expression
ALTER TABLE messages ADD COLUMN IF NOT EXISTS recognized text NOT NULL DEFAULT '';   -- words of a voice message, text of a photo
DROP INDEX IF EXISTS messages_text_trgm, messages_search_trgm;
CREATE INDEX IF NOT EXISTS messages_find_trgm ON messages
    USING gin (lower(text || ' ' || coalesce(media, '') || ' ' || recognized) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS messages_chat_date ON messages (chat_id, date);
CREATE INDEX IF NOT EXISTS messages_mine ON messages (chat_id, date) WHERE out AND NOT deleted;   -- waiting_for_me

-- who is who: roles for agents and the urgent-alert list (alert = any message from them to the owner is urgent)
CREATE TABLE IF NOT EXISTS directory (
    id         serial PRIMARY KEY,
    person_id  bigint,                       -- Telegram id when known (or found through people.username)
    username   text,                         -- without @
    name       text NOT NULL,
    role       text NOT NULL DEFAULT '',
    dept       text NOT NULL DEFAULT '',
    team       boolean NOT NULL DEFAULT false,   -- the owner's own team
    alert      boolean NOT NULL DEFAULT false,
    note       text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS directory_username ON directory (lower(username)) WHERE username IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS directory_person ON directory (person_id) WHERE person_id IS NOT NULL;

-- what was decided and agreed: written by agents with the source message, for "how did we agree on X"
CREATE TABLE IF NOT EXISTS decisions (
    id         serial PRIMARY KEY,
    decided_on date NOT NULL,
    topic      text NOT NULL,
    text       text NOT NULL,
    who        text NOT NULL DEFAULT '',
    chat_id    bigint,
    msg_id     bigint,
    status     text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'replaced', 'cancelled')),
    note       text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- urgent alerts already delivered by the bot
CREATE TABLE IF NOT EXISTS alerts_sent (
    chat_id bigint NOT NULL,
    msg_id  bigint NOT NULL,
    reason  text NOT NULL,
    sent_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (chat_id, msg_id)
);

-- forum topics of saved chats: names for "(тема ...)" and the topic filter
CREATE TABLE IF NOT EXISTS topics (
    chat_id    bigint NOT NULL,
    topic_id   bigint NOT NULL,
    title      text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (chat_id, topic_id)
);
CREATE INDEX IF NOT EXISTS messages_topic ON messages (chat_id, topic_id, msg_id) WHERE topic_id IS NOT NULL;

-- 12.2026: files as rows (indexer.py), for search inside files and sql over tables
CREATE TABLE IF NOT EXISTS doc_files (
    chat_id    bigint NOT NULL,
    msg_id     bigint NOT NULL,
    source     text NOT NULL,                -- media_path and size parsed: a re-downloaded file is parsed again
    name       text NOT NULL DEFAULT '',
    kind       text NOT NULL DEFAULT '',     -- excel | csv | word | pdf | text
    sheets     jsonb NOT NULL DEFAULT '[]',  -- [{name, hidden, rows, cut}]
    rows       int NOT NULL DEFAULT 0,
    cut        boolean NOT NULL DEFAULT false,
    notes      text NOT NULL DEFAULT '',
    error      text,                         -- why it could not be parsed (not retried until the file changes)
    parsed_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (chat_id, msg_id),
    FOREIGN KEY (chat_id, msg_id) REFERENCES messages (chat_id, msg_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS doc_rows (
    chat_id  bigint NOT NULL,
    msg_id   bigint NOT NULL,
    sheet    smallint NOT NULL,              -- index in doc_files.sheets, from 0
    row_num  int NOT NULL,                   -- row number in the file (Excel row, CSV line, PDF line on the page)
    cells    text[] NOT NULL,
    line     text NOT NULL,                  -- cells joined by " | ": what search looks in
    PRIMARY KEY (chat_id, msg_id, sheet, row_num),
    FOREIGN KEY (chat_id, msg_id) REFERENCES doc_files (chat_id, msg_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS doc_rows_line_trgm ON doc_rows USING gin (lower(line) gin_trgm_ops);

-- what an MCP reader may see: only chats of the folder, no deleted messages
CREATE OR REPLACE VIEW v_messages WITH (security_barrier) AS
    SELECT m.chat_id, c.title AS chat, m.msg_id, m.date, m.sender_name, m.mentioned, m.text, m.media,
           m.reply_to, m.topic_id, m.fwd_from, m.edited_at,
           m.out, m.media_kind, m.media_size, m.media_status, m.media_name, m.sender_id, t.title AS topic, m.recognized
    FROM messages m JOIN chats c ON c.id = m.chat_id
    LEFT JOIN topics t ON t.chat_id = m.chat_id AND t.topic_id = m.topic_id
    WHERE c.enabled AND NOT m.deleted;
CREATE OR REPLACE VIEW v_items WITH (security_barrier) AS
    SELECT i.id, c.title AS chat, i.msg_id, i.kind, i.text, i.due, i.status, i.created_at, i.closed_at
    FROM items i JOIN chats c ON c.id = i.chat_id WHERE c.enabled;

CREATE OR REPLACE VIEW v_chats WITH (security_barrier) AS
    SELECT id, title, kind FROM chats WHERE enabled;
CREATE OR REPLACE VIEW v_dialogs WITH (security_barrier) AS
    SELECT d.id, d.title, d.kind, d.username, d.folders, d.last_date, d.unread, d.archived,
           coalesce(c.enabled, false) AS saved, r.mode AS rule
    FROM dialogs d LEFT JOIN chats c ON c.id = d.id LEFT JOIN chat_rules r ON r.chat_id = d.id;

-- read-only role for MCP: NOLOGIN until ops sets a password and LOGIN (docs in README)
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
ALTER ROLE agent_ro SET timezone = 'Europe/Kyiv';   -- date::date, date_trunc, extract(hour): Kyiv days
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM agent_ro;
REVOKE TEMP ON DATABASE reader FROM PUBLIC;
GRANT CONNECT ON DATABASE reader TO agent_ro;
GRANT USAGE ON SCHEMA public TO agent_ro;
CREATE OR REPLACE VIEW v_directory WITH (security_barrier) AS
    SELECT d.id, coalesce(d.person_id, p.id) AS person_id, d.username, d.name, d.role, d.dept, d.team, d.alert, d.note
    FROM directory d LEFT JOIN LATERAL (
        SELECT id FROM people WHERE d.username IS NOT NULL AND lower(people.username) = lower(d.username) LIMIT 1) p ON true;
CREATE OR REPLACE VIEW v_decisions WITH (security_barrier) AS
    SELECT id, decided_on, topic, text, who, chat_id, msg_id, status, note, created_at FROM decisions;
-- numbers and dates as 1C and Excel write them in text: "1 234,50", "6 020,00 грн", "81,7%", "01.11.2026"
CREATE OR REPLACE FUNCTION num(t text) RETURNS numeric LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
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
CREATE OR REPLACE FUNCTION dt(t text) RETURNS date LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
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
GRANT EXECUTE ON FUNCTION num(text), dt(text) TO PUBLIC;

CREATE OR REPLACE VIEW v_files WITH (security_barrier) AS
    SELECT f.chat_id, c.title AS chat, f.msg_id, m.date, m.sender_name, f.name, f.kind, f.sheets, f.rows, f.cut,
           f.notes, f.error
    FROM doc_files f JOIN messages m ON m.chat_id = f.chat_id AND m.msg_id = f.msg_id JOIN chats c ON c.id = f.chat_id
    WHERE c.enabled AND NOT m.deleted;
CREATE OR REPLACE VIEW v_doc_rows WITH (security_barrier) AS
    SELECT r.chat_id, c.title AS chat, r.msg_id, m.date, f.name AS file, r.sheet + 1 AS sheet_no,
           f.sheets -> r.sheet ->> 'name' AS sheet, r.row_num, r.cells, r.line,
           coalesce((f.sheets -> r.sheet ->> 'header_row')::int, 0) AS header_row,   -- 0: no header found
           ARRAY(SELECT jsonb_array_elements_text(coalesce(f.sheets -> r.sheet -> 'header', '[]'))) AS hdr
    FROM doc_rows r JOIN doc_files f ON f.chat_id = r.chat_id AND f.msg_id = r.msg_id
    JOIN messages m ON m.chat_id = r.chat_id AND m.msg_id = r.msg_id JOIN chats c ON c.id = r.chat_id
    WHERE c.enabled AND NOT m.deleted;
GRANT SELECT ON v_messages, v_items, v_chats, v_dialogs, v_directory, v_decisions, v_files, v_doc_rows TO agent_ro;
-- tables parsed before header detection existed are parsed again (the indexer picks them up)
DELETE FROM doc_files WHERE error IS NULL AND kind IN ('excel', 'csv') AND jsonb_typeof(sheets) = 'array'
    AND jsonb_array_length(sheets) > 0 AND NOT (sheets -> 0 ? 'header');
-- Office files Excel encrypts with its default password are read now; "older" failures are tried again
DELETE FROM doc_files WHERE error LIKE 'старий Excel (.xls) не читається: Can''t find workbook%'
    OR error LIKE 'не вдалося розібрати (%). Схоже, файл захищений паролем.';

-- role of the MCP server: reads, and edits only which chats are saved; password set by the collector
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mcp_app') THEN
        CREATE ROLE mcp_app NOLOGIN CONNECTION LIMIT 10;
    END IF;
END $$;
ALTER ROLE mcp_app SET statement_timeout = '30s';
ALTER ROLE mcp_app SET work_mem = '8MB';
ALTER ROLE mcp_app SET timezone = 'Europe/Kyiv';
GRANT CONNECT ON DATABASE reader TO mcp_app;
GRANT USAGE ON SCHEMA public TO mcp_app;
GRANT SELECT ON chats, messages, people, dialogs, chat_rules, items, v_dialogs, doc_files, doc_rows, topics TO mcp_app;
GRANT INSERT, UPDATE, DELETE ON chat_rules TO mcp_app;
GRANT SELECT, INSERT, UPDATE ON directory, decisions TO mcp_app;
GRANT SELECT ON v_directory, v_decisions TO mcp_app;
GRANT USAGE ON SEQUENCE directory_id_seq, decisions_id_seq TO mcp_app;
GRANT SELECT ON state TO mcp_app;
REVOKE INSERT, UPDATE, DELETE ON state FROM mcp_app;
-- the only state the MCP may change: "rules changed, re-read them"
CREATE OR REPLACE FUNCTION request_rules_refresh() RETURNS void LANGUAGE sql SECURITY DEFINER
    SET search_path = public, pg_temp AS $$
    INSERT INTO state (key, value, updated_at) VALUES ('rules_changed', '1', now())
    ON CONFLICT (key) DO UPDATE SET value = '1', updated_at = now();
$$;
REVOKE ALL ON FUNCTION request_rules_refresh() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION request_rules_refresh() TO mcp_app;

-- what the agent changed in the trusted data (people, chats saved, decisions): the notifier tells the owner,
-- so a change made on the word of a chat message never goes unseen
CREATE TABLE IF NOT EXISTS audit (
    id      bigserial PRIMARY KEY,
    at      timestamptz NOT NULL DEFAULT now(),
    text    text NOT NULL,
    sent_at timestamptz
);
GRANT INSERT ON audit TO mcp_app;
GRANT USAGE ON SEQUENCE audit_id_seq TO mcp_app;

-- every tool call of the agent (kept 90 days by the collector): where it struggles, what it looks for
CREATE TABLE IF NOT EXISTS tool_calls (
    id     bigserial PRIMARY KEY,
    at     timestamptz NOT NULL DEFAULT now(),
    tool   text NOT NULL,
    args   jsonb NOT NULL DEFAULT '{}',
    ms     int,
    chars  int,                     -- size of the answer
    head   text,                    -- its start and end: counts and paging hints are there
    tail   text,
    error  text
);
CREATE INDEX IF NOT EXISTS tool_calls_at ON tool_calls (at);
GRANT INSERT ON tool_calls TO mcp_app;
GRANT USAGE ON SEQUENCE tool_calls_id_seq TO mcp_app;
CREATE OR REPLACE VIEW v_tool_calls AS SELECT id, at, tool, args, ms, chars, head, tail, error FROM tool_calls;
GRANT SELECT ON v_tool_calls TO agent_ro;

-- role of the indexer: it parses untrusted files, so it gets only what the parsing needs; password set by the
-- collector (INDEXER_DB_PASSWORD)
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'indexer_app') THEN
        CREATE ROLE indexer_app NOLOGIN CONNECTION LIMIT 4;
    END IF;
END $$;
ALTER ROLE indexer_app SET statement_timeout = '120s';
GRANT CONNECT ON DATABASE reader TO indexer_app;
GRANT USAGE ON SCHEMA public TO indexer_app;
REVOKE SELECT ON chats, messages FROM indexer_app;   -- message text is not the indexer's business
GRANT SELECT (id, enabled) ON chats TO indexer_app;
GRANT SELECT (chat_id, msg_id, date, deleted, media_path, media_size, media_mime, media_name, media_status, media_kind)
    ON messages TO indexer_app;
GRANT SELECT, INSERT, DELETE ON doc_files, doc_rows TO indexer_app;
CREATE OR REPLACE FUNCTION indexer_heartbeat() RETURNS void LANGUAGE sql SECURITY DEFINER
    SET search_path = public, pg_temp AS $$
    INSERT INTO state (key, value, updated_at) VALUES ('indexer:heartbeat', now()::text, now())
    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now();
$$;
REVOKE ALL ON FUNCTION indexer_heartbeat() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION indexer_heartbeat() TO indexer_app;

-- how often the owner talks to people whose chats are NOT saved: only a count of days, never any text
-- (collect.py, once a day; saved chats are counted from messages)
CREATE TABLE IF NOT EXISTS activity (
    chat_id    bigint PRIMARY KEY,
    days30     int NOT NULL,
    capped     boolean NOT NULL DEFAULT false,   -- counting stopped early: at least this many
    checked_at timestamptz NOT NULL DEFAULT now()
);

-- the owner asked to delete what is stored of a chat he no longer saves; done by the collector (it has the files)
CREATE TABLE IF NOT EXISTS purge_requests (
    chat_id  bigint PRIMARY KEY,
    asked_at timestamptz NOT NULL DEFAULT now()
);

-- role of the admin panel (reader/admin.py): counts and dates, the rules of chats, the directory of people; never the
-- text or the files of messages, nor who sent which one (v_admin_people: only how many a person sent in 30 days). Password set by the collector (ADMIN_DB_PASSWORD)
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'admin_app') THEN
        CREATE ROLE admin_app NOLOGIN CONNECTION LIMIT 6;
    END IF;
END $$;
ALTER ROLE admin_app SET statement_timeout = '15s';
ALTER ROLE admin_app SET timezone = 'Europe/Kyiv';
GRANT CONNECT ON DATABASE reader TO admin_app;
GRANT USAGE ON SCHEMA public TO admin_app;
REVOKE ALL ON messages, state, audit FROM admin_app;
GRANT SELECT (chat_id, date, deleted, media_status, media_size) ON messages TO admin_app;
GRANT SELECT ON chats, dialogs, chat_rules, activity TO admin_app;
GRANT INSERT, UPDATE, DELETE ON chat_rules TO admin_app;
CREATE OR REPLACE VIEW v_admin_state WITH (security_barrier) AS
    SELECT key, value, updated_at FROM state WHERE key IN ('heartbeat', 'problems', 'backup:last', 'indexer:heartbeat', 'me', 'folders', 'recognizer');
GRANT SELECT ON v_admin_state TO admin_app;
GRANT INSERT (text, sent_at) ON audit TO admin_app;   -- sent_at: the owner's own clicks need no alert to the owner
GRANT USAGE ON SEQUENCE audit_id_seq TO admin_app;
GRANT EXECUTE ON FUNCTION request_rules_refresh() TO admin_app;
GRANT SELECT, INSERT, DELETE ON purge_requests TO admin_app;
CREATE OR REPLACE VIEW v_admin_people WITH (security_barrier) AS
    SELECT p.id, p.name, p.username, s.n, s.chats, s.last_date FROM people p JOIN (
        SELECT sender_id, count(*) AS n, count(DISTINCT chat_id) AS chats, max(date) AS last_date FROM messages
        WHERE date > now() - interval '30 days' AND NOT deleted GROUP BY sender_id) s ON s.sender_id = p.id
    WHERE p.id > 0;   -- people, not channels and groups
GRANT SELECT ON v_admin_people, v_directory TO admin_app;
GRANT INSERT, UPDATE ON directory TO admin_app;
GRANT SELECT (id) ON directory TO admin_app;
GRANT USAGE ON SEQUENCE directory_id_seq TO admin_app;

-- settings of the panel (reader/settings.py): a row wins over .env; value is JSON
CREATE TABLE IF NOT EXISTS settings (
    key        text PRIMARY KEY,
    value      text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
-- keys of the recognition services: the panel writes them and cannot read them back, only the recognizer reads them.
-- Left out of the daily dumps (docker-compose.yml): after a restore the owner enters them again.
CREATE TABLE IF NOT EXISTS secrets (
    name       text PRIMARY KEY,
    value      text NOT NULL,
    hint       text NOT NULL,                     -- the last 4 characters
    status     text NOT NULL DEFAULT '',          -- '' not tried yet | ok | why it does not work
    checked_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now()
);
-- voice messages and photos already handled; the words themselves are in messages.recognized
CREATE TABLE IF NOT EXISTS recognition (
    chat_id bigint NOT NULL,
    msg_id  bigint NOT NULL,
    status  text NOT NULL,                        -- done | empty | error
    model   text NOT NULL,
    error   text,
    tries   int NOT NULL DEFAULT 1,
    at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (chat_id, msg_id),
    FOREIGN KEY (chat_id, msg_id) REFERENCES messages (chat_id, msg_id) ON DELETE CASCADE
);
-- what was spent, apart from the messages: deleting a chat does not make room under the month's limit
CREATE TABLE IF NOT EXISTS recognition_usage (
    month   date NOT NULL,                        -- first day, Kyiv
    kind    text NOT NULL,                        -- voice | photo
    model   text NOT NULL,
    n       int NOT NULL DEFAULT 0,
    seconds double precision NOT NULL DEFAULT 0,
    usd     double precision NOT NULL DEFAULT 0,
    PRIMARY KEY (month, kind, model)
);
GRANT SELECT ON settings TO mcp_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON settings TO admin_app;
REVOKE ALL ON secrets FROM admin_app;
GRANT SELECT (name, hint, status, checked_at, updated_at), INSERT (name, value, hint), DELETE ON secrets TO admin_app;
GRANT SELECT ON recognition_usage TO admin_app;

-- role of the recognizer: it sends files to outside services, so it sees no message text and no names
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'recognizer_app') THEN
        CREATE ROLE recognizer_app NOLOGIN CONNECTION LIMIT 6;
    END IF;
END $$;
ALTER ROLE recognizer_app SET statement_timeout = '60s';
ALTER ROLE recognizer_app SET timezone = 'Europe/Kyiv';
GRANT CONNECT ON DATABASE reader TO recognizer_app;
GRANT USAGE ON SCHEMA public TO recognizer_app;
GRANT SELECT (id, enabled) ON chats TO recognizer_app;
GRANT SELECT (id, folders) ON dialogs TO recognizer_app;
GRANT SELECT (chat_id, msg_id, date, deleted, media_kind, media_status, media_path, media_tries), UPDATE (recognized, media_status)
    ON messages TO recognizer_app;
GRANT SELECT ON settings TO recognizer_app;
GRANT SELECT, UPDATE (status, checked_at) ON secrets TO recognizer_app;
GRANT SELECT, INSERT, UPDATE ON recognition, recognition_usage TO recognizer_app;
CREATE OR REPLACE FUNCTION recognizer_report(report text) RETURNS void LANGUAGE sql SECURITY DEFINER
    SET search_path = public, pg_temp AS $$
    INSERT INTO state (key, value, updated_at) VALUES ('recognizer', report, now())
    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now();
$$;
REVOKE ALL ON FUNCTION recognizer_report(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION recognizer_report(text) TO recognizer_app;
