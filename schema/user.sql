-- Data of one user, whatever accounts he reads: schema u_<id>. Applied on every start by reader/schema.py with
-- search_path = u_<id>, public, so the names below land in {usr}; {usr} is replaced with the schema name.

-- who is who: roles for agents and the urgent-alert list (alert = any message from them to the owner is urgent)
CREATE TABLE IF NOT EXISTS directory (
    id         serial PRIMARY KEY,
    person_id  bigint,                       -- Telegram id when known (or found through people.username)
    username   text,                         -- without @
    name       text NOT NULL,
    role       text NOT NULL DEFAULT '',
    dept       text NOT NULL DEFAULT '',     -- before people_groups: neither read nor written, there for a return to that version
    team       boolean NOT NULL DEFAULT false,   -- the owner's own team
    alert      boolean NOT NULL DEFAULT false,
    note       text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS directory_username ON directory (lower(username)) WHERE username IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS directory_person ON directory (person_id) WHERE person_id IS NOT NULL;
-- groups of these people (not chats); a person may be in several. Made here for the first time, they are filled from
-- directory.dept (reader/schema.py). key: the name in lower case, written by reader/groups.py, the same in both editions
CREATE TABLE IF NOT EXISTS people_groups (
    id         serial PRIMARY KEY,
    name       text NOT NULL,
    key        text NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS people_group_members (
    group_id     int NOT NULL REFERENCES people_groups (id) ON DELETE CASCADE,
    directory_id int NOT NULL REFERENCES directory (id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, directory_id)
);
CREATE INDEX IF NOT EXISTS people_group_members_person ON people_group_members (directory_id);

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
ALTER TABLE decisions ADD COLUMN IF NOT EXISTS account_id int;   -- whose chat_id and msg_id; NULL: made before accounts

-- chats the owner closed to the agent: not saved, not read live, not listed. One list for all his accounts: a group is the
-- same group in each of them. Only the panel writes it. title: for the panel, when no list of chats has it any more
CREATE TABLE IF NOT EXISTS closed_chats (
    chat_id   bigint PRIMARY KEY,
    title     text NOT NULL DEFAULT '',
    closed_at timestamptz NOT NULL DEFAULT now()
);
-- a row: agents see only the chats the owner has chosen (chosen_chats, chosen_folders of every account), none: all but the
-- closed ones. The user's, not the account's: an account he connects later is hidden until he chooses in it too
CREATE TABLE IF NOT EXISTS chosen_only (one boolean PRIMARY KEY DEFAULT true CHECK (one));

-- what the agent changed in the trusted data (people, chats saved, decisions): the notifier tells the owner,
-- so a change made on the word of a chat message never goes unseen
CREATE TABLE IF NOT EXISTS audit (
    id      bigserial PRIMARY KEY,
    at      timestamptz NOT NULL DEFAULT now(),
    text    text NOT NULL,
    sent_at timestamptz
);
DO $$ BEGIN   -- once: what was written before there was a column for it says in words that it was the owner
    IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = '{usr}' AND table_name = 'audit' AND column_name = 'made_by') THEN
        ALTER TABLE audit ADD COLUMN made_by text NOT NULL DEFAULT 'agent';   -- agent | owner
        UPDATE audit SET made_by = 'owner' WHERE text LIKE 'адмінка, %';
    END IF;
END $$;
-- the journal (reader/journal.py): what it was and what it became, JSON, to put it back. kind NULL: only told, from before the
-- journal or of what cannot be put back. account_id: whose tables hold the thing; chat_id: the chat it tells of.
-- by_collector: of what was changed in Telegram (kind telegram) only such an entry is put back there. No other role can write that
ALTER TABLE audit ADD COLUMN IF NOT EXISTS kind text, ADD COLUMN IF NOT EXISTS ref text, ADD COLUMN IF NOT EXISTS account_id int,
    ADD COLUMN IF NOT EXISTS chat_id bigint, ADD COLUMN IF NOT EXISTS was text, ADD COLUMN IF NOT EXISTS became text,
    ADD COLUMN IF NOT EXISTS by_collector boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS undone_at timestamptz, ADD COLUMN IF NOT EXISTS undone_by text;
-- and nobody else marks it as undone, whatever the grants below say: by that mark it is known what agents have scheduled and is still to be
-- sent (reader/ahead.py). Whoever has taken over the server of the tools would hide it from the owner, and it would go
CREATE OR REPLACE FUNCTION not_the_collector() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
    RAISE insufficient_privilege USING MESSAGE = 'only the collector undoes what was done in Telegram';
END $$;
CREATE OR REPLACE TRIGGER audit_of_collector BEFORE UPDATE ON audit FOR EACH ROW
    WHEN (OLD.by_collector AND current_user IN ('mcp_app', 'admin_app')) EXECUTE FUNCTION not_the_collector();

-- what an agent asks and only the owner may allow (reader/confirm.py). It can put a request here and never answer one: the panel
-- and the bot do. payload: what is to be done, JSON; the words the owner reads before he says yes are made of it, wherever he reads
-- them, and are not kept: they could say one thing and the payload another. An undo is never asked for, it is the owner's own click
CREATE TABLE IF NOT EXISTS requests (
    id         bigserial PRIMARY KEY,
    at         timestamptz NOT NULL DEFAULT now(),
    account_id int NOT NULL,
    kind       text NOT NULL CHECK (kind IN ('send', 'edit', 'delete', 'react', 'forward', 'purge', 'setting', 'undo')),
    payload    text NOT NULL CHECK (length(payload) <= 20000),
    chat_id    bigint,                            -- the chat it is about: hidden from the agent once that chat is closed
    from_chat  bigint,                            -- the same of the chat a message is forwarded from
    status     text NOT NULL DEFAULT 'waiting' CHECK (status IN ('waiting', 'approved', 'declined', 'expired', 'done', 'failed')),
    decided_at timestamptz,
    decided_by text,                              -- panel | bot | terminal | client
    done_at    timestamptz,
    tried_at   timestamptz,                       -- begun in Telegram: from then on it may be done, whatever was heard of it
    result     text NOT NULL DEFAULT '',          -- why it failed, or what came of it
    told_at    timestamptz,                       -- the bot has written to the owner
    bot_msg_id bigint,
    CHECK (kind <> 'undo' OR status <> 'waiting')
);
CREATE INDEX IF NOT EXISTS requests_open ON requests (at) WHERE status IN ('waiting', 'approved');
CREATE UNIQUE INDEX IF NOT EXISTS requests_same ON requests (account_id, kind, md5(payload)) WHERE status = 'waiting';   -- asked again: the same one

-- files agents are about to send (reader/outgoing.py): the server of the tools has no disk and no Telegram, the collector has both. A
-- request names one by its hash, so the owner agrees to these very bytes. looks, head: what the bytes are and their first words, for him.
-- Left out of the daily dumps (docker-compose.yml): a row lives as long as its request, or an hour
CREATE TABLE IF NOT EXISTS outgoing (
    sha256 text PRIMARY KEY,
    at     timestamptz NOT NULL DEFAULT now(),
    size   int NOT NULL,
    looks  text NOT NULL,
    head   text NOT NULL,
    data   bytea NOT NULL CHECK (octet_length(data) = size AND size BETWEEN 1 AND 10485760)
);
-- for the panel: the file of a request that still waits for the owner, and no other
CREATE OR REPLACE FUNCTION waiting_file(request bigint) RETURNS bytea LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = {usr}, pg_temp AS $$
    SELECT o.data FROM requests r JOIN outgoing o ON o.sha256 = r.payload::json ->> 'sha256'
    WHERE r.id = request AND r.kind = 'send' AND r.status = 'waiting' AND r.at > now() - interval '24 hours'
$$;
REVOKE ALL ON FUNCTION waiting_file(bigint) FROM PUBLIC;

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

-- settings of the panel for the user's own groups (reader/settings.py): a row wins over .env; value is JSON
CREATE TABLE IF NOT EXISTS user_settings (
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
-- what was spent, apart from the messages: deleting a chat does not make room under the month's limit
CREATE TABLE IF NOT EXISTS recognition_usage (
    month   date NOT NULL,                        -- first day, in TZ_NAME
    kind    text NOT NULL,                        -- voice | photo
    model   text NOT NULL,
    n       int NOT NULL DEFAULT 0,
    seconds double precision NOT NULL DEFAULT 0,
    usd     double precision NOT NULL DEFAULT 0,
    PRIMARY KEY (month, kind, model)
);

-- grants: the roles are created in core.sql
REVOKE ALL ON SCHEMA {usr} FROM PUBLIC;

-- agent_ro: views only, no table; those of this schema are made and granted by reader/schema.py (apply_user_views)
REVOKE ALL ON ALL TABLES IN SCHEMA {usr} FROM agent_ro;
GRANT USAGE ON SCHEMA {usr} TO agent_ro;

-- mcp_app
GRANT USAGE ON SCHEMA {usr} TO mcp_app;
GRANT SELECT, INSERT, UPDATE ON directory, decisions TO mcp_app;
GRANT DELETE ON directory TO mcp_app;   -- to undo an addition
GRANT USAGE ON SEQUENCE directory_id_seq, decisions_id_seq TO mcp_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON people_groups TO mcp_app, admin_app;
GRANT SELECT, INSERT, DELETE ON people_group_members TO mcp_app, admin_app;
GRANT USAGE ON SEQUENCE people_groups_id_seq TO mcp_app, admin_app;
REVOKE ALL ON audit FROM mcp_app;
GRANT SELECT, INSERT (text, kind, ref, account_id, chat_id, was, became), UPDATE (undone_at, undone_by) ON audit TO mcp_app;   -- never as the owner, nor as told
GRANT USAGE ON SEQUENCE audit_id_seq TO mcp_app;
GRANT INSERT ON tool_calls TO mcp_app;
GRANT USAGE ON SEQUENCE tool_calls_id_seq TO mcp_app;
GRANT SELECT, INSERT (account_id, kind, payload, chat_id, from_chat) ON requests TO mcp_app;   -- it cannot say yes to itself
GRANT USAGE ON SEQUENCE requests_id_seq TO mcp_app;
REVOKE ALL ON outgoing FROM mcp_app;
GRANT SELECT (sha256, at, size, looks, head), INSERT (sha256, size, looks, head, data), UPDATE (at), DELETE ON outgoing TO mcp_app;   -- it cannot read a file nor put another in its place
GRANT SELECT, INSERT, UPDATE, DELETE ON user_settings TO mcp_app;   -- which of them wait for the owner: settings.needs_owner()
GRANT SELECT (name, status) ON secrets TO mcp_app;
GRANT SELECT ON recognition_usage TO mcp_app;
GRANT SELECT (chat_id), INSERT (chat_id, title) ON closed_chats TO mcp_app;   -- it may close a chat and never open one
GRANT SELECT ON chosen_only TO mcp_app;

-- indexer_app: nothing here (USAGE as on public before: a denied table reads "permission denied", not "missing")
GRANT USAGE ON SCHEMA {usr} TO indexer_app;

-- admin_app
GRANT USAGE ON SCHEMA {usr} TO admin_app;
REVOKE ALL ON audit FROM admin_app;
GRANT SELECT, INSERT (text, sent_at, kind, ref, account_id, chat_id, was, became, made_by), UPDATE (undone_at, undone_by) ON audit
    TO admin_app;   -- sent_at: the owner's own clicks need no alert to the owner
GRANT USAGE ON SEQUENCE audit_id_seq TO admin_app;
GRANT SELECT (id, person_id, username, name, role, team, alert, note), INSERT, UPDATE, DELETE ON directory TO admin_app;   -- DELETE: to undo an addition
GRANT SELECT, UPDATE ON decisions TO admin_app;
GRANT SELECT, INSERT, UPDATE (status, decided_at, decided_by, done_at, result) ON requests TO admin_app;   -- INSERT: what he undoes in Telegram
GRANT USAGE ON SEQUENCE requests_id_seq TO admin_app;
REVOKE ALL ON outgoing FROM admin_app;
GRANT SELECT (sha256), UPDATE (at), DELETE ON outgoing TO admin_app;   -- UPDATE: to lock the row before it goes
GRANT EXECUTE ON FUNCTION waiting_file(bigint) TO admin_app;
GRANT USAGE ON SEQUENCE directory_id_seq TO admin_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON user_settings TO admin_app;
REVOKE ALL ON secrets FROM admin_app;
GRANT SELECT (name, hint, status, checked_at, updated_at), INSERT (name, value, hint), DELETE ON secrets TO admin_app;
GRANT SELECT ON recognition_usage TO admin_app;
GRANT SELECT, INSERT, DELETE ON closed_chats, chosen_only TO admin_app;

-- recognizer_app
GRANT USAGE ON SCHEMA {usr} TO recognizer_app;
GRANT SELECT ON user_settings TO recognizer_app;
GRANT SELECT, UPDATE (status, checked_at) ON secrets TO recognizer_app;
GRANT SELECT, INSERT, UPDATE ON recognition_usage TO recognizer_app;
GRANT SELECT (chat_id) ON closed_chats TO recognizer_app;   -- nothing of them is sent anywhere
