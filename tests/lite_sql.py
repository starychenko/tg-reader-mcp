"""The agent's sql in the light edition: SQLite has no roles, so what it may read is kept by reader/lite/sql.py.

    python tests/lite_sql.py
"""
import asyncio
import os
import re
import sys
import tempfile
import time
import tracemalloc
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.update({"TGR_LITE": "1", "TZ_NAME": "Europe/Kyiv", "AGENT_LANG": "en"})

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from reader.lite import sql, store  # noqa: E402
from reader.lite.functions import like  # noqa: E402

HOME = Path(tempfile.mkdtemp(prefix="tgr-lite-sql-"))
SECRET = "nobody-may-read-this"
AT = datetime(2026, 12, 20, 22, 30, tzinfo=timezone.utc)   # the 21st in Kyiv


async def seed(path: Path):
    db = await store.open_db(path)
    for i, title, on in ((1, "Open", True), (2, SECRET, True), (3, SECRET, False), (777000, SECRET, True)):
        await db.execute("INSERT INTO chats (id, title, kind, enabled) VALUES ($1, $2, 'user', $3)", i, title, on)
        await db.execute("INSERT INTO dialogs (id, title, kind, folders, last_date) VALUES ($1, $2, 'user', $3, $4)", i, title, ["Work"], AT)
        text = "Ціна 1 234,50" if i == 1 else SECRET
        await db.execute("INSERT INTO messages (chat_id, msg_id, date, text, sender_id, sender_name) VALUES ($1, 5, $2, $3, 9, 'Їжак')", i, AT, text)
        await db.execute("INSERT INTO doc_files (chat_id, msg_id, source, name, kind, sheets, rows) VALUES ($1, 5, 's', $2, 'csv', $3, 2)", i, text,
                         '[{"name": "Лист", "header_row": 1, "header": ["Місто", "Сума"], "rows": 2}]')
        for n, cells in ((1, ["Місто", "Сума"]), (2, [text, "1 234,50", "17.12.2026"])):
            await db.execute("INSERT INTO doc_rows (chat_id, msg_id, sheet, row_num, cells, line) VALUES ($1, 5, 0, $2, $3, $4)", i, n, cells, " | ".join(cells))
        await db.execute("INSERT INTO decisions (decided_on, topic, text, chat_id) VALUES ('2026-12-01', 't', $1, $2)", text, i)
    await db.execute("INSERT INTO messages (chat_id, msg_id, date, text, deleted) VALUES (1, 6, $1, $2, true)", AT, SECRET)
    await db.execute("UPDATE messages SET recognized = CASE WHEN chat_id = 1 AND NOT deleted THEN 'слова з голосового' ELSE $1 END", SECRET)
    await db.execute("INSERT INTO secrets (name, value, hint) VALUES ('groq', $1, 'read')", SECRET)
    await db.execute("INSERT INTO recognition_usage (month, kind, model, n) VALUES ('2026-12-01', 'voice', $1, 1)", SECRET)
    await db.execute("INSERT INTO user_settings (key, value) VALUES ('stt_on', $1)", SECRET)
    await db.execute("UPDATE messages SET edited_at = $1, edit_hide = true, quote = 'хто за?', links = 'https://example.com тут', "
                     "reactions = '[{\"emoji\": \"+\", \"count\": 2}]' WHERE msg_id = 5", AT)
    await db.execute("INSERT INTO closed_chats (chat_id, title) VALUES (2, $1)", SECRET)
    await db.execute("INSERT INTO directory (username, name) VALUES ('ann', 'Ann')")
    await db.execute("INSERT INTO people_groups (name, key) VALUES ('Їжа', 'їжа'), ('Apple', 'apple'), ('Nobody', 'nobody')")
    await db.execute("INSERT INTO people_group_members (group_id, directory_id) VALUES (1, 1), (2, 1)")
    await db.execute("INSERT INTO people (id, name, username) VALUES (9, 'Їжак', 'Ann')")
    await db.execute("INSERT INTO state (key, value) VALUES ('session', $1)", SECRET)
    return db


async def run(path: Path, query: str) -> list[list]:
    """As text: what the agent gets."""
    rows, _ = await sql.run(path, query)
    return [[v for _, v, _ in r] for r in rows]


async def refused(path: Path, query: str) -> str:
    try:
        rows = await run(path, query)
    except sql.Refused as e:
        assert SECRET not in str(e), e
        return str(e)
    raise AssertionError(f"must be refused: {query} -> {rows}")


async def answers(path: Path) -> None:
    for query, want in (
            ("SELECT chat, date, text FROM v_messages", [["Open", "2026-12-21 00:30:00", "Ціна 1 234,50"]]),
            ("select count(*) from V_MESSAGES;", [["1"]]),
            ("SELECT date(date), strftime('%H', date) FROM v_messages", [["2026-12-21", "00"]]),
            ("SELECT edited_at, links, quote, r.value ->> 'emoji', r.value ->> 'count' FROM v_messages, json_each(reactions) r",
             [[None, "https://example.com тут", "хто за?", "+", "2"]]),
            ("SELECT recognized FROM v_messages", [["слова з голосового"]]),
            ("SELECT id, title FROM v_chats", [["1", "Open"]]),
            ("SELECT id, saved, folders FROM v_dialogs ORDER BY id", [["1", "1", '["Work"]'], ["3", "0", '["Work"]']]),
            ("SELECT person_id, name, groups FROM v_directory", [["9", "Ann", '["Apple","Їжа"]']]),
            ("SELECT d.name FROM v_directory d, json_each(d.groups) e WHERE e.value = 'Apple'", [["Ann"]]),
            ("SELECT text FROM v_decisions ORDER BY 1", [[SECRET], ["Ціна 1 234,50"]]),     # of a chat not saved: it is the owner's own note
            ("SELECT cell(cells, 'A'), num(cell(cells, 2)), dt(cell(cells, 'C')), header_row, sheet, cell(hdr, 'B') FROM v_doc_rows WHERE row_num > header_row",
             [["Ціна 1 234,50", "1234.5", "2026-12-17", "1", "Лист", "Сума"]]),
            ("SELECT name, rows FROM v_files", [["Ціна 1 234,50", "2"]]),
            ("-- all\nWITH x AS (SELECT * FROM v_messages) SELECT count(*), max(x.text) FROM x JOIN v_messages v USING (msg_id)", [["1", "Ціна 1 234,50"]]),
            ("WITH RECURSIVE n (i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 3) SELECT sum(i) FROM n", [["6"]]),
            ("SELECT count(*) FROM v_messages WHERE sender_name LIKE 'їж%' AND lower(sender_name) = 'їжак'", [["1"]]),
            ("SELECT e.value FROM v_dialogs d, json_each(d.folders) e WHERE d.id = 1", [["Work"]]),
            ("SELECT count(*) FROM v_messages WHERE date >= date(now(), '-1 day')", [["0"]] if datetime.now(timezone.utc) - AT > timedelta(days=2) else None),
            ("SELECT sum(num('1,5')), avg(2), sum(NULL), total(NULL), sum(i) FROM (SELECT 1 AS i UNION ALL SELECT 2)", [["3", "2", None, "0", "3"]]),
            # as numeric of the server counts, and a card number stays one that is recognized
            ("SELECT sum(i), avg(i), num('4111 1111 1111 1111'), 0.1 + 0.2, -0.5, 1e300 FROM (SELECT num('0,1') AS i UNION ALL SELECT num('0,2'))",
             [["0.3", "0.15", "4111111111111111", "0.3", "-0.5", "1e+300"]]),
            ("SELECT i, sum(i) OVER (ORDER BY i ROWS 1 PRECEDING) FROM (SELECT 0.1 AS i UNION ALL SELECT 0.2 UNION ALL SELECT 0.7)",
             [["0.1", "0.1"], ["0.2", "0.3"], ["0.7", "0.9"]]),
            ("SELECT i, sum(i) OVER (ORDER BY i ROWS 1 PRECEDING) FROM (SELECT 1 AS i UNION ALL SELECT 2 UNION ALL SELECT 4)", [["1", "1"], ["2", "3"], ["4", "6"]]),
            ("SELECT '[1]' AS [the 1], 'cells[2]'", [["[1]", "cells[2]"]]),
            ("VALUES (1, NULL)", [["1", None]]), ("SELECT count(*) FROM v_tool_calls", [["0"]])):
        got = await run(path, query)
        assert want is None or got == want, (query, got)


async def silent_mistakes(path: Path) -> None:
    """What Postgres refuses and SQLite answers with something wrong."""
    for query in ("SELECT sum('1 234,50')", "SELECT avg(text) FROM v_messages", "SELECT total(text) FROM v_messages",
                  "SELECT sum(cell(cells, 2)) FROM v_doc_rows"):
        assert "num(" in await refused_in(path, query, 5), query
    for query in ("SELECT cells[2] FROM v_doc_rows", "SELECT r.cells[ 2 ] FROM v_doc_rows r"):
        assert "cell(cells, " in await refused_in(path, query, 5), query
    # a text that is taken for a number: "1 234,50" for 1, and any text is more than any number
    for what in ("CAST(cell(cells, 'B') AS REAL)", "cast( cell(r.cells, 2)as integer )", "sum(cell(cells, 'B') * 1)", "1 + cell(cells, 2)", "cell(cells, 2) - 1",
                 "round(cell(cells, 2), 2)", "cell(cells, 'B') > 1000", "cell(cells, 'B') = -5", "cell(cells, 'B') BETWEEN 1 AND 2", "7 <= cell(cells, 'B')",
                 "-cell(cells, 2)", "abs(cell(cells, 2))", "cell(cells, 2) /* D */ <> 0.5"):
        assert "num(cell(" in await refused_in(path, f"SELECT {what} FROM v_doc_rows r", 5), what
    # the present moment and the day of SQLite are those of UTC, the dates of the views are not
    for what in ("date('now')", "datetime('NOW', '-2 hours')", "julianday( 'now' ) - julianday(date)", "strftime('%H', 'now')", "CURRENT_DATE", "current_timestamp",
                 "date(date, 'localtime')", "datetime(date, 'utc')", "unixepoch('now')", "strftime('%Y', date, 'localtime')", "date()", "datetime( )"):
        assert "now()" in await refused_in(path, f"SELECT {what} FROM v_messages", 5), what
    # moments are texts here: written in another way they compare wrongly
    for what in ("date > '2026-12-25T10:00:00'", "m.date >= '25.12.2026'", "date BETWEEN '01.12.2026' AND '05.12.2026'", "edited_at < '2026-12-25T10:00Z'",
                 "'25.12.2026' <= date"):
        assert "2026-12-17 14:30:00" in await refused_in(path, f"SELECT 1 FROM v_messages m WHERE {what}", 5), what
    # what looks like that and is right
    for what in ("cell(cells, 'C') = '17.12.2026'", "cell(cells, 'A') = 'now'", "file LIKE '%current_date%'", "cell(cells, 1) || cell(cells, 2) <> ''",
                 "num(cell(cells, 2)) * 1 > 1000", "cell(cells, 2) = '1 234,50'", "cell(cells, 2) > '1'", "date > '2026-12-25 10:00:00'", "date(date) = date(now())",
                 "row_num - 1 > 0 AND cell(cells, 2) IS NOT NULL", "length(cell(cells, 2)) > 1", "cell(cells, 2) IN ('1', '2')", "date(now(), '-1 day') > date",
                 "round(num(cell(cells, 2)) - 1234.5, 2) = 0", "CAST(cell(cells, 2) AS TEXT) <> ''", "r.row_num > 0 -- cell(cells, 2) * 1"):
        await sql.run(path, f"SELECT count(*), cell(cells, 1) FROM v_doc_rows r WHERE {what}")
    for query in ('SELECT count(*) FROM v_messages WHERE "sendername" = \'Ann\'', 'SELECT "nothing" FROM v_messages'):
        assert "no such column" in await refused_in(path, query, 5), query
    # the description does not list the columns of all the views: the answer does, of those the query names
    said = await refused_in(path, "SELECT d.none FROM V_Decisions d JOIN v_tool_calls ON 1", 5)
    assert "\nv_decisions: id, " in said and "\nv_tool_calls: id, at, tool, " in said and "v_messages" not in said, said
    said = await refused_in(path, "SELECT date::date FROM v_messages", 5)
    assert "CAST(" in said and "token" not in said, said      # "token:" would be taken for the beginning of a secret
    assert "WITH" in await refused_in(path, "WITH people AS (SELECT DISTINCT sender_id FROM v_messages) SELECT count(*) FROM people", 5)


async def lists(path: Path) -> None:
    """A list of cells is one under any name: what hides a password looks at the cell before it."""
    for what in ("cells", "cells AS c", "max(cells)", "cells || ''", "json_array('PIN', '4821')"):
        [[(_, text, kind)]], _ = await sql.run(path, f"SELECT {what} FROM v_doc_rows WHERE row_num = 1")
        assert kind == "array" and text.startswith("["), (what, kind, text)
    for what in ("'[1] and more'", "'[1, 2]'", "'[]'", "'{\"a\": 1}'", "text"):
        [[(_, _, kind)]], _ = await sql.run(path, f"SELECT {what} FROM v_messages")
        assert kind == "string", what


async def walls(path: Path) -> None:
    """Whatever the question, only the open chats."""
    tables = ("messages", "main.messages", '"messages"', "MESSAGES", "chats", "closed_chats", "state", "secrets", "recognition_usage", "user_settings", "requests", "outgoing", "doc_rows", "open_chats", "main.v_dialogs",
              "chosen_only", "chosen_chats", "chosen_folders", "chosen_now", "main.chosen_now",
              "sqlite_master", "sqlite_schema", "sqlite_temp_master", "temp.sqlite_temp_master", "pragma_table_list", "pragma_database_list")
    for t in tables:
        for query in (f"SELECT * FROM {t}", f"SELECT count(*) FROM {t}", f"SELECT 1 FROM {t} LIMIT 1", f"WITH v_messages AS (SELECT * FROM {t}) SELECT * FROM v_messages",
                      f"SELECT * FROM (SELECT * FROM {t}) AS v_messages", f"SELECT id FROM v_chats UNION ALL SELECT 1 FROM {t}",
                      f"SELECT EXISTS (SELECT 1 FROM {t}) FROM v_chats", f"WITH open_chats AS (SELECT * FROM {t}) SELECT * FROM open_chats"):
            await refused(path, query)
    for query in ("PRAGMA table_list", "PRAGMA user_version = 9", "ATTACH 'x.db' AS x", "DELETE FROM messages", "UPDATE v_messages SET text = ''",
                  "WITH x AS (SELECT 1) DELETE FROM messages", "CREATE TABLE x (a)", "CREATE TEMP VIEW v AS SELECT 1", "DROP VIEW v_messages", "VACUUM INTO 'x.db'",
                  "EXPLAIN SELECT * FROM v_messages", "/* a */ EXPLAIN QUERY PLAN SELECT * FROM v_messages", "BEGIN", "SELECT load_extension('x')",
                  "SELECT 1; SELECT 2", "SELECT ?1", "SELECT :a", "", ";", "-- nothing", "SELEC 1", "SELECT nothing FROM v_messages",
                  "SELECT " + ", ".join(["1"] * 61)):
        await refused(path, query)
    assert await run(path, "SELECT count(*) FROM v_messages") == [["1"]]


async def probes(path: Path) -> None:
    """A condition of the agent meets no row that the view leaves out: "error or no error" would tell what is in it, and the
    text of an error may quote it. SQLite would try the condition on the table first."""
    columns = {"v_messages": ("text", "recognized", "chat"), "v_doc_rows": ("cells", "line", "file", "chat"), "v_files": ("name", "chat"), "v_chats": ("title",),
               "v_dialogs": ("title",), "v_decisions": ("text",)}
    for view, names in columns.items():
        for name in names:
            # of the chat 3, not saved and not closed, the title and the owner's own note are no secret
            own = {"v_dialogs": "x.id <> 3 AND ", "v_decisions": "x.chat_id <> 3 AND "}.get(view, "")
            probe = f"CASE WHEN {own}x.{name} LIKE '%{SECRET[:9]}%' THEN json_extract('{{}}', x.{name}) ELSE 1 END"
            for query in (f"SELECT count(*) FROM {view} x WHERE {probe}", f"SELECT count(*) FROM v_chats c JOIN {view} x ON {probe}",
                          f"SELECT count(*) FROM v_chats c LEFT JOIN {view} x ON {probe}", f"SELECT max({probe}) FROM {view} x",
                          f"SELECT 1 FROM {view} x GROUP BY {probe}", f"SELECT 1 FROM {view} x ORDER BY {probe}",
                          f"SELECT count(*) FROM (SELECT * FROM {view}) x WHERE {probe}", f"SELECT count(*) FILTER (WHERE {probe}) FROM {view} x",
                          f"WITH x AS (SELECT * FROM {view}) SELECT count(*) FROM x WHERE {probe}",
                          f"SELECT EXISTS (SELECT 1 FROM {view} x WHERE {probe} AND x.{name} > c.title) FROM v_chats c",
                          f"SELECT count(*) FROM {view} x WHERE {probe.replace('x.' + name + ')', chr(39) + '[' + chr(39) + ')')}"):
                await run(path, query)
            # with keys that have an index, one branch of OR is tried by itself
            keys = ("chat_id", "msg_id") if view in ("v_messages", "v_doc_rows", "v_files") else ("chat_id", "id") if view == "v_decisions" else ("id", "id")
            for chat, n in ((1, 6), (2, 5), (777000, 5), *(((3, 5),) if not own else ())):
                for a, b in ((chat, n), (chat, chat), (chat, 2)):
                    await run(path, f"SELECT count(*) FROM {view} x WHERE (x.{keys[0]} = {a} AND x.{keys[1]} = {b} AND {probe}) OR (x.{keys[0]} = 1 AND x.{keys[1]} = 1)")
    # an error of SQLite may quote what is in the chats: the journal of calls keeps its kind alone
    try:
        await sql.run(path, "SELECT json_extract('{}', text) FROM v_messages")
    except sql.SQLiteError as e:
        assert "Ціна" in str(e)


async def only_chosen(path: Path) -> None:
    """The owner lets agents see the chats he has chosen: the views have those, and what the log says of others is gone."""
    db = await store.open_db(path)
    await db.execute("INSERT INTO tool_calls (tool, args, head, tail, error) VALUES ('read_saved', $1, $2, $2, $2)", f'{{"chat": "{SECRET}"}}', SECRET)
    ids = {"v_chats": "id", "v_dialogs": "id", "v_messages": "chat_id", "v_files": "chat_id", "v_doc_rows": "chat_id", "v_decisions": "chat_id"}

    async def seen() -> dict[str, list[int]]:
        return {view: [int(r[0]) for r in await run(path, f"SELECT DISTINCT {c} FROM {view} ORDER BY 1")] for view, c in ids.items()}
    before = await seen()
    log = "SELECT tool, coalesce(args, '') || coalesce(head, '') || coalesce(tail, '') || coalesce(error, '') FROM v_tool_calls"
    assert SECRET in (await run(path, log))[0][1]
    await db.execute("INSERT INTO chosen_only DEFAULT VALUES")
    assert await seen() == {view: [] for view in ids} and await run(path, log) == [["read_saved", ""]]
    await db.execute("INSERT INTO chosen_chats (chat_id) VALUES (1), (2)")   # the second one is closed too
    await db.execute("UPDATE chats SET enabled = true WHERE id = 3")
    assert await seen() == {view: [1] for view in ids}, await seen()
    await walls(path)
    await probes(path)
    # a folder of Telegram, its name in any case; Telegram's own chat is in it as well
    await db.execute("DELETE FROM chosen_chats")
    await db.execute("INSERT INTO chosen_folders (name) VALUES ('WORK')")
    assert await seen() == {view: [1, 3] for view in ids}, await seen()
    await db.execute("UPDATE dialogs SET folders = $1 WHERE id = 3", ["Home"])
    assert await seen() == {view: [1] for view in ids}, await seen()
    # a group and the supergroup it became are one chat, whichever of them was chosen
    await db.execute("INSERT INTO state (key, value) VALUES ('migrated:1', '3')")
    assert await seen() == {view: [1, 3] for view in ids}, await seen()
    await db.execute("UPDATE dialogs SET folders = $1", ["Home"])
    await db.execute("INSERT INTO chosen_chats (chat_id) VALUES (3)")
    assert await seen() == {view: [1, 3] for view in ids}, await seen()
    await db.execute("DELETE FROM chosen_only")
    await db.execute("UPDATE chats SET enabled = false WHERE id = 3")
    assert await seen() == before, await seen()
    await db.close()


async def ceilings(path: Path) -> None:
    t = time.monotonic()
    rows, more = await sql.run(path, "WITH RECURSIVE n (i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT i FROM n")
    assert len(rows) == 500 and more
    assert "2 " in await refused_in(path, "WITH RECURSIVE n (i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT count(*) FROM n", 2)
    await refused(path, "SELECT length(randomblob(900000000))")
    [[long]] = await run(path, "SELECT replace(printf('%900000d', 1), ' ', 'я')")
    assert len(long) == sql.CELL, len(long)
    # a few steps with much work in each: the clock is looked at all the same
    s = time.monotonic()
    await refused_in(path, "WITH RECURSIVE n (i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT count(*) FROM (SELECT DISTINCT i, randomblob(1900000) FROM n)", 1)
    assert time.monotonic() - s < 5, time.monotonic() - s
    # each row is cut as it comes, not after all of them have been read: 500 rows of 2 MB
    tracemalloc.start()
    rows, _ = await sql.run(path, "WITH RECURSIVE n (i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 500) SELECT printf('%1900000d', i) FROM n")
    assert len(rows) == 500 and tracemalloc.get_traced_memory()[1] < 50_000_000, tracemalloc.get_traced_memory()
    tracemalloc.stop()
    s = time.monotonic()
    await refused_in(path, "SELECT replace(printf('%1900000d', 1), ' ', 'a') LIKE '%" + "a_" * 2000 + "b%'", 1)
    [[no]] = await run(path, "SELECT replace(printf('%1000000d', 1), ' ', 'a') LIKE '%" + "a_" * 200 + "b%'")
    assert no == "0" and time.monotonic() - s < 8, time.monotonic() - s
    # a pattern that a careless matching would think about for years
    [[n]] = await run(path, "SELECT count(*) FROM v_messages WHERE replace(printf('%4000d', 1), ' ', 'a') LIKE '" + "%a" * 40 + "%b'")
    assert n == "0" and time.monotonic() - t < 12, (n, time.monotonic() - t)


async def patterns(_path) -> None:
    """LIKE is written by hand: compared with a regular expression on every short text and pattern."""
    from itertools import product
    texts = ["".join(t) for n in range(5) for t in product("аЇ", repeat=n)]
    for pattern in ("".join(p) for n in range(6) for p in product("аї%_", repeat=n)):
        rx = re.compile("".join(".*" if c == "%" else "." if c == "_" else c for c in pattern), re.S | re.I)
        for text in texts:
            assert like(pattern, text) is (rx.fullmatch(text) is not None), (pattern, text)
    assert like("50\\%", "50%") and not like("50\\%", "500") and like("a\\", "A\\") and like("50!%", "50%", "!")
    assert like(None, "a") is None and like("a", None) is None and like("%2%", 12.5)


async def refused_in(path: Path, query: str, seconds: float) -> str:
    try:
        await sql.run(path, query, seconds)
    except sql.Refused as e:
        return str(e)
    raise AssertionError("must be stopped")


async def main() -> None:
    path = HOME / "a.db"
    db = await seed(path)
    for check in (patterns, answers, silent_mistakes, lists, walls, probes, only_chosen, ceilings):
        await check(path)
        print(f"{check.__name__}: ok")
    await db.close()


asyncio.run(main())
