# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The database of the light edition: its file, its tables, and the few statements SQLite has no words for."""
import json
import logging
import sqlite3
import time
from pathlib import Path

from .. import groups, schema
from ..accounts import Account
from .db import Connection, Pool
from .translate import translate

log = logging.getLogger("lite.store")
VERSION = 7          # of schema.sql: PRAGMA user_version
# what a file of an earlier version needs before schema.sql, which makes only the tables that are missing. A new file gets none of it
CHANGES = {2: """
ALTER TABLE messages ADD COLUMN quote TEXT;
ALTER TABLE messages ADD COLUMN links TEXT NOT NULL DEFAULT '';
ALTER TABLE messages ADD COLUMN reactions TEXT;
ALTER TABLE messages ADD COLUMN edit_hide INTEGER NOT NULL DEFAULT 0;
""", 3: """
ALTER TABLE audit ADD COLUMN kind TEXT;
ALTER TABLE audit ADD COLUMN ref TEXT;
ALTER TABLE audit ADD COLUMN account_id INTEGER;
ALTER TABLE audit ADD COLUMN chat_id INTEGER;
ALTER TABLE audit ADD COLUMN was TEXT;
ALTER TABLE audit ADD COLUMN became TEXT;
ALTER TABLE audit ADD COLUMN made_by TEXT NOT NULL DEFAULT 'agent';
ALTER TABLE audit ADD COLUMN undone_at INTEGER;
ALTER TABLE audit ADD COLUMN undone_by TEXT;
ALTER TABLE audit ADD COLUMN by_collector INTEGER NOT NULL DEFAULT 0;
""", 4: """
DROP TABLE IF EXISTS writable_chats;
""", 7: """
DROP TABLE IF EXISTS recognition;
"""}   # 4: there the owner confirmed each message, and direct_chats asks for a yes of its own. 5 and 6 are but new tables. 7: nothing was ever in it
# chosen_now of schema/account.sql. {at}: where the tables are, for the agent's sql (sql.py), whose guard would take a WITH for a view of its own
_OWN = """(SELECT chat_id AS id FROM {at}chosen_chats UNION SELECT d.id FROM {at}dialogs d
    WHERE EXISTS (SELECT 1 FROM json_each(d.folders) f JOIN {at}chosen_folders c ON lower(c.name) = lower(f.value))) o"""
CHOSEN = f"""SELECT 1 AS acc, o.id FROM {_OWN} UNION
    SELECT 1, CAST(s.value AS INTEGER) FROM {{at}}state s JOIN {_OWN} ON s.key = 'migrated:' || o.id UNION
    SELECT 1, CAST(substr(s.key, 10) AS INTEGER) FROM {{at}}state s JOIN {_OWN} ON s.key LIKE 'migrated:%' AND s.value = CAST(o.id AS TEXT)"""
_AT = "INSERT INTO state (key, value, updated_at) VALUES ($1, $2, now()) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()"


class Newer(RuntimeError):
    """The file was made by a later version of the program."""


# ---------- statements that change data in a WITH: here one after another, in one transaction ----------
async def _beat(con: Connection, alive: str, silence) -> list:
    """Collector.beat()"""
    async with con.transaction():
        silent = await con.fetchval("SELECT updated_at < now() - $1::interval FROM state WHERE key = 'heartbeat'", silence)
        new = None
        if silent:
            new = json.dumps({r[0]: r[1] for r in await con.fetch("SELECT id, synced_msg_id FROM chats WHERE enabled AND synced_msg_id > 0")})
            await con.execute(_AT, "reread", new)
        left = await con.fetchval("SELECT value FROM state WHERE key = 'reread'")
        await con.execute(_AT, "heartbeat", alive)
    return [(new, left)]


async def _retry_failed(con: Connection, days: int) -> str:
    """Collector.cleanup(): once a day the files that failed get another chance."""
    async with con.transaction():
        if await con.fetchval("SELECT 1 FROM state WHERE key = 'media:retried' AND updated_at >= now() - interval '1 day'"):
            return "UPDATE 0"
        await con.execute(_AT, "media:retried", "")
        return await con.execute("UPDATE messages SET media_status = 'pending', media_tries = 0 WHERE media_status = 'failed' "
                                 "AND NOT deleted AND date > now() - make_interval(days => $1)", days)


async def _read_further(con: Connection, was: int) -> list:
    """extend_backfill()"""
    done = await con.execute(
        "UPDATE chats AS c SET backfill_done = false, backfill_low = coalesce((SELECT min(msg_id) FROM messages m "
        "WHERE m.chat_id = c.id AND m.date > now() - make_interval(days => $1)), c.synced_msg_id + 1) "
        "WHERE enabled AND backfill_done AND synced_msg_id IS NOT NULL", was)
    return [(int(done.split()[-1]),)]


async def _evicted(con: Connection, chats: list[int], ids: list[int]) -> str:
    """Collector.keep_budget(): pairs from two lists"""
    await con.executemany("UPDATE messages SET media_status = 'evicted', media_path = NULL WHERE chat_id = $1 AND msg_id = $2 "
                          "AND media_status = 'stored'", zip(chats, ids))
    return f"UPDATE {len(ids)}"


async def _rules_changed(con: Connection) -> str:
    return await con.execute(_AT, "rules_changed", "1")


async def _indexer_alive(con: Connection) -> str:
    return await con.execute(_AT, "indexer:heartbeat", str(int(time.time())))


async def _recognizer_report(con: Connection, report: str) -> str:
    return await con.execute(_AT, "recognizer", report)


SPECIAL = {"WITH was AS (SELECT updated_at": _beat, "WITH due AS (INSERT INTO state": _retry_failed,
           "WITH u AS (UPDATE chats": _read_further, "FROM unnest($1::bigint[], $2::bigint[]) AS o": _evicted,
           "SELECT request_rules_refresh()": _rules_changed, "SELECT indexer_heartbeat()": _indexer_alive,
           "SELECT recognizer_report($1)": _recognizer_report}


def _upgrade(con: sqlite3.Connection) -> int:
    """The version the file had. The version is looked at when nobody else can write: of the copies started at once the first does it."""
    con.execute("BEGIN IMMEDIATE")
    try:
        version = con.execute("PRAGMA user_version").fetchone()[0]
        if version < VERSION:
            script = [sql for v, sql in sorted(CHANGES.items()) if 0 < version < v]
            tables = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8").replace("{chosen_now}", CHOSEN.replace("{at}", ""))
            script.append(schema.placed(tables, lambda q: translate(q).sql))
            statement = ""   # not executescript(): it ends the transaction first
            for line in "\n".join(script).splitlines(keepends=True):
                statement += line
                if sqlite3.complete_statement(statement):
                    con.execute(statement)
                    statement = ""
            if 0 < version < 2:   # once, as in reader/schema.py
                names, members = groups.from_depts(con.execute("SELECT id, dept FROM directory ORDER BY id"))
                con.executemany("INSERT INTO people_groups (key, name) VALUES (?, ?)", names.items())
                con.executemany("INSERT INTO people_group_members (group_id, directory_id) SELECT (SELECT id FROM people_groups WHERE key = ?), ?",
                                members)
            if version:   # the copies of that version have yet to see it and end: owner.older()
                con.execute("INSERT INTO state (key, value) VALUES ('upgraded', ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value, "
                            "updated_at = excluded.updated_at", (str(version),))
            con.execute(f"PRAGMA user_version = {VERSION}")
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    return version


async def open_db(path: str | Path) -> Pool:
    pool = Pool(path)
    for mark, call in SPECIAL.items():
        pool.replace(mark, call)
    try:
        version = await pool.fetchval("PRAGMA user_version")
        if version < VERSION:
            version = max(VERSION, await pool.change(_upgrade))
        if version > VERSION:
            raise Newer(f"{path}: version {version}, this program knows {VERSION}")
    except BaseException:
        await pool.close()
        raise
    return pool


class Pools:
    """accounts.Pools of the light edition: whichever account or user is asked for, it is the only one."""
    ttl = 0

    def __init__(self, pool: Pool) -> None:
        self.pool = pool

    async def get(self, a: Account) -> Pool:
        del a
        return self.pool

    async def user(self, user_id: int) -> Pool:
        del user_id
        return self.pool

    async def all(self) -> list[Account]:
        me = await self.pool.fetchval("SELECT value FROM state WHERE key = 'me'")
        me = json.loads(me) if me else {}
        return [Account(1, 1, me.get("id"), me.get("name") or "account 1")]

    async def close(self) -> None:
        await self.pool.close()
