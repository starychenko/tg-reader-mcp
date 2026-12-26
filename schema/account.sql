-- Data of one Telegram account: chats of the owner's "read" folder, their messages, digest items. Schema acc_<id>.
-- Applied on every start by reader/schema.py with search_path = acc_<id>, u_<uid>, public: the names below land in
-- {acc}, the views see the user's tables in {usr}. {acc} and {usr} are replaced with the schema names.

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
CREATE INDEX IF NOT EXISTS people_username ON people (lower(username));   -- v_directory, for every person in it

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
ALTER TABLE messages ADD COLUMN IF NOT EXISTS media_id bigint;     -- Telegram's number of the file; NULL: stored before 24.12
ALTER TABLE chats ADD COLUMN IF NOT EXISTS backfill_low bigint;
ALTER TABLE chats ADD COLUMN IF NOT EXISTS backfill_done boolean NOT NULL DEFAULT true;  -- chats before v3 were done
UPDATE messages SET media_name = substring(media FROM '^файл: (.*)$')
    WHERE media_name IS NULL AND media_status = 'stored' AND media LIKE 'файл: %';
CREATE INDEX IF NOT EXISTS messages_media_pending ON messages (date) WHERE media_status = 'pending';
-- besides the plain text (reader/content.py). edit_hide: the edit only shows a new reaction or a view of a keyboard
ALTER TABLE messages ADD COLUMN IF NOT EXISTS quote text;                         -- the words of another message a reply is about
ALTER TABLE messages ADD COLUMN IF NOT EXISTS links text NOT NULL DEFAULT '';     -- a line "<address> <words>" for each
ALTER TABLE messages ADD COLUMN IF NOT EXISTS reactions jsonb;                    -- [{"emoji", "count", "mine", "by": [{"id", "name"}]}]
ALTER TABLE messages ADD COLUMN IF NOT EXISTS edit_hide boolean NOT NULL DEFAULT false;
-- search_saved looks in text, the attachment label, recognized words and links together: the index is on exactly that expression
-- (pg_trgm is in public, created by core.sql)
ALTER TABLE messages ADD COLUMN IF NOT EXISTS recognized text NOT NULL DEFAULT '';   -- words of a voice message, text of a photo
DROP INDEX IF EXISTS messages_text_trgm, messages_search_trgm, messages_find_trgm;
CREATE INDEX IF NOT EXISTS messages_words_trgm ON messages
    USING gin (lower(text || ' ' || coalesce(media, '') || ' ' || recognized || ' ' || links) gin_trgm_ops);
CREATE INDEX IF NOT EXISTS messages_chat_date ON messages (chat_id, date);
CREATE INDEX IF NOT EXISTS messages_mine ON messages (chat_id, date) WHERE out AND NOT deleted;   -- waiting_for_me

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

-- settings of the panel for the account's own groups (reader/settings.py): a row wins over .env; value is JSON
CREATE TABLE IF NOT EXISTS settings (
    key        text PRIMARY KEY,
    value      text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
-- what agents may do in Telegram (reader/permits.py): only the owner writes here, in the panel
CREATE TABLE IF NOT EXISTS owner_settings (
    key        text PRIMARY KEY,
    value      text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
-- the chats where they write at once. Not writable_chats, which an earlier version may have left here: there the owner confirmed each
-- message, and his yes to that is none to this
CREATE TABLE IF NOT EXISTS direct_chats (
    chat_id bigint PRIMARY KEY,
    title   text NOT NULL DEFAULT '',
    at      timestamptz NOT NULL DEFAULT now()
);
-- what agents see while u_<id>.chosen_only has a row: these chats and those that are in these folders of Telegram now. Only the
-- owner writes here. A private chat has the same id in two accounts, so each has a list of its own
CREATE TABLE IF NOT EXISTS chosen_chats (
    chat_id bigint PRIMARY KEY,
    title   text NOT NULL DEFAULT '',
    at      timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS chosen_folders (
    name text PRIMARY KEY,
    at   timestamptz NOT NULL DEFAULT now()
);
-- the chats where a new message wakes the connected apps that asked to be woken (reader/events.py). Only the owner writes here
CREATE TABLE IF NOT EXISTS wake_chats (
    chat_id bigint PRIMARY KEY,
    title   text NOT NULL DEFAULT '',
    at      timestamptz NOT NULL DEFAULT now()    -- what was written before that wakes nobody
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

-- tables parsed before header detection existed are parsed again (the indexer picks them up)
DELETE FROM doc_files WHERE error IS NULL AND kind IN ('excel', 'csv') AND jsonb_typeof(sheets) = 'array'
    AND jsonb_array_length(sheets) > 0 AND NOT (sheets -> 0 ? 'header');
-- Office files Excel encrypts with its default password are read now; "older" failures are tried again
DELETE FROM doc_files WHERE error LIKE 'старий Excel (.xls) не читається: Can''t find workbook%'
    OR error LIKE 'не вдалося розібрати (%). Схоже, файл захищений паролем.';

-- the chosen chats of now, for schema.visible(); acc: this account. A group and the supergroup it became are one chat. CASE: a
-- condition of a query comes down to every row of state, and most of the values there are no numbers. NOT MATERIALIZED, and a join where
-- an EXISTS would do: with either of those in it Postgres reads the archive by one process alone, even while the mode is off
CREATE OR REPLACE VIEW chosen_now AS
    WITH own AS NOT MATERIALIZED (
        SELECT chat_id AS id FROM chosen_chats UNION
        SELECT d.id FROM dialogs d CROSS JOIN unnest(d.folders) AS f JOIN chosen_folders c ON lower(c.name) = lower(f))
    SELECT substr('{acc}', 5)::int AS acc, id FROM own UNION
    SELECT substr('{acc}', 5)::int, CASE WHEN s.key LIKE 'migrated:%' THEN s.value::bigint END FROM state s JOIN own ON s.key = 'migrated:' || own.id UNION
    SELECT substr('{acc}', 5)::int, CASE WHEN s.key LIKE 'migrated:%' THEN substr(s.key, 10)::bigint END FROM state s JOIN own ON s.key LIKE 'migrated:%' AND s.value = own.id::text;

-- the saved chats an agent may read. A chat closed to it is out at once, before the collector hears of it.
-- An array, not a join: closed_chats is too short to be ever analyzed, and by its guess of the size of it the planner takes
-- the open chats for one and reads the whole archive for every search
CREATE OR REPLACE VIEW open_chats AS
    SELECT id, title, kind FROM chats
    WHERE enabled AND {visible:id};

-- what wakes an app, and all the courier sees of an account: ids and time. Telegram tells the time in whole seconds: what came in the very
-- second the owner chose the chat is new
CREATE OR REPLACE VIEW wake_messages WITH (security_barrier) AS
    SELECT m.chat_id, m.msg_id, m.date FROM messages m JOIN wake_chats w ON w.chat_id = m.chat_id AND m.date >= date_trunc('second', w.at) JOIN open_chats c ON c.id = m.chat_id
    WHERE NOT m.out AND NOT m.deleted;

-- what an MCP reader may see: only open chats, no deleted messages
CREATE OR REPLACE VIEW v_messages WITH (security_barrier) AS
    SELECT m.chat_id, c.title AS chat, m.msg_id, m.date, m.sender_name, m.mentioned, m.text, m.media,
           m.reply_to, m.topic_id, m.fwd_from, CASE WHEN NOT m.edit_hide THEN m.edited_at END AS edited_at,
           m.out, m.media_kind, m.media_size, m.media_status, m.media_name, m.sender_id, t.title AS topic, m.recognized,
           m.links, m.quote, m.reactions
    FROM messages m JOIN open_chats c ON c.id = m.chat_id
    LEFT JOIN topics t ON t.chat_id = m.chat_id AND t.topic_id = m.topic_id
    WHERE NOT m.deleted;
CREATE OR REPLACE VIEW v_items WITH (security_barrier) AS
    SELECT i.id, c.title AS chat, i.msg_id, i.kind, i.text, i.due, i.status, i.created_at, i.closed_at
    FROM items i JOIN open_chats c ON c.id = i.chat_id
    WHERE NOT EXISTS (SELECT 1 FROM messages m WHERE m.chat_id = i.chat_id AND m.msg_id = i.msg_id AND m.deleted);

CREATE OR REPLACE VIEW v_chats WITH (security_barrier) AS
    SELECT id, title, kind FROM open_chats;
CREATE OR REPLACE VIEW v_dialogs WITH (security_barrier) AS
    SELECT d.id, d.title, d.kind, d.username, d.folders, d.last_date, d.unread, d.archived,
           coalesce(c.enabled, false) AS saved, r.mode AS rule
    FROM dialogs d LEFT JOIN chats c ON c.id = d.id LEFT JOIN chat_rules r ON r.chat_id = d.id
    WHERE {visible:d.id};
-- directory and decisions are the user's ({usr}); people are this account's. An entry with a @username only is a person
-- while one alone was met with it and has no entry of their own: a username can pass to somebody else (the same in
-- u_<id>, reader/schema.py). Dropped first: CREATE OR REPLACE cannot take a column away (dept, before the groups)
DROP VIEW IF EXISTS v_directory;
CREATE VIEW v_directory WITH (security_barrier) AS
    SELECT d.id, coalesce(d.person_id, p.id) AS person_id, d.username, d.name, d.role,
           ARRAY(SELECT g.name FROM people_group_members m JOIN people_groups g ON g.id = m.group_id
                 WHERE m.directory_id = d.id ORDER BY g.key) AS groups, d.team, d.alert, d.note
    FROM directory d LEFT JOIN LATERAL (
        SELECT min(id) AS id FROM people WHERE d.username IS NOT NULL AND lower(people.username) = lower(d.username)
        HAVING count(*) = 1) p ON NOT EXISTS (SELECT 1 FROM directory o WHERE o.person_id = p.id);
CREATE OR REPLACE VIEW v_decisions WITH (security_barrier) AS
    SELECT id, decided_on, topic, text, who, chat_id, msg_id, status, note, created_at FROM decisions
    WHERE chat_id IS NULL OR {visible:chat_id,account_id};
CREATE OR REPLACE VIEW v_files WITH (security_barrier) AS
    SELECT f.chat_id, c.title AS chat, f.msg_id, m.date, m.sender_name, f.name, f.kind, f.sheets, f.rows, f.cut,
           f.notes, f.error
    FROM doc_files f JOIN messages m ON m.chat_id = f.chat_id AND m.msg_id = f.msg_id JOIN open_chats c ON c.id = f.chat_id
    WHERE NOT m.deleted;
CREATE OR REPLACE VIEW v_doc_rows WITH (security_barrier) AS
    SELECT r.chat_id, c.title AS chat, r.msg_id, m.date, f.name AS file, r.sheet + 1 AS sheet_no,
           f.sheets -> r.sheet ->> 'name' AS sheet, r.row_num, r.cells, r.line,
           coalesce((f.sheets -> r.sheet ->> 'header_row')::int, 0) AS header_row,   -- 0: no header found
           ARRAY(SELECT jsonb_array_elements_text(coalesce(nullif(f.sheets -> r.sheet -> 'header', 'null'), '[]'))) AS hdr
    FROM doc_rows r JOIN doc_files f ON f.chat_id = r.chat_id AND f.msg_id = r.msg_id
    JOIN messages m ON m.chat_id = r.chat_id AND m.msg_id = r.msg_id JOIN open_chats c ON c.id = r.chat_id
    WHERE NOT m.deleted;
CREATE OR REPLACE VIEW v_tool_calls AS SELECT id, at, tool, args, ms, chars, head, tail, error FROM tool_calls;
CREATE OR REPLACE VIEW v_admin_state WITH (security_barrier) AS
    SELECT key, value, updated_at FROM state WHERE key IN ('heartbeat', 'problems', 'backup:last', 'indexer:heartbeat', 'me', 'folders', 'recognizer', 'session', 'media:skipped')
        OR key LIKE 'migrated:%';   -- a group and the supergroup it became, for the panel to close both
CREATE OR REPLACE VIEW v_admin_people WITH (security_barrier) AS
    SELECT p.id, p.name, p.username, s.n, s.chats, s.last_date FROM people p JOIN (
        SELECT sender_id, count(*) AS n, count(DISTINCT chat_id) AS chats, max(date) AS last_date FROM messages
        WHERE date > now() - interval '30 days' AND NOT deleted GROUP BY sender_id) s ON s.sender_id = p.id
    WHERE p.id > 0;   -- people, not channels and groups

-- the only state the MCP may change: "rules changed, re-read them"
CREATE OR REPLACE FUNCTION request_rules_refresh() RETURNS void LANGUAGE sql SECURITY DEFINER
    SET search_path = {acc}, {usr}, pg_temp AS $$
    INSERT INTO state (key, value, updated_at) VALUES ('rules_changed', '1', now())
    ON CONFLICT (key) DO UPDATE SET value = '1', updated_at = now();
$$;
REVOKE ALL ON FUNCTION request_rules_refresh() FROM PUBLIC;
CREATE OR REPLACE FUNCTION indexer_heartbeat() RETURNS void LANGUAGE sql SECURITY DEFINER
    SET search_path = {acc}, {usr}, pg_temp AS $$
    INSERT INTO state (key, value, updated_at) VALUES ('indexer:heartbeat', now()::text, now())
    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now();
$$;
REVOKE ALL ON FUNCTION indexer_heartbeat() FROM PUBLIC;
CREATE OR REPLACE FUNCTION recognizer_report(report text) RETURNS void LANGUAGE sql SECURITY DEFINER
    SET search_path = {acc}, {usr}, pg_temp AS $$
    INSERT INTO state (key, value, updated_at) VALUES ('recognizer', report, now())
    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now();
$$;
REVOKE ALL ON FUNCTION recognizer_report(text) FROM PUBLIC;

-- grants: the roles are created in core.sql
REVOKE ALL ON SCHEMA {acc} FROM PUBLIC;

-- agent_ro (the agent's sql): nothing here, it reads the views in {usr}, which leave out disabled accounts
-- (USAGE: a denied table reads "permission denied", not "missing")
REVOKE ALL ON ALL TABLES IN SCHEMA {acc} FROM agent_ro;
GRANT USAGE ON SCHEMA {acc} TO agent_ro;

-- mcp_app
GRANT USAGE ON SCHEMA {acc} TO mcp_app;
GRANT SELECT ON chats, open_chats, messages, people, dialogs, chat_rules, items, v_dialogs, doc_files, doc_rows, topics TO mcp_app;
GRANT INSERT, UPDATE, DELETE ON chat_rules TO mcp_app;
GRANT SELECT ON v_directory, v_decisions TO mcp_app;
GRANT SELECT ON state TO mcp_app;
REVOKE INSERT, UPDATE, DELETE ON state FROM mcp_app;
GRANT EXECUTE ON FUNCTION request_rules_refresh() TO mcp_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON settings TO mcp_app;
GRANT SELECT ON v_admin_state TO mcp_app;
GRANT SELECT ON owner_settings, direct_chats, chosen_now, wake_chats TO mcp_app;   -- an agent never lets itself write, nor see more

-- indexer_app
GRANT USAGE ON SCHEMA {acc} TO indexer_app;
REVOKE SELECT ON chats, messages FROM indexer_app;   -- message text is not the indexer's business
GRANT SELECT (id, enabled) ON chats TO indexer_app;
GRANT SELECT (chat_id, msg_id, date, deleted, media_path, media_size, media_mime, media_name, media_status, media_kind)
    ON messages TO indexer_app;
GRANT SELECT, INSERT, DELETE ON doc_files, doc_rows TO indexer_app;
GRANT EXECUTE ON FUNCTION indexer_heartbeat() TO indexer_app;

-- admin_app (v_admin_people: only how many a person sent in 30 days)
GRANT USAGE ON SCHEMA {acc} TO admin_app;
REVOKE ALL ON messages, state FROM admin_app;
GRANT SELECT (chat_id, date, deleted, media_status, media_size) ON messages TO admin_app;
GRANT SELECT ON chats, dialogs, chat_rules, activity TO admin_app;
GRANT INSERT, UPDATE, DELETE ON chat_rules TO admin_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON owner_settings, direct_chats TO admin_app;
GRANT SELECT, INSERT, DELETE ON chosen_chats, chosen_folders, wake_chats TO admin_app;
GRANT SELECT ON chosen_now TO admin_app;
GRANT SELECT ON v_admin_state TO admin_app;
GRANT EXECUTE ON FUNCTION request_rules_refresh() TO admin_app;
GRANT SELECT, INSERT, DELETE ON purge_requests TO admin_app;
GRANT SELECT ON v_admin_people, v_directory TO admin_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON settings TO admin_app;

-- recognizer_app
GRANT USAGE ON SCHEMA {acc} TO recognizer_app;
GRANT SELECT (id, enabled) ON chats TO recognizer_app;
GRANT SELECT (id, folders) ON dialogs TO recognizer_app;
GRANT SELECT (chat_id, msg_id, date, deleted, media_kind, media_status, media_path, media_tries, media_id),
    UPDATE (recognized, media_status) ON messages TO recognizer_app;
GRANT SELECT ON settings TO recognizer_app;
GRANT SELECT, INSERT, UPDATE ON recognition TO recognizer_app;
GRANT EXECUTE ON FUNCTION recognizer_report(text) TO recognizer_app;

-- courier_app
GRANT USAGE ON SCHEMA {acc} TO courier_app;
GRANT SELECT ON wake_messages TO courier_app;
