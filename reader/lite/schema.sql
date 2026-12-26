-- The tables of schema/user.sql and schema/account.sql for the light edition: one user, one account, one SQLite file.
-- Applied when PRAGMA user_version is lower than VERSION of store.py: raise that with every change here, and write into CHANGES what a file that exists needs. Moments are whole microseconds since 1970 (UTC), days are texts "2026-12-25", lists are JSON;
-- which column holds which is told by its name (reader/lite/db.py). The marks in braces: schema.visible() and CHOSEN of store.py.
-- What the light edition has no use for is left out: digests, roles, the settings of the panel.

CREATE TABLE IF NOT EXISTS chats (
    id            INTEGER PRIMARY KEY,
    title         TEXT NOT NULL DEFAULT '',
    kind          TEXT NOT NULL DEFAULT '',
    enabled       INTEGER NOT NULL DEFAULT 0,
    synced_msg_id INTEGER,
    backfill_low  INTEGER,
    backfill_done INTEGER NOT NULL DEFAULT 0,
    updated_at    INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER))
);
CREATE TABLE IF NOT EXISTS people (id INTEGER PRIMARY KEY, name TEXT NOT NULL, username TEXT);
CREATE TABLE IF NOT EXISTS messages (
    chat_id      INTEGER NOT NULL REFERENCES chats (id),
    msg_id       INTEGER NOT NULL,
    date         INTEGER NOT NULL,
    stored_at    INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER)),
    sender_id    INTEGER,
    sender_name  TEXT,
    mentioned    INTEGER NOT NULL DEFAULT 0,
    out          INTEGER NOT NULL DEFAULT 0,
    text         TEXT NOT NULL DEFAULT '',
    media        TEXT,
    recognized   TEXT NOT NULL DEFAULT '',   -- the words of a voice message
    reply_to     INTEGER,
    topic_id     INTEGER,
    fwd_from     TEXT,
    edited_at    INTEGER,
    deleted      INTEGER NOT NULL DEFAULT 0,
    media_kind   TEXT,
    media_size   INTEGER,
    media_status TEXT,
    media_path   TEXT,
    media_mime   TEXT,
    media_name   TEXT,
    media_tries  INTEGER NOT NULL DEFAULT 0,
    media_id     INTEGER,
    quote        TEXT,
    links        TEXT NOT NULL DEFAULT '',
    reactions    TEXT,
    edit_hide    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (chat_id, msg_id)
);
CREATE INDEX IF NOT EXISTS messages_date ON messages (date, chat_id, msg_id);
CREATE INDEX IF NOT EXISTS messages_chat_date ON messages (chat_id, date);
CREATE INDEX IF NOT EXISTS messages_mine ON messages (chat_id, date) WHERE out AND NOT deleted;
CREATE INDEX IF NOT EXISTS messages_media ON messages (media_status, date) WHERE media_status IS NOT NULL;
CREATE INDEX IF NOT EXISTS messages_topic ON messages (chat_id, topic_id, msg_id) WHERE topic_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS state (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER))
);
CREATE TABLE IF NOT EXISTS chat_rules (
    chat_id    INTEGER PRIMARY KEY,
    mode       TEXT NOT NULL CHECK (mode IN ('include', 'exclude')),
    note       TEXT,
    created_at INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER))
);
CREATE TABLE IF NOT EXISTS dialogs (
    id        INTEGER PRIMARY KEY,
    title     TEXT NOT NULL,
    kind      TEXT NOT NULL,
    username  TEXT,
    folders   TEXT NOT NULL DEFAULT '[]',
    last_date INTEGER,
    unread    INTEGER,
    archived  INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS topics (
    chat_id    INTEGER NOT NULL,
    topic_id   INTEGER NOT NULL,
    title      TEXT NOT NULL,
    updated_at INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER)),
    PRIMARY KEY (chat_id, topic_id)
);
CREATE TABLE IF NOT EXISTS doc_files (
    chat_id   INTEGER NOT NULL,
    msg_id    INTEGER NOT NULL,
    source    TEXT NOT NULL,
    name      TEXT NOT NULL DEFAULT '',
    kind      TEXT NOT NULL DEFAULT '',
    sheets    TEXT NOT NULL DEFAULT '[]',
    rows      INTEGER NOT NULL DEFAULT 0,
    cut       INTEGER NOT NULL DEFAULT 0,
    notes     TEXT NOT NULL DEFAULT '',
    error     TEXT,
    parsed_at INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER)),
    PRIMARY KEY (chat_id, msg_id),
    FOREIGN KEY (chat_id, msg_id) REFERENCES messages (chat_id, msg_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS doc_rows (
    chat_id INTEGER NOT NULL,
    msg_id  INTEGER NOT NULL,
    sheet   INTEGER NOT NULL,
    row_num INTEGER NOT NULL,
    cells   TEXT NOT NULL,
    line    TEXT NOT NULL,
    PRIMARY KEY (chat_id, msg_id, sheet, row_num),
    FOREIGN KEY (chat_id, msg_id) REFERENCES doc_files (chat_id, msg_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS activity (
    chat_id    INTEGER PRIMARY KEY,
    days30     INTEGER NOT NULL,
    capped     INTEGER NOT NULL DEFAULT 0,
    checked_at INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER))
);
CREATE TABLE IF NOT EXISTS owner_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER))
);
CREATE TABLE IF NOT EXISTS direct_chats (
    chat_id INTEGER PRIMARY KEY,
    title   TEXT NOT NULL DEFAULT '',
    at      INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER))
);
CREATE TABLE IF NOT EXISTS chosen_only (one INTEGER PRIMARY KEY DEFAULT 1 CHECK (one = 1));
CREATE TABLE IF NOT EXISTS chosen_chats (
    chat_id INTEGER PRIMARY KEY,
    title   TEXT NOT NULL DEFAULT '',
    at      INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER))
);
CREATE TABLE IF NOT EXISTS chosen_folders (
    name TEXT PRIMARY KEY,
    at   INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER))
);
CREATE TABLE IF NOT EXISTS purge_requests (
    chat_id  INTEGER PRIMARY KEY,
    asked_at INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER))
);

CREATE TABLE IF NOT EXISTS directory (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id  INTEGER,
    username   TEXT,
    name       TEXT NOT NULL,
    role       TEXT NOT NULL DEFAULT '',
    dept       TEXT NOT NULL DEFAULT '',
    team       INTEGER NOT NULL DEFAULT 0,
    alert      INTEGER NOT NULL DEFAULT 0,
    note       TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER))
);
CREATE UNIQUE INDEX IF NOT EXISTS directory_username ON directory (username COLLATE NOCASE) WHERE username IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS directory_person ON directory (person_id) WHERE person_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS people_groups (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    key        TEXT NOT NULL UNIQUE,
    created_at INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER))
);
CREATE TABLE IF NOT EXISTS people_group_members (
    group_id     INTEGER NOT NULL REFERENCES people_groups (id) ON DELETE CASCADE,
    directory_id INTEGER NOT NULL REFERENCES directory (id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, directory_id)
);
CREATE INDEX IF NOT EXISTS people_group_members_person ON people_group_members (directory_id);
CREATE TABLE IF NOT EXISTS decisions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    decided_on TEXT NOT NULL,
    topic      TEXT NOT NULL,
    text       TEXT NOT NULL,
    who        TEXT NOT NULL DEFAULT '',
    chat_id    INTEGER,
    msg_id     INTEGER,
    status     TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'replaced', 'cancelled')),
    note       TEXT NOT NULL DEFAULT '',
    account_id INTEGER,
    created_at INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER)),
    updated_at INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER))
);
CREATE TABLE IF NOT EXISTS closed_chats (
    chat_id   INTEGER PRIMARY KEY,
    title     TEXT NOT NULL DEFAULT '',
    closed_at INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER))
);
CREATE TABLE IF NOT EXISTS audit (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    at      INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER)),
    text    TEXT NOT NULL,
    sent_at INTEGER,
    kind       TEXT,
    ref        TEXT,
    account_id INTEGER,
    chat_id    INTEGER,
    was        TEXT,
    became     TEXT,
    made_by    TEXT NOT NULL DEFAULT 'agent',
    undone_at  INTEGER,
    undone_by  TEXT,
    by_collector INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS requests (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER)),
    account_id INTEGER NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('send', 'edit', 'delete', 'react', 'forward', 'purge', 'setting', 'undo')),
    payload    TEXT NOT NULL,
    chat_id    INTEGER,
    from_chat  INTEGER,
    status     TEXT NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'approved', 'declined', 'expired', 'done', 'failed')),
    decided_at INTEGER,
    decided_by TEXT,
    done_at    INTEGER,
    tried_at   INTEGER,
    result     TEXT NOT NULL DEFAULT '',
    told_at    INTEGER,
    bot_msg_id INTEGER,
    CHECK (kind <> 'undo' OR status <> 'waiting')
);
CREATE UNIQUE INDEX IF NOT EXISTS requests_same ON requests (account_id, kind, payload) WHERE status = 'waiting';
CREATE TABLE IF NOT EXISTS outgoing (
    sha256 TEXT PRIMARY KEY,
    at     INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER)),
    size   INTEGER NOT NULL,
    looks  TEXT NOT NULL,
    head   TEXT NOT NULL,
    data   BLOB NOT NULL CHECK (length(data) = size AND size BETWEEN 1 AND 10485760)
);
CREATE TABLE IF NOT EXISTS tool_calls (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    at    INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER)),
    tool  TEXT NOT NULL,
    args  TEXT NOT NULL DEFAULT '{}',
    ms    INTEGER,
    chars INTEGER,
    head  TEXT,
    tail  TEXT,
    error TEXT
);
CREATE INDEX IF NOT EXISTS tool_calls_at ON tool_calls (at);

-- voice messages already handled; the words themselves are in messages.recognized
CREATE TABLE IF NOT EXISTS recognition (
    chat_id INTEGER NOT NULL,
    msg_id  INTEGER NOT NULL,
    status  TEXT NOT NULL,
    model   TEXT NOT NULL,
    error   TEXT,
    tries   INTEGER NOT NULL DEFAULT 1,
    at      INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER)),
    PRIMARY KEY (chat_id, msg_id),
    FOREIGN KEY (chat_id, msg_id) REFERENCES messages (chat_id, msg_id) ON DELETE CASCADE
);
-- the key of the service that recognizes them: one at most
CREATE TABLE IF NOT EXISTS secrets (
    name       TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    hint       TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT '',
    checked_at INTEGER,
    updated_at INTEGER NOT NULL DEFAULT (CAST((julianday('now') - 2440587.5) * 86400000000 AS INTEGER))
);
CREATE TABLE IF NOT EXISTS recognition_usage (
    month   TEXT NOT NULL,
    kind    TEXT NOT NULL,
    model   TEXT NOT NULL,
    n       INTEGER NOT NULL DEFAULT 0,
    seconds REAL NOT NULL DEFAULT 0,
    usd     REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (month, kind, model)
);

-- never filled here, but the cleaning and the settings the two editions share look into them
CREATE TABLE IF NOT EXISTS items (chat_id INTEGER, msg_id INTEGER, kind TEXT, text TEXT, created_at INTEGER);
CREATE TABLE IF NOT EXISTS digests (created_at INTEGER);
CREATE TABLE IF NOT EXISTS alerts_sent (chat_id INTEGER, msg_id INTEGER, reason TEXT, sent_at INTEGER, PRIMARY KEY (chat_id, msg_id));
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS user_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);

DROP VIEW IF EXISTS v_admin_state;
CREATE VIEW v_admin_state AS SELECT key, value, updated_at FROM state;
DROP VIEW IF EXISTS chosen_now;
CREATE VIEW chosen_now AS {chosen_now};
DROP VIEW IF EXISTS open_chats;
CREATE VIEW open_chats AS
    SELECT id, title, kind FROM chats
    WHERE enabled AND {visible:id};
DROP VIEW IF EXISTS v_dialogs;
CREATE VIEW v_dialogs AS
    SELECT d.id, d.title, d.kind, d.username, d.folders, d.last_date, d.unread, d.archived,
           coalesce(c.enabled, 0) AS saved, r.mode AS rule
    FROM dialogs d LEFT JOIN chats c ON c.id = d.id LEFT JOIN chat_rules r ON r.chat_id = d.id
    WHERE {visible:d.id};
DROP VIEW IF EXISTS v_directory;
CREATE VIEW v_directory AS
    WITH known (directory_id, id) AS (
        SELECT d.id, min(p.id) FROM directory d JOIN people p ON lower(p.username) = lower(d.username) GROUP BY d.id HAVING count(*) = 1)
    SELECT d.id, coalesce(d.person_id, p.id) AS person_id, d.username, d.name, d.role,
           (SELECT json_group_array(x.name) FROM (SELECT g.name FROM people_group_members m JOIN people_groups g ON g.id = m.group_id
                                                  WHERE m.directory_id = d.id ORDER BY g.key) x) AS groups, d.team, d.alert, d.note
    FROM directory d LEFT JOIN known p ON p.directory_id = d.id
        AND NOT EXISTS (SELECT 1 FROM directory o WHERE o.person_id = p.id);
DROP VIEW IF EXISTS v_decisions;
CREATE VIEW v_decisions AS
    SELECT id, decided_on, topic, text, who, chat_id, msg_id, status, note, created_at, account_id FROM decisions
    WHERE chat_id IS NULL OR {visible:chat_id,account_id};
