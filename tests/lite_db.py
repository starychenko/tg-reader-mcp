"""The light edition's database: SQL written for Postgres on a SQLite file (reader/lite/db.py).

    python tests/lite_db.py
"""
import asyncio
import os
import sqlite3
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import asyncpg

from reader import outgoing
from reader.lite.db import Pool
from reader.lite.translate import translate

HOME = Path(tempfile.mkdtemp(prefix="tgr-lite-"))
NOW = datetime.now(timezone.utc)
SCHEMA = """
CREATE TABLE chats (id INTEGER PRIMARY KEY, title TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 0);
CREATE TABLE messages (chat_id INTEGER NOT NULL REFERENCES chats (id), msg_id INTEGER NOT NULL, date INTEGER NOT NULL,
    text TEXT NOT NULL DEFAULT '', folders TEXT, deleted INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (chat_id, msg_id));
CREATE TABLE decisions (id INTEGER PRIMARY KEY, decided_on TEXT NOT NULL, topic TEXT UNIQUE, status TEXT CHECK (status IN ('a', 'b')));
"""


async def pool(name: str) -> Pool:
    p = Pool(HOME / f"{name}.db")
    await p.script(SCHEMA)
    await p.execute("INSERT INTO chats (id, title, enabled) VALUES (1, 'Перший', true), (2, 'Другий', false)")
    return p


async def fails(kind, coro) -> str:
    try:
        await coro
    except kind as e:
        return str(e)
    raise AssertionError(f"{kind.__name__} expected")


async def values() -> None:
    """What goes in comes out as asyncpg gives it: moments with a zone, days, lists, true and false."""
    db = await pool("values")
    await db.execute("INSERT INTO messages (chat_id, msg_id, date, text, folders) VALUES ($1, $2, $3, $4, $5)", 1, 7, NOW, "п'ять", ["Робота", "Дім"])
    r = await db.fetchrow("SELECT * FROM messages WHERE chat_id = $1", 1)
    assert r["date"] == NOW and r["date"].tzinfo is not None and r["folders"] == ["Робота", "Дім"] and r["deleted"] is False, dict(r)
    assert list(r.keys())[:2] == ["chat_id", "msg_id"] and tuple(r)[1] == 7 and r[1] == 7 and "text" in r and len(r) == 6
    assert dict(r)["text"] == "п'ять" and r.get("text") == "п'ять" and r.get("none") is None
    a, b = await db.fetchrow("SELECT chat_id, msg_id FROM messages")
    assert (a, b) == (1, 7) and dict(await db.fetch("SELECT id, title FROM chats")) == {1: "Перший", 2: "Другий"}
    assert await db.fetchval("SELECT max(date) FROM messages") == NOW   # an expression has no declared type
    assert await db.fetchval("SELECT title FROM chats WHERE id = 9") is None and await db.fetchrow("SELECT 1 FROM chats WHERE id = 9") is None
    await db.execute("INSERT INTO decisions (decided_on, topic) VALUES ($1, 'x')", date(2026, 12, 25))
    assert await db.fetchval("SELECT decided_on FROM decisions") == date(2026, 12, 25)
    assert await db.fetchval("SELECT id FROM chats WHERE id = ANY($1::bigint[])", [2, 5]) == 2
    folder = "SELECT count(*) FROM messages d WHERE EXISTS (SELECT 1 FROM unnest(d.folders) AS f(value) WHERE lower(f.value) = ANY($1))"
    assert [await db.fetchval(folder, [name]) for name in ("дім", "сад")] == [1, 0]
    three = "SELECT a, b, c FROM unnest($1::bigint[], $2::bigint[], $3::int[]) AS p (a, b, c) ORDER BY a"
    assert [tuple(r) for r in await db.fetch(three, [1, 2], [5, 6], [7, 8])] == [(1, 5, 7), (2, 6, 8)] and not await db.fetch(three, [], [], [])
    assert await db.fetchval("SELECT count(*) FROM chats WHERE NOT id = ANY($1::bigint[])", []) == 2
    await db.close()


async def statuses() -> None:
    db = await pool("statuses")
    assert await db.execute("UPDATE chats SET enabled = true") == "UPDATE 2"
    assert await db.execute("DELETE FROM chats WHERE id = $1", 5) == "DELETE 0"
    assert await db.execute("INSERT INTO chats (id) VALUES (5)") == "INSERT 0 1"
    assert await db.fetchval("UPDATE chats SET title = 'я' WHERE id = 5 RETURNING title") == "я"
    assert await db.fetchval("SELECT title FROM chats WHERE id = 5") == "я"   # a change through fetch is kept
    await db.executemany("INSERT INTO chats (id, title) VALUES ($1, $2) ON CONFLICT (id) DO UPDATE SET title = EXCLUDED.title",
                         [(5, "а"), (6, "б")])
    assert [r[0] for r in await db.fetch("SELECT title FROM chats WHERE id > 4 ORDER BY id")] == ["а", "б"]
    await db.close()


async def errors() -> None:
    """The kinds the callers tell apart."""
    db = await pool("errors")
    await fails(asyncpg.UniqueViolationError, db.execute("INSERT INTO chats (id) VALUES (1)"))
    await fails(asyncpg.ForeignKeyViolationError, db.execute("INSERT INTO messages (chat_id, msg_id, date) VALUES (77, 1, now())"))
    await fails(asyncpg.CheckViolationError, db.execute("INSERT INTO decisions (decided_on, status) VALUES ('2026-01-01', 'c')"))
    await fails(asyncpg.DataError, db.fetch("SELECT 1 FROM chats WHERE id = $1", 10 ** 30))
    await fails(asyncpg.PostgresError, db.fetch("SELECT nothing FROM nowhere"))
    await db.close()
    await fails(asyncpg.InterfaceError, db.fetch("SELECT 1"))


async def transactions() -> None:
    db = await pool("transactions")

    async def broken() -> None:
        async with db.acquire() as con, con.transaction():
            await con.execute("DELETE FROM chats")
            raise RuntimeError("stop")
    await fails(RuntimeError, broken())
    assert await db.fetchval("SELECT count(*) FROM chats") == 2
    seen = []

    async def change() -> None:
        async with db.acquire() as con, con.transaction():
            await con.execute("UPDATE chats SET title = 'нове' WHERE id = 1")
            await asyncio.sleep(0.05)
            await con.execute("UPDATE chats SET title = 'нове' WHERE id = 2")

    async def look() -> None:
        await asyncio.sleep(0.02)
        seen.append([r[0] for r in await db.fetch("SELECT title FROM chats ORDER BY id")])

    async def other() -> None:
        await asyncio.sleep(0.02)
        await db.execute("UPDATE chats SET title = title || '!'")
    await asyncio.gather(change(), look(), other())
    assert seen == [["Перший", "Другий"]], seen   # half of a change is seen by nobody, and nobody waits to read
    assert [r[0] for r in await db.fetch("SELECT title FROM chats ORDER BY id")] == ["нове!", "нове!"]
    # an error of one statement caught inside: Postgres would refuse what follows, here it may go on, but whole or not at all
    async with db.acquire() as con, con.transaction():
        await con.execute("UPDATE chats SET title = 'x' WHERE id = 1")
    assert await db.fetchval("SELECT title FROM chats WHERE id = 1") == "x"
    await db.close()


async def cancelled() -> None:
    """A caller that gives up takes neither the connection nor half of a change with it."""
    db = await pool("cancelled")
    slow = "WITH RECURSIVE n (i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 500000000) SELECT count(*) FROM n"
    t = time.monotonic()
    for run in (db.fetchval(slow), db.execute("UPDATE chats SET title = (" + slow + ")")):
        await fails(TimeoutError, asyncio.wait_for(run, 0.2))
    assert time.monotonic() - t < 3, time.monotonic() - t

    async def half() -> None:
        async with db.acquire() as con, con.transaction():
            await con.execute("DELETE FROM chats")
            await asyncio.sleep(5)
    await fails(TimeoutError, asyncio.wait_for(half(), 0.1))
    assert await db.fetchval("SELECT count(*) FROM chats") == 2
    await db.execute("UPDATE chats SET enabled = true")
    # one that gives up at every step of the way: right when BEGIN has been done, too
    async def change() -> None:
        async with db.acquire() as con, con.transaction():
            await con.execute("UPDATE chats SET enabled = true")
            async with con.transaction():
                await con.execute("UPDATE chats SET enabled = true")
    for steps in range(12):
        task = asyncio.ensure_future(change())
        for _ in range(steps):
            await asyncio.sleep(0)
        time.sleep(0.02)   # the thread is through with the statement, and nobody here has heard of it yet
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await change()
    # one that gives up while it waits for its turn
    async with db.acquire():
        await fails(TimeoutError, asyncio.wait_for(db.execute("DELETE FROM chats"), 0.05))
    assert await db.fetchval("SELECT count(*) FROM chats") == 2
    await db.close()


async def deleted() -> None:
    """What is deleted is not left in the free pages of the file."""
    db = await pool("deleted")
    await db.executemany("INSERT INTO messages (chat_id, msg_id, date, text) VALUES (1, $1, now(), $2)", [(i, f"nobodyseesthis {i} " * 20) for i in range(300)])
    await db.execute("DELETE FROM messages")
    await db.close()
    assert b"nobodyseesthis" not in (HOME / "deleted.db").read_bytes()


async def processes() -> None:
    """Several windows of a client are several processes on one file: they write in turn, none fails."""
    db = await pool("processes")
    code = ("import asyncio, sys\nfrom reader.lite.db import Pool\nasync def go():\n p = Pool(sys.argv[1])\n for i in range(60):\n"
            "  async with p.acquire() as c, c.transaction():\n   n = await c.fetchval('SELECT count(*) FROM messages')\n"
            "   await c.execute('INSERT INTO messages (chat_id, msg_id, date) VALUES (1, $1, now())', n + 1)\n await p.close()\nasyncio.run(go())")
    ps = [await asyncio.create_subprocess_exec(sys.executable, "-c", code, str(HOME / "processes.db"),
                                               env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parent.parent)}) for _ in range(3)]
    assert [await p.wait() for p in ps] == [0, 0, 0]
    assert await db.fetchval("SELECT count(*) FROM messages") == 180
    await db.close()


async def first_start() -> None:
    """Two windows opened at once on a new computer: each makes the database, or finds it made."""
    from reader.lite import store
    path = HOME / "first.db"
    other = sqlite3.connect(path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    other.execute("CREATE TABLE begun (x)")
    opening = asyncio.gather(*(store.open_db(path) for _ in range(4)))
    await asyncio.sleep(0.5)
    other.execute("COMMIT")
    other.close()
    for db in await opening:
        assert await db.fetchval("PRAGMA journal_mode") == "wal" and await db.fetchval("SELECT count(*) FROM messages") == 0
        await db.close()


async def upgraded() -> None:
    """A file of the first version is given what the new one has, once, whoever comes first; what is in it stays."""
    from reader import schema
    from reader.lite import store
    old, new = HOME / "old.db", HOME / "new.db"
    made = sqlite3.connect(old)
    made.executescript(Path(__file__).with_name("fixtures").joinpath("lite_v1.sql").read_text(encoding="utf-8").replace("{service}", schema.SERVICE))
    made.executescript("INSERT INTO chats (id, title, enabled) VALUES (1, 'a', 1); INSERT INTO messages (chat_id, msg_id, date, text) "
                       "VALUES (1, 5, 1700000000000000, 'kept'); CREATE TABLE writable_chats (chat_id INTEGER PRIMARY KEY); INSERT INTO writable_chats VALUES (1); PRAGMA user_version = 1;")
    made.executemany("INSERT INTO directory (name, dept) VALUES (?, ?)", [(f"n{i}", d) for i, d in enumerate(("Закупівлі", "ЗАКУПІВЛІ / Їжа", "Їжа/Напої", "", " / "))])
    made.commit()
    made.close()
    dbs = await asyncio.gather(*(store.open_db(old) for _ in range(4)), store.open_db(new))
    shape = "SELECT m.name AS t, p.name AS c, p.type, p.\"notnull\", p.dflt_value, p.pk FROM sqlite_master m, pragma_table_info(m.name) p ORDER BY 1, 2"
    was, now = [[tuple(r) for r in await db.fetch(shape)] for db in (dbs[0], dbs[-1])]
    assert was == now, set(was) ^ set(now)
    assert await dbs[0].fetchval("SELECT text FROM messages WHERE msg_id = 5") == "kept"
    assert await dbs[0].fetchval("PRAGMA user_version") == store.VERSION
    # when it was: the copies of that version take a moment to end (owner.older). A new file has none to wait for
    upgraded_at = "SELECT value FROM state WHERE key = 'upgraded' AND updated_at > now() - interval '1 minute'"
    assert (await dbs[0].fetchval(upgraded_at), await dbs[-1].fetchval(upgraded_at)) == ("1", None)
    # a chat where the owner confirmed each message is not one where agents write at once
    assert await dbs[0].fetchval("SELECT count(*) FROM direct_chats") == 0 == await dbs[0].fetchval("SELECT count(*) FROM sqlite_schema WHERE name = 'writable_chats'")
    # the one department of a person became groups, whole but for " / "; that happens once: the next start brings nothing back
    groups = "SELECT groups FROM v_directory ORDER BY id"
    assert [r[0] for r in await dbs[0].fetch(groups)] == [["Закупівлі"], ["Закупівлі", "Їжа"], ["Їжа/Напої"], [], []], await dbs[0].fetch(groups)
    assert await dbs[0].fetchval("SELECT dept FROM directory WHERE id = 2") == "ЗАКУПІВЛІ / Їжа" and not await dbs[-1].fetch("SELECT * FROM people_groups")
    await dbs[0].execute("DELETE FROM people_group_members WHERE directory_id = 1")
    await dbs[0].execute("DELETE FROM people_groups WHERE name = 'Їжа'")
    for db in dbs:
        await db.close()
    again = await store.open_db(old)
    assert [r[0] for r in await again.fetch(groups)] == [[], ["Закупівлі"], ["Їжа/Напої"], [], []]
    try:
        await again.execute("INSERT INTO people_groups (name, key) VALUES ('закупівлі', 'закупівлі')")
        raise AssertionError("two groups of one name")
    except asyncpg.UniqueViolationError:
        pass
    await again.close()
    # version 4 knew only of closed chats, so all the others stay open until the owner chooses, and of recognition only an empty table under its name
    old = HOME / "v4.db"
    made = sqlite3.connect(old)
    made.executescript(Path(__file__).with_name("fixtures").joinpath("lite_v1.sql").read_text(encoding="utf-8").replace("{service}", schema.SERVICE)
                       + "".join(sql for v, sql in sorted(store.CHANGES.items()) if v <= 4)
                       + "INSERT INTO chats (id, title, enabled) VALUES (1, 'a', 1), (2, 'b', 1); INSERT INTO closed_chats (chat_id) VALUES (2); "
                       "INSERT INTO messages (chat_id, msg_id, date, text) VALUES (1, 5, 1700000000000000, 'kept'); PRAGMA user_version = 4;")
    made.close()
    four = await store.open_db(old)
    assert await four.fetchval("PRAGMA user_version") == store.VERSION and await four.fetchval("SELECT text FROM messages") == "kept"
    assert not await four.fetchval("SELECT count(*) FROM chosen_only") and [r["id"] for r in await four.fetch("SELECT id FROM open_chats")] == [1]
    await four.execute("INSERT INTO chosen_only DEFAULT VALUES")
    assert not await four.fetch("SELECT id FROM open_chats")
    await four.execute("INSERT INTO recognition (chat_id, msg_id, status, model) VALUES (1, 5, 'done', 'x')")
    await four.execute("SELECT recognizer_report($1)", "{}")
    assert (await four.fetchrow("SELECT tries, at FROM recognition"))["at"].tzinfo and await four.fetchval("SELECT value FROM state WHERE key = 'recognizer'") == "{}"
    file = await outgoing.keep(four, b"\x00\xff1")   # nor did it send files
    assert await outgoing.take(four, file) == b"\x00\xff1" and [r["id"] for r in await four.fetch("SELECT id FROM chats ORDER BY id")] == [1, 2]
    await four.execute("DELETE FROM messages")
    assert await four.fetchval("SELECT count(*) FROM recognition") == 0
    await four.close()
    # any program that knows SQLite reads the file: no index in it needs a function of ours
    plain = sqlite3.connect(HOME / "old.db")
    assert plain.execute("SELECT count(*) FROM people_groups WHERE key = 'закупівлі'").fetchone() == (1,)
    plain.execute("INSERT INTO people_groups (name, key) VALUES ('x', 'x')")
    plain.close()


async def text() -> None:
    """Letters of any alphabet: lower(), ILIKE, regular expressions."""
    db = await pool("text")
    for query, want in (("SELECT lower('ЇЖАК Straße')", "їжак straße"), ("SELECT 'Їжак' ILIKE 'їЖ%'", 1), ("SELECT 'a%b' ILIKE '%\\%%'", 1),
                        ("SELECT 'ab' ILIKE '%\\%%'", 0), ("SELECT 'a\nb' ILIKE 'a%b'", 1), ("SELECT 'аб' ILIKE '_'", 0),
                        ("SELECT lower('Подарунки') ~ 'подарун'", 1), ("SELECT 'x' ~ NULL", None), ("SELECT NULL ILIKE 'a'", None),
                        ("SELECT translate('a|b' || E'\\n', E'|\\n', '/ ')", "a/b "), ("SELECT concat_ws(' ', 'a', NULL, 'b')", "a b"),
                        ("SELECT strpos('abc', 'c')", 3), ("SELECT starts_with('abc', 'ab')", 1),
                        ("SELECT 'it''s $1 now() ::text' || ''", "it's $1 now() ::text")):
        assert await db.fetchval(query) == want, (query, await db.fetchval(query))
    await db.close()


async def held_in_json() -> None:
    """jsonb @> ANY(jsonb[]): one of the patterns is a part of the value."""
    db = await pool("json")
    await db.execute("CREATE TABLE told (id INTEGER PRIMARY KEY, reactions TEXT)")
    mine, by, both = '[{"mine": true}]', '[{"by": [{"id": 222}]}]', "SELECT id FROM told t WHERE t.reactions @> ANY($1::jsonb[]) ORDER BY id"
    await db.executemany("INSERT INTO told (id, reactions) VALUES ($1, $2)", [
        (1, '[{"emoji": "a", "count": 1}, {"emoji": "b", "count": 2, "mine": true}]'), (2, '[{"emoji": "a", "by": [{"id": 5, "name": "\\"mine\\": true"}, {"id": 222}]}]'),
        (3, '[{"emoji": "a", "by": [{"id": 2220, "name": "222"}]}]'), (4, None), (5, "[]")])
    for patterns, want in (([mine], [1]), ([by], [2]), ([mine, by], [1, 2]), ([], []), (["[]"], [1, 2, 3, 5])):
        assert [r["id"] for r in await db.fetch(both, patterns)] == want, patterns
    assert [r["id"] for r in await db.fetch("SELECT id FROM told t WHERE (t.reactions @> ANY($1::jsonb[])) IS NOT TRUE ORDER BY id", [mine])] == [2, 3, 4, 5]
    await db.close()


async def times() -> None:
    db = await pool("times")
    for i, days in enumerate((0, 10, 40)):
        await db.execute("INSERT INTO messages (chat_id, msg_id, date) VALUES (1, $1, $2)", i, NOW - timedelta(days=days, minutes=1))
    n = "SELECT count(*) FROM messages WHERE "
    assert await db.fetchval(n + "date > now() - interval '15 minutes'") == 1
    assert await db.fetchval(n + "date > now() - make_interval(days => $1)", 30) == 2
    assert await db.fetchval(n + "date < now() - $1::interval", timedelta(days=5)) == 2
    assert await db.fetchval(n + "($1::timestamptz IS NULL OR date >= $1)", None) == 3
    assert await db.fetchval(n + "($1::timestamptz IS NULL OR date >= $1)", NOW - timedelta(days=11)) == 2
    assert await db.fetchval(n + "(date, chat_id, msg_id) < ($1, $2, $3)", NOW - timedelta(days=10, minutes=1), 1, 1) == 1
    local = NOW.astimezone(timezone(timedelta(hours=5)))   # the same moment, whatever its offset
    assert await db.fetchval(n + "date < $1", local) == 3
    await db.close()


async def not_a_mistake_of_the_query() -> None:
    """A file that is busy or a disk that is full is told apart: no chat is to blame for it (collect.away)."""
    db = await pool("away")
    await db.execute("CREATE TABLE big (x)")
    await db._writer.run(lambda con: con.execute("PRAGMA max_page_count = 100"))
    try:
        for _ in range(50):
            await db.execute("INSERT INTO big VALUES ($1)", "x" * 100_000)
        raise AssertionError("the disk was never full")
    except asyncpg.CannotConnectNowError as e:
        assert "full" in str(e)
    other = sqlite3.connect(db.path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    await db._writer.run(lambda con: con.execute("PRAGMA busy_timeout = 50"))
    try:
        await db.execute("DELETE FROM big")
        raise AssertionError("two write at once")
    except asyncpg.CannotConnectNowError as e:
        assert "locked" in str(e)
    other.close()
    # Postgres takes no NUL in a text, and what hides secrets in the answers counts on it
    assert await db.fetchval("SELECT $1", "a\0b") == "ab"
    # ... but these six characters are a text like any other: code and regular expressions have them
    for cells in (['{"\\u0000*\\u0000name": 1}', "a\0b"], ["[\\u0000-\\u001f]", None], ["\\\\u0000"]):
        assert await db.fetchval("SELECT $1 AS cells", cells) == [c and c.replace("\0", "") for c in cells], cells
    await db.close()


def translation() -> None:
    """What is inside quotes and comments is not SQL."""
    for pg, lite in (("SELECT '$1' -- now()\n, $1", "SELECT '$1' \n, ?1"),
                     ("DELETE FROM a f USING b m WHERE m.id = f.id", "DELETE FROM a AS f WHERE EXISTS (SELECT 1 FROM b m WHERE m.id = f.id)"),
                     ("SELECT 1 FROM t FOR NO KEY UPDATE", "SELECT 1 FROM t"), ("SELECT a.b::text = $1", "SELECT CAST(a.b AS TEXT) = ?1")):
        assert " ".join(translate(pg).sql.split()) == " ".join(lite.split()), translate(pg).sql


async def main() -> None:
    translation()
    for check in (values, statuses, errors, transactions, cancelled, deleted, processes, first_start, upgraded, text, held_in_json, times, not_a_mistake_of_the_query):
        await check()
        print(f"{check.__name__}: ok")
    assert sqlite3.sqlite_version_info >= (3, 40), sqlite3.sqlite_version


asyncio.run(main())
