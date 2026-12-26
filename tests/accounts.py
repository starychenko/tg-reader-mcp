"""Several Telegram accounts of one user against a real, EMPTY Postgres named "reader".

    DATABASE_URL=postgresql://reader:pw@localhost:5432/reader python tests/accounts.py
"""
import asyncio
import contextlib
import html
import io
import json
import logging
import os
import re
import sys
import tempfile
import unittest
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

OWNER = os.environ["DATABASE_URL"]
PW = {"agent_ro": "itRo1234567890abc", "mcp_app": "itMcp1234567890ab", "indexer_app": "itIdx1234567890ab",
      "admin_app": "itAdm1234567890ab", "recognizer_app": "itRec1234567890ab", "connector_app": "itCon1234567890ab"}


def as_role(role: str) -> str:
    u = urlsplit(OWNER)
    host = u.hostname + (f":{u.port}" if u.port else "")
    return urlunsplit((u.scheme, f"{role}:{PW[role]}@{host}", u.path, u.query, ""))


SQL_URL, MCP_URL, CONNECTOR_URL = as_role("agent_ro"), as_role("mcp_app"), as_role("connector_app")
os.environ.update({"AGENT_RO_PASSWORD": PW["agent_ro"], "MCP_DB_PASSWORD": PW["mcp_app"],
                   "INDEXER_DB_PASSWORD": PW["indexer_app"], "ADMIN_DB_PASSWORD": PW["admin_app"],
                   "RECOGNIZER_DB_PASSWORD": PW["recognizer_app"], "CONNECTOR_DB_PASSWORD": PW["connector_app"],
                   "MCP_DATABASE_URL": MCP_URL, "SQL_DATABASE_URL": SQL_URL})

import asyncpg  # noqa: E402
import httpx  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from telethon import types  # noqa: E402
from telethon.crypto import AuthKey  # noqa: E402
from telethon.sessions import StringSession  # noqa: E402

from reader import __main__ as cli  # noqa: E402
from reader import accounts, collect, common, confirm, crypto, digest, indexer, internal, logins, mcp_server, notify, permits, questions, schema, scope, sessions, settings, sight  # noqa: E402
from reader.config import cfg  # noqa: E402
from reader.internal import serve_internal  # noqa: E402

logging.getLogger("httpx").setLevel(logging.WARNING)   # as common.setup_logging does
CHAT = -1001234567890
SHARED = ("v_messages", "v_items", "v_chats", "v_dialogs", "v_files", "v_doc_rows")


@contextlib.contextmanager
def expected(logger: str, error: str):
    """An error made here on purpose. It must be logged, and stays out of the output, where any traceback is then a real
    one; another error is not let pass for it."""
    with unittest.TestCase().assertLogs(logger, "WARNING") as log:
        yield
    for r in log.records:
        said = f"{r.getMessage()} {r.exc_info and r.exc_info[1]!r}"
        assert error in said, said


async def denied(con, q: str) -> None:
    try:
        await con.fetch(q)
    except asyncpg.InsufficientPrivilegeError:
        return
    raise AssertionError(f"allowed: {q}")


async def columns(con, table: str) -> list[str]:
    return [r[0] for r in await con.fetch("SELECT attname FROM pg_attribute WHERE attrelid = $1::text::regclass "
                                          "AND attnum > 0 AND NOT attisdropped ORDER BY attnum", table)]


async def seed(pool) -> None:
    for acc, text in (("acc_1", "з першого"), ("acc_2", "з другого")):
        await pool.execute(f"INSERT INTO {acc}.chats (id, title, kind, enabled) VALUES ($1, 'Команда', 'supergroup', true)",
                           CHAT)
        await pool.execute(f"INSERT INTO {acc}.messages (chat_id, msg_id, date, text) VALUES ($1, 1, now(), $2)", CHAT, text)
        await pool.execute(f"INSERT INTO {acc}.dialogs (id, title, kind) VALUES ($1, 'Команда', 'supergroup')", CHAT)
        await pool.execute(f"INSERT INTO {acc}.items (chat_id, msg_id, kind, text) VALUES ($1, 1, 'task', $2)", CHAT, text)
        await pool.execute(f"INSERT INTO {acc}.doc_files (chat_id, msg_id, source, name) VALUES ($1, 1, 's', 'a.csv')", CHAT)
        await pool.execute(f"INSERT INTO {acc}.doc_rows (chat_id, msg_id, sheet, row_num, cells, line) "
                           "VALUES ($1, 1, 0, 1, ARRAY['1'], '1')", CHAT)
    await pool.execute("INSERT INTO acc_2.people (id, name, username) VALUES (55, 'Богдан', 'Bohdan')")
    await pool.execute("INSERT INTO u_1.directory (name, username) VALUES ('Богдан', 'bohdan')")
    await pool.execute("INSERT INTO u_1.decisions (decided_on, topic, text, account_id) "
                       "VALUES (current_date, 'тема', 'рішення', 2)")
    await pool.execute("INSERT INTO u_1.tool_calls (tool) VALUES ('who')")


async def schemas() -> None:
    pool = await common.connect_db()
    assert [a.title for a in await accounts.listed(pool)] == ["акаунт 1"]
    async with pool.acquire() as con, con.transaction():
        path = await con.fetchval("SHOW search_path")
        second = await schema.create_account(con, 1, 222, "Valentyn")
        # the caller goes on in the same transaction: its unqualified names must not land in the new account
        assert await con.fetchval("SHOW search_path") == path
    assert second == 2
    await seed(pool)
    await pool.execute("UPDATE core.accounts SET tg_id = 111, name = 'Valentyn' WHERE id = 1")
    assert [a.title for a in await accounts.listed(pool)] == ["Valentyn (1)", "Valentyn (2)"]
    # a disabled namesake is shown nowhere: the one that is left needs no number
    await pool.execute("UPDATE core.accounts SET enabled = false WHERE id = 2")
    assert [a.title for a in await accounts.listed(pool)] == ["Valentyn"]
    await pool.execute("UPDATE core.accounts SET enabled = true WHERE id = 2")
    sql = await asyncpg.connect(SQL_URL)
    assert await sql.fetchval("SHOW search_path") == "u_1, acc_1, public"
    assert {r[0] for r in await sql.fetch("SELECT account FROM v_messages")} == {"Valentyn (1)", "Valentyn (2)"}
    await pool.execute("UPDATE core.accounts SET label = 'робочий' WHERE id = 2")
    one, two = await accounts.listed(pool)
    assert (one.title, two.title) == ("Valentyn", "робочий")
    assert two == accounts.Account(2, 1, 222, "робочий")
    assert await accounts.listed(pool, 1) == [one, two] and await accounts.listed(pool, 7) == []

    # the same chat and message id in both accounts stay two rows, each under its own account
    rows = await sql.fetch("SELECT account, text FROM v_messages WHERE chat_id = $1 ORDER BY account", CHAT)
    assert [tuple(r) for r in rows] == [("Valentyn", "з першого"), ("робочий", "з другого")]
    for v in SHARED:
        assert [r[0] for r in await sql.fetch(f"SELECT account FROM {v} ORDER BY 1")] == ["Valentyn", "робочий"], v
        assert await columns(pool, f"u_1.{v}") == await columns(pool, f"acc_1.{v}") + ["account"], v
    # one person, not one per account; the id comes from the account that knows the username
    assert [tuple(r) for r in await sql.fetch("SELECT name, person_id FROM v_directory")] == [("Богдан", 55)]
    assert [r[0] for r in await sql.fetch("SELECT account_id FROM v_decisions")] == [2]
    assert await sql.fetchval("SELECT count(*) FROM v_tool_calls") == 1
    # a disabled account is gone from the views at once, as from accounts.listed(); the user's own data stays
    await pool.execute("UPDATE core.accounts SET enabled = false WHERE id = 2")
    for v in SHARED:
        assert [r[0] for r in await sql.fetch(f"SELECT account FROM {v}")] == ["Valentyn"], v
    assert await sql.fetchval("SELECT person_id FROM v_directory") is None
    assert await sql.fetchval("SELECT count(*) FROM v_decisions") == 1
    await pool.execute("UPDATE core.accounts SET enabled = true WHERE id = 2")
    assert await sql.fetchval("SELECT count(*) FROM v_messages") == 2
    assert "account_id" not in await columns(pool, "acc_1.v_decisions")   # the previous release replaces this view
    loose = await pool.fetch("SELECT relname FROM pg_class WHERE relkind = 'v' AND relnamespace = 'u_1'::regnamespace "
                             "AND NOT coalesce('security_barrier=true' = ANY(reloptions), false)")
    assert not loose, loose

    for q in ("SELECT * FROM core.sessions", "SELECT * FROM core.logins", "SELECT * FROM core.accounts",
              "SELECT * FROM core.account_titles", "SELECT * FROM u_1.directory", "SELECT * FROM u_1.decisions",
              "SELECT * FROM u_1.secrets", "SELECT * FROM acc_1.messages", "SELECT * FROM acc_2.messages",
              "SELECT * FROM acc_1.v_messages", "SELECT * FROM acc_2.v_messages"):   # they know nothing of "enabled"
        await denied(sql, q)
    try:
        await sql.execute("CREATE TEMP TABLE t (i int)")
        raise AssertionError("agent_ro must stay read only")
    except (asyncpg.ReadOnlySQLTransactionError, asyncpg.InsufficientPrivilegeError):
        pass
    assert await sql.fetchval("SHOW statement_timeout") == "30s"

    con = await asyncpg.connect(CONNECTOR_URL)
    login = await con.fetchval("INSERT INTO core.logins (user_id, tg_id, name, sealed) VALUES (1, 5, 'x', 'v1') RETURNING id")
    assert await con.fetchval("SELECT status FROM core.logins WHERE id = $1", login) == "new"
    for q in ("SELECT sealed FROM core.logins", "SELECT * FROM core.sessions", "UPDATE core.logins SET status = 'done'",
              "SELECT id FROM core.accounts", "INSERT INTO core.logins (user_id, tg_id, status) VALUES (1, 5, 'done')",
              "SELECT * FROM u_1.secrets", "SELECT * FROM acc_1.messages"):
        await denied(con, q)
    await con.close()

    for role in ("mcp_app", "indexer_app", "recognizer_app", "admin_app"):
        c = await asyncpg.connect(as_role(role))
        assert len(await accounts.listed(c)) == 2, role
        await c.fetch("SELECT id, user_id, tg_id, name, label, enabled FROM core.accounts")
        for q in ("SELECT * FROM core.sessions", "SELECT * FROM core.logins", "SELECT * FROM core.users",
                  "UPDATE core.accounts SET enabled = false"):
            await denied(c, q)
        if role == "admin_app":
            await c.execute("UPDATE core.accounts SET label = 'робочий' WHERE id = 2")
        else:
            await denied(c, "UPDATE core.accounts SET label = ''")
        await c.close()
    limits = {r[0]: r[1] for r in await pool.fetch("SELECT rolname, rolconnlimit FROM pg_roles")}
    assert [limits[r] for r in ("mcp_app", "indexer_app", "recognizer_app", "admin_app", "connector_app", "courier_app", "agent_ro")] \
        == [20, 4, 6, 12, 4, 2, 2]

    # one Telegram account is one row; a failed attempt leaves nothing behind
    try:
        async with pool.acquire() as c, c.transaction():
            await schema.create_account(c, 1, 222, "ще раз")
        raise AssertionError("the same tg_id twice")
    except asyncpg.UniqueViolationError:
        pass
    assert await pool.fetchval("SELECT count(*) FROM pg_namespace WHERE nspname ~ '^acc_'") == 2

    # filters of the agent's query reach the indexes of every account through both layers of security_barrier
    for acc in ("acc_1", "acc_2"):
        await pool.execute(f"INSERT INTO {acc}.chats (id, title, enabled) SELECT -g, 'ч', true FROM generate_series(1, 50) g")
        await pool.execute(f"INSERT INTO {acc}.messages (chat_id, msg_id, date, text) SELECT -(g % 50) - 1, g + 10, "
                           "now() - g * interval '1 hour', 'т' FROM generate_series(1, 5000) g")
        await pool.execute(f"ANALYZE {acc}.messages")
        await pool.execute(f"ANALYZE {acc}.chats")
    for where, cond in (("chat_id = -7", r"Index Cond: .*chat_id = '?-7"),
                        ("date > now() - interval '5 hours'", r"Index Cond: .*date > \(now\(\)"),
                        ("chat_id = -7 AND msg_id = 56", r"Index Cond: .*msg_id = 56")):
        plan = "\n".join(r[0] for r in await sql.fetch(f"EXPLAIN SELECT text FROM v_messages WHERE {where}"))
        assert len(re.findall(cond, plan)) >= 2 and "Seq Scan on messages" not in plan, plan
    await sql.close()

    # a database of the previous release gets everything new on the next start, its data stays
    await pool.execute("DROP VIEW core.account_titles CASCADE; ALTER TABLE core.accounts DROP COLUMN label; "
                       "DROP INDEX core.accounts_tg_id; DROP VIEW IF EXISTS u_1.v_decisions, acc_1.v_decisions, acc_2.v_decisions; DROP TABLE core.logins; "
                       "ALTER TABLE u_1.decisions DROP COLUMN account_id; "
                       "ALTER TABLE u_1.audit DROP COLUMN made_by, DROP COLUMN by_collector CASCADE; "
                       "INSERT INTO u_1.audit (text) VALUES ('адмінка, чат: зберігати'), ('чат: зберігати'); "
                       "GRANT SELECT ON acc_1.v_messages, acc_1.v_tool_calls, acc_2.v_messages TO agent_ro")
    await (await common.connect_db()).close()
    sql = await asyncpg.connect(SQL_URL)
    assert await sql.fetchval("SELECT count(*) FROM v_messages WHERE chat_id = $1", CHAT) == 2
    assert await sql.fetchval("SELECT text FROM v_decisions WHERE account_id IS NULL") == "рішення"
    # who had made a change was said in its words alone; the second start does not judge by them again
    made = "SELECT text, made_by, by_collector FROM u_1.audit ORDER BY id"
    assert [tuple(r) for r in await pool.fetch(made)] == [("адмінка, чат: зберігати", "owner", False), ("чат: зберігати", "agent", False)]
    await pool.execute("INSERT INTO u_1.audit (text) VALUES ('адмінка, так каже агент')")
    await (await common.connect_db()).close()
    assert (await pool.fetch(made))[2]["made_by"] == "agent"
    await pool.execute("DELETE FROM u_1.audit")
    for v in ("acc_1.v_messages", "acc_1.v_tool_calls", "acc_2.v_messages"):   # the grants it had are taken back
        await denied(sql, f"SELECT * FROM {v}")
    await sql.close()

    # a user without accounts yet: his own views exist, a start does not fail
    await pool.execute("INSERT INTO core.users (id) VALUES (2)")
    await (await common.connect_db()).close()
    assert {r[0] for r in await pool.fetch("SELECT viewname FROM pg_views WHERE schemaname = 'u_2'")} \
        == {"v_directory", "v_decisions", "v_tool_calls", "chosen_now"}
    await pool.close()


async def pools() -> None:
    owner = await common.connect_db()
    await owner.execute("UPDATE core.accounts SET label = '' WHERE id = 2")
    # the service starts before the collector has given the role its login and its grants
    await owner.execute("ALTER ROLE mcp_app NOLOGIN; REVOKE SELECT ON core.account_titles FROM mcp_app")
    p = accounts.Pools(MCP_URL, 2, pause=0.05)
    waiting = asyncio.create_task(p.all())
    await asyncio.sleep(0.2)
    await owner.execute("ALTER ROLE mcp_app LOGIN")
    await asyncio.sleep(0.2)
    assert not waiting.done()
    await owner.execute("GRANT SELECT ON core.account_titles TO mcp_app")
    one, two = await asyncio.wait_for(waiting, 5)
    assert (one.id, two.id) == (1, 2)

    a, b = await asyncio.gather(p.get(two), p.get(two))
    assert a is b and a is not await p.get(one)
    assert await a.fetchval("SHOW search_path") == "acc_2, u_1, public"
    assert await a.fetchval("SELECT text FROM messages WHERE chat_id = $1", CHAT) == "з другого"
    assert await (await p.get(one)).fetchval("SELECT text FROM messages WHERE chat_id = $1", CHAT) == "з першого"

    # the list is kept for a while, then read again: a disabled account goes away without a restart
    await owner.execute("UPDATE core.accounts SET enabled = false WHERE id = 2")
    assert await p.all() == [one, two]
    p.ttl = 0
    assert [x.id for x in await p.all()] == [1]
    await owner.execute("UPDATE core.accounts SET enabled = true WHERE id = 2")
    # close() waits for a busy connection; a pool asked for meanwhile is a new one, a second close() has nothing to do
    old = await p.get(one)
    async with old.acquire():
        closing = asyncio.create_task(p.close())
        await asyncio.sleep(0.05)
        assert not closing.done()
        new = await p.get(one)
        assert new is not old and await new.fetchval("SELECT 1") == 1
    await asyncio.wait_for(closing, 5)
    assert await new.fetchval("SELECT 1") == 1
    await asyncio.gather(p.close(), p.close())

    # callers that come together share one wait, and its error; one that is cancelled does not end it for the others
    p = accounts.Pools(MCP_URL.replace(PW["mcp_app"], "wrong"), 2, pause=0.05, tries=3)
    calls, real = [], accounts.listed
    async def counted(con):
        calls.append(1)
        return await real(con)
    accounts.listed = counted
    try:
        callers = [asyncio.create_task(p.all()) for _ in range(5)]
        await asyncio.sleep(0.01)
        callers[0].cancel()
        got = await asyncio.wait_for(asyncio.gather(*callers, return_exceptions=True), 5)
    finally:
        accounts.listed = real
    assert isinstance(got[0], asyncio.CancelledError), got
    assert all(isinstance(e, asyncpg.InvalidPasswordError) for e in got[1:]) and len(calls) == 3, (got, len(calls))
    await p.close()
    await owner.close()


async def settings_apart() -> None:
    # one process serves several accounts: reading the settings of one must not change what another sees
    p1, p2 = [await asyncpg.create_pool(OWNER, min_size=1, max_size=1, server_settings=schema.path_settings(n, 1))
              for n in (1, 2)]
    await p1.execute("INSERT INTO settings (key, value) VALUES ('retention_days', '30')")
    await p2.execute("INSERT INTO settings (key, value) VALUES ('retention_days', '60')")
    before = cfg.retention_days
    a, b = await asyncio.gather(settings.values(p1), settings.values(p2))
    assert (a.retention_days, b.retention_days, cfg.retention_days) == (30, 60, before)
    # a list is each caller's own, whether it comes from .env or from a row
    await p1.execute("INSERT INTO settings (key, value) VALUES ('work_folders', '[\"Клієнти\"]')")
    a, b = await asyncio.gather(settings.values(p1), settings.values(p2))
    started = list(cfg.folders), list(cfg.work_folders), list(cfg.my_aliases)
    for c in (a, b):
        c.folders.append("чужа")
        c.work_folders.append("чужа")
        c.my_aliases.append("чужий")
    assert (cfg.folders, cfg.work_folders, cfg.my_aliases) == started
    again = await settings.values(p2)
    assert (again.folders, again.work_folders) == started[:2] and (await settings.values(p1)).work_folders == ["Клієнти"]
    # a process of one account still gets them into cfg
    await settings.load(p1)
    assert (cfg.retention_days, cfg.work_folders) == (30, ["Клієнти"])
    await p1.execute("DELETE FROM settings")
    await p2.execute("DELETE FROM settings")
    await settings.load(p1)
    assert (cfg.retention_days, cfg.work_folders) == (before, started[1])
    await p1.close()
    await p2.close()


def fake_collector(text: str):
    """Just what /message of the internal API asks a Collector for."""
    peer = types.PeerChannel(1234567890)

    class Client:
        async def get_messages(self, _peer, ids):
            return types.Message(id=ids, peer_id=peer, date=datetime.now(timezone.utc), message=text)

    async def all_seen():
        return sight.Sight(frozenset(), None)

    async def dialog(chat_id=None):
        return {CHAT: peer}.get(chat_id)

    return SimpleNamespace(dialog=dialog, client=Client(), sight=all_seen, all_peers={CHAT: peer}, peer_id=lambda _p: CHAT)


async def live() -> None:
    # one collector process per account: each has its own port and answers only for its account and that account's owner
    cfg.internal_token, cfg.internal_bind = "itToken", "127.0.0.1"
    servers = [asyncio.create_task(serve_internal(fake_collector(text), 111, account, user))
               for text, account, user in (("з першого", 1, 1), ("з другого", 2, 1), ("чужого", 3, 2))]

    async with httpx.AsyncClient(timeout=5) as http:
        async def ask(port, user="1", account="1", token="itToken", path="/message"):
            headers = {k: v for k, v in (("X-Internal-Token", token), ("X-User-Id", user), ("X-Account-Id", account))
                       if v is not None}
            r = await http.post(f"http://127.0.0.1:{port}{path}", json={"chat": CHAT, "msg_id": 1}, headers=headers)
            return r.status_code, r.json()

        for port in (8081, 8082, 8083):
            for _ in range(100):
                try:
                    await http.get(f"http://127.0.0.1:{port}/")
                    break
                except httpx.ConnectError:
                    await asyncio.sleep(0.05)
        for port, user, account, text in ((8081, "1", "1", "з першого"), (8082, "1", "2", "з другого"),
                                          (8083, "2", "3", "чужого")):
            status, body = await ask(port, user, account)
            assert (status, body["message"]["text"]) == (200, text), (port, status, body)
        refused = 403, {"error": "акаунт не цього користувача"}
        for user, account in (("1", "1"), ("2", "2"), (None, None), ("1", None), (None, "2"), ("1", "02"),
                              ("01", "2"), ("1", "2.0"), ("1", "2, 2"), ("1", "")):
            assert await ask(8082, user, account) == refused, (user, account)
        twice = [("X-Internal-Token", "itToken"), ("X-User-Id", "1"), ("X-Account-Id", "2"), ("X-Account-Id", "1")]
        r = await http.post("http://127.0.0.1:8082/message", json={"chat": CHAT, "msg_id": 1}, headers=twice)
        assert r.status_code == 403
        assert await ask(8082, account="1", path="/nothing") == refused
        # the token comes first: without it nothing is said about accounts
        for token in (None, "wrong"):
            for user, account in (("1", "2"), ("1", "1"), (None, None)):
                assert await ask(8082, user, account, token) == (401, {"error": "unauthorized"}), (token, account)

    # live tools ask the account chosen for the call, and none when none is; a port left in INTERNAL_URL changes nothing
    for url in ("http://127.0.0.1", "http://127.0.0.1:8082", "http://127.0.0.1:9/"):
        cfg.internal_url = url
        for account, text in ((1, "з першого"), (2, "з другого")):
            with scope.using(accounts.Account(account, 1, None, "")):
                got = await mcp_server.internal("/message", {"chat": CHAT, "msg_id": 1})
            assert got["message"]["text"] == text
    try:
        await mcp_server.internal("/message", {"chat": CHAT, "msg_id": 1})
        raise AssertionError("a live read without an account")
    except RuntimeError:
        pass
    for task in servers:
        task.cancel()
    await asyncio.wait(servers)


async def started() -> None:
    """run_collector tells the internal API which account it is and whose: swapped, account 2 would answer as 1."""
    class Client:
        async def connect(self): pass
        async def is_user_authorized(self): return True
        async def get_me(self): return types.User(id=222, first_name="Valentyn")
        async def run_until_disconnected(self): await asyncio.Event().wait()

    async def forever(_self): await asyncio.Event().wait()
    async def open_session(*_): return "session", False
    async def serve(_col, *ids, **_): called.append(ids)   # returning ends run_collector
    called, media_dir, before = [], cfg.media_dir, asyncio.all_tasks()
    with (patch.object(collect, "make_client", lambda _session: Client()), patch.object(internal, "serve_internal", serve),
          patch.object(collect.sessions, "open_session", open_session), patch.object(collect.Collector, "register", lambda _: None),
          patch.object(collect.Collector, "poll_loop", forever), patch.object(collect.Collector, "media_loop", forever)):
        try:
            await collect.run_collector(2)
        except SystemExit:
            pass
    left = asyncio.all_tasks() - before   # in the collector they end with the process
    for task in left:
        task.cancel()
    await asyncio.wait(left)
    assert called == [(222, 2, 1)], called   # me, account, user
    cfg.media_dir = media_dir


async def files() -> None:
    """The indexer: the files of every account go into its own tables."""
    owner = await common.connect_db()
    root, was = Path(tempfile.mkdtemp()), cfg.media_root
    cfg.media_root = str(root)

    async def add(acc, mid, text):
        if text is not None:
            (root / acc / str(CHAT)).mkdir(parents=True, exist_ok=True)
            (root / acc / str(CHAT) / f"{mid}.csv").write_text(text, encoding="utf-8")
        await owner.execute(f"INSERT INTO {acc}.messages (chat_id, msg_id, date, media_kind, media_status, media_path, media_name) "
                            "VALUES ($1, $2, now(), 'doc', 'stored', $3, 'a.csv')", CHAT, mid, f"{CHAT}/{mid}.csv")

    async def lines(acc, mid):
        return [r[0] for r in await owner.fetch(f"SELECT line FROM {acc}.doc_rows WHERE msg_id = $1 ORDER BY row_num", mid)]

    async def beat(acc):
        return await owner.fetchval(f"SELECT updated_at FROM {acc}.state WHERE key = 'indexer:heartbeat'")
    p, bad = accounts.Pools(as_role("indexer_app"), 1), set()
    p.ttl = 0
    await add("acc_1", 90001, "код;ціна\n1;100\n")
    await add("acc_2", 90001, None)   # its folder is not there yet
    assert await indexer.index_all(p, bad) == 1 and bad == {2}
    assert await lines("acc_1", 90001) == ["код | ціна", "1 | 100"] and await beat("acc_1") and not await beat("acc_2")
    assert await owner.fetchval("SELECT count(*) FROM acc_2.doc_files WHERE msg_id = 90001") == 0
    (root / "acc_2" / str(CHAT)).mkdir(parents=True)
    (root / "acc_2" / str(CHAT) / "90001.csv").write_text("код;ціна\n2;200\n", encoding="utf-8")
    assert await indexer.index_all(p, bad) == 1 and not bad and await beat("acc_2")
    assert await lines("acc_2", 90001) == ["код | ціна", "2 | 200"] and await lines("acc_1", 90001) == ["код | ціна", "1 | 100"]
    # an account that cannot be read says so by its silence; the other goes on
    before = await beat("acc_1"), await beat("acc_2")
    await owner.execute("REVOKE SELECT ON acc_1.doc_files FROM indexer_app")
    await add("acc_2", 90002, "далі;3\n")
    with expected("indexer", "permission denied"):
        assert await indexer.index_all(p, bad) == 1 and bad == {1} and await lines("acc_2", 90002) == ["далі | 3"]
    before = await beat("acc_1"), before[1]
    with expected("indexer", "permission denied"):
        await indexer.index_all(p, bad)
    assert await beat("acc_1") == before[0] and await beat("acc_2") > before[1]
    await owner.execute("GRANT SELECT ON acc_1.doc_files TO indexer_app")
    # no accounts: a pass ends; one enabled later is taken without a restart
    await owner.execute("UPDATE core.accounts SET enabled = false")
    assert await asyncio.wait_for(indexer.index_all(p, bad), 5) == 0
    await add("acc_2", 90003, "нове;4\n")
    with patch.object(indexer, "IDLE_SEC", 0.05):
        run = asyncio.create_task(indexer.run_indexer(p))
        await asyncio.sleep(0.2)
        assert not run.done() and not await lines("acc_2", 90003)
        await owner.execute("UPDATE core.accounts SET enabled = true")
        for _ in range(200):
            if await lines("acc_2", 90003):
                break
            await asyncio.sleep(0.05)
        run.cancel()
        await asyncio.wait([run])
    assert await lines("acc_2", 90003) == ["нове | 4"]
    cfg.media_root = was
    await p.close()
    await owner.close()


async def questions_asked() -> None:
    """What waits for the owner's yes: the bot tells it once, with the way to the panel. By a button only when the bot is ours alone, and
    only the owner's own, under the very message that asked."""
    owner, pools, out = await common.connect_db(), accounts.Pools(OWNER, 1), []
    pools.ttl = 0
    await owner.execute("TRUNCATE u_1.requests")
    fail: list[Exception] = []

    async def bot(method, **body):
        if fail:
            raise fail.pop()
        out.append((method, body))
        return {"message_id": 700 + len(out)} if method == "sendMessage" else True

    async def new(text: str, status: str = "waiting", ago: int = 0, account: int = 1, **more) -> int:
        payload = {"chat_id": CHAT, "title": 'Олена <b>', "which": "", "account": await confirm.account(owner, 1), "text": text, **more}
        return await owner.fetchval("INSERT INTO u_1.requests (account_id, kind, payload, status, at) VALUES ($4, 'send', $1, $2, now() - make_interval(hours => $3)) "
                                    "RETURNING id", json.dumps(payload), status, ago, account)

    async def row(n: int):
        return await owner.fetchrow("SELECT status, decided_by, told_at IS NOT NULL AS told, bot_msg_id FROM u_1.requests WHERE id = $1", n)

    def press(n: int, what: str = "ok", who: int = 4242, under: int | None = None, data: str | None = None) -> dict:
        return {"update_id": 1, "callback_query": {"id": "q", "from": {"id": who}, "data": data or f"{what}:1:{n}", "message": {"message_id": under, "chat": {"id": who}}}}
    with (patch.object(questions, "bot", bot), patch.object(cfg, "owner_id", 4242), patch.object(cfg, "admin_origin", "https://panel.example"),
          patch.object(cfg, "bot_buttons", False)):
        first = await new("Привіт, https://зло.example/шлях?q=1")
        await new("вже відповів", "declined")
        await new("давно", ago=30)
        assert await questions.tell(pools)
        assert await questions.tell(pools)
        [(method, body)] = out
        assert method == "sendMessage" and body["chat_id"] == 4242 and "reply_markup" not in body and f"</b>, r{first}\n" in body["text"], body   # as the agent calls it
        assert "Олена &lt;b&gt;" in body["text"] and "https://panel.example/#agent" in body["text"], body
        # he says yes to the address as well: it is there to read, and cannot be pressed
        assert "зло" in body["text"] and "/шлях?q=1" in body["text"] and "https://зло" not in body["text"], body
        assert (await row(first))["told"]
        other = await new("Привіт, https://добре.example/шлях?q=1")
        await questions.tell(pools)
        assert out[1][1]["text"].replace(f"r{other}", "") != body["text"].replace(f"r{first}", ""), "two requests that differ in the address alone look different"
        # the bot is away: told a little later
        out.clear()
        late = await new("друге")
        fail.append(RuntimeError("Bot API 502"))
        with suppress(RuntimeError):
            await questions.tell(pools)
        assert not (await row(late))["told"] and not out
        # Telegram does not take one of them: the others are told all the same
        fail.append(RuntimeError("Bot API 400: can't parse entities"))
        after = await new("наступне")
        assert not await questions.tell(pools)
        assert not (await row(late))["told"] and (await row(after))["told"] and len(out) == 1
        out.clear()
        cfg.bot_buttons = True
        assert await questions.tell(pools)
        [(_, body)] = out
        [[yes, no]] = body["reply_markup"]["inline_keyboard"]
        assert (yes["callback_data"], no["callback_data"]) == (f"ok:1:{late}", f"no:1:{late}")
        # one nobody can read is told as such, and does not hold up the others
        out.clear()
        for payload in ("не json", "[" * 9000, '{"chat_id": 1e999}', "[]"):
            await owner.execute("INSERT INTO u_1.requests (account_id, kind, payload) VALUES (1, 'send', $1)", payload)
        good = await new("після зіпсованих")
        assert await questions.tell(pools) and (await row(good))["told"] and sum("зіпсований" in b["text"] for _, b in out) == 4, out
        await owner.execute("DELETE FROM u_1.requests WHERE id <> $1 AND id <> $2", late, first)
        # one that does not fit is not for a button: he would say yes to what he has not read
        long = await new("<" * permits.MESSAGE, reply_to=5, said="5 (Олена): " + "&" * 300, mark="")
        out.clear()
        await questions.tell(pools)
        assert (await row(long))["told"] and len(out[0][1]["text"]) < 4096 * 5 and "reply_markup" in out[0][1], "it fits: counted as it is read, not as it is written"
        with patch.object(questions, "MOST", 1000):
            await owner.execute("UPDATE u_1.requests SET told_at = NULL WHERE id = $1", long)
            out.clear()
            await questions.tell(pools)
            assert "reply_markup" not in out[0][1] and "…" in out[0][1]["text"], out
        await owner.execute("DELETE FROM u_1.requests WHERE id = $1", long)
        under = (await row(late))["bot_msg_id"]
        for wrong in (press(late, who=5, under=under), press(late, under=under + 1), press(late, under=None), press(first, under=under), press(late, data="ok:1:x", under=under),
                      press(late, data=f"ok:2:{late}", under=under), press(late, data=f"так:1:{late}", under=under), {"update_id": 2, "message": {"text": f"ok:1:{late}", "from": {"id": 4242}}}):
            await questions.pressed(pools, wrong)
            assert (await row(late))["status"] == "waiting", wrong
        # a question told twice, or deleted since: its buttons go, and he hears why. Not that the account is off
        out.clear()
        await questions.pressed(pools, press(late, under=under + 1))
        assert [m for m, _ in out] == ["answerCallbackQuery", "editMessageReplyMarkup"] and "не чинне" in out[0][1]["text"] and "reply_markup" not in out[1][1], out
        with patch.object(questions, "SHOW", 0.0):
            # pressed while nobody listened: what he saw then may be another matter now
            out.clear()
            fail.append(RuntimeError("Bot API 400: Bad Request: query is too old and response timeout expired or query ID is invalid"))
            await questions.pressed(pools, press(late, under=under))
            assert (await row(late))["status"] == "waiting" and [m for m, _ in out] == ["editMessageText"] and "ще раз" in out[0][1]["text"] and out[0][1]["reply_markup"], out
            # the bot is away before the answer is taken: it is not taken
            fail.append(RuntimeError("Bot API 502"))
            with suppress(RuntimeError):
                await questions.pressed(pools, press(late, under=under))
            assert (await row(late))["status"] == "waiting"
            out.clear()
            await questions.pressed(pools, press(late, under=under))
            assert (r := await row(late))["status"] == "approved" and r["decided_by"] == "bot"
            assert [m for m, _ in out] == ["answerCallbackQuery", "editMessageText"] and "reply_markup" not in out[1][1] and "підтверджено" in out[1][1]["text"], out
            await questions.pressed(pools, press(late, "no", under=under))   # what was answered stays
            assert (await row(late))["status"] == "approved"
            third = await new("третє")
            await questions.tell(pools)
            await questions.pressed(pools, press(third, "no", under=(await row(third))["bot_msg_id"]))
            assert (await row(third))["status"] == "declined" and "відхилено" in out[-1][1]["text"]
            # of an account that is turned off: said so, and left as it is
            off = await new("з вимкненого", account=99)
            await questions.tell(pools)
            out.clear()
            await questions.pressed(pools, press(off, under=(await row(off))["bot_msg_id"]))
            assert (await row(off))["status"] == "waiting" and [m for m, _ in out] == ["answerCallbackQuery"] and "вимкнено" in out[0][1]["text"], out
        # nobody has answered, and nobody could do it: told by the notifier, whose collector may not be there
        stuck = await new("застрягло", "approved", ago=1)
        await owner.execute("UPDATE u_1.requests SET decided_at = now() - interval '16 minutes' WHERE id = $1", stuck)
        await questions.tidy(pools)
        assert (await row(stuck))["status"] == "failed"
        # somebody else listens to this bot: his buttons are not taken away, nor what he asks to be told of
        fail.append(questions.Taken())
        out.clear()
        await asyncio.wait_for(questions.listen(pools), 5)

        async def heard(method, **body):
            assert method == "getUpdates" and body["allowed_updates"] == [], body   # Telegram remembers a narrower choice for him too
            raise questions.Taken()
        with patch.object(questions, "bot", heard):
            await asyncio.wait_for(questions.listen(pools), 5)
    await owner.execute("TRUNCATE u_1.requests")
    await owner.close()


async def alerts() -> None:
    """The notifier: alerts of every account to one owner, each once."""
    owner, out = await common.connect_db(), []
    now = datetime.now(timezone.utc)

    async def send(text):
        out.append(text)

    async def said() -> list[str]:
        await notify.one_pass(owner, pools, joined)
        got = out[:]
        out.clear()
        return got

    async def urgent(mid, text, *accs, chat=CHAT, sender=500):
        for acc in accs:
            await owner.execute(f"INSERT INTO {acc}.messages (chat_id, msg_id, date, sender_id, sender_name, mentioned, text) "
                                "VALUES ($1, $2, now() - interval '20 minutes', $3, 'Олена', true, $4)", chat, mid, sender, text)
    start = str(now - timedelta(hours=1))
    for acc in ("acc_1", "acc_2"):
        await owner.execute(f"DELETE FROM {acc}.state")
        await owner.execute(f"INSERT INTO {acc}.state (key, value, updated_at) VALUES ('notify:since', $1, now() - interval '3 days'), "
                            "('heartbeat', '', now())", start)
        await owner.execute(f"INSERT INTO {acc}.chats (id, title, kind, enabled) VALUES (500, 'Олена', 'user', true), "
                            "(-4567, 'Група', 'group', true)")
    await owner.execute("INSERT INTO acc_1.state (key, value) VALUES ('backup:last', 'x')")   # account 2 never has one
    await owner.execute("INSERT INTO u_1.user_settings (key, value) VALUES ('quiet_from', '0'), ('quiet_to', '0')")
    await owner.execute("UPDATE core.accounts SET label = 'робочий' WHERE id = 2")

    def fresh():   # as after a restart
        p = accounts.Pools(OWNER, 1)
        p.ttl = 0
        return p, {1: notify.LONG_AGO, 2: notify.LONG_AGO}
    pools, joined = fresh()
    with patch.object(notify, "send", send), patch.object(digest, "send", send):
        # one account: the texts name no account
        await owner.execute("UPDATE core.accounts SET enabled = false WHERE id = 2")
        await urgent(95001, "терміново одне", "acc_1")
        await common.raise_alert(owner, "Потрібен новий вхід")
        a, b = await said()
        assert a == "⚠️ Потрібен новий вхід" and b.startswith("🔴 <b>Терміново</b>\n\n") and "Valentyn" not in b, (a, b)
        assert await said() == []
        # an account enabled again has stood still for a good reason; one that stands still after that is reported
        await owner.execute("UPDATE acc_2.state SET updated_at = now() - interval '2 days' WHERE key = 'heartbeat'")
        await owner.execute("INSERT INTO acc_2.state (key, value, updated_at) VALUES ('indexer:heartbeat', '', now() - interval '2 days')")
        await owner.execute("UPDATE core.accounts SET enabled = true WHERE id = 2")
        assert await said() == []
        joined[2] = notify.LONG_AGO
        got = await said()
        assert len(got) == 2 and all(t.startswith("⚠️ робочий: ") for t in got), got
        assert "Читач чатів" in got[0] and "Розбір файлів" in got[1]
        assert await said() == []
        await owner.execute("UPDATE acc_2.state SET updated_at = now() WHERE key LIKE '%heartbeat'")

        # what the collector left for account 2 (login, key, file): with its name, once
        await owner.execute("INSERT INTO acc_2.state (key, value) VALUES ('alert:collector', 'Потрібен новий вхід')")
        assert await said() == ["⚠️ робочий: Потрібен новий вхід"]
        assert await said() == [] and await owner.fetchval("SELECT value FROM acc_2.state WHERE key = 'alert:collector'") == ""

        # the same message of a supergroup is one alert, also after a restart
        await urgent(95002, "терміново спільне", "acc_1", "acc_2")
        got = await said()
        assert len(got) == 1 and "спільне" in got[0] and got[0].startswith("🔴 <b>Терміново</b> · Valentyn\n"), got
        await urgent(95003, "терміново пізніше", "acc_2")
        got = await said()
        assert len(got) == 1 and "· робочий" in got[0]
        await pools.close()
        pools, joined = fresh()
        await urgent(95003, "терміново пізніше", "acc_1")   # the first account reads it only now
        assert await said() == []
        # recorded for both: it does not stay among the candidates
        assert await owner.fetchval("SELECT count(*) FROM acc_1.alerts_sent WHERE msg_id = 95003") == 1
        # msg_id of private chats and basic groups is each account's own: two messages, two alerts
        for chat in (500, -4567):
            await urgent(7, "терміново перше", "acc_1", chat=chat)
            assert len(await said()) == 1
            await urgent(7, "терміново друге", "acc_2", chat=chat)
            got = await said()
            assert len(got) == 1 and "друге" in got[0], (chat, got)
        # answered from the other account, or written by it: nothing to alert about
        await urgent(95004, "терміново питання", "acc_1", "acc_2")
        await urgent(95005, "терміново, відповідаю", "acc_1", sender=222)
        await owner.execute("INSERT INTO acc_2.messages (chat_id, msg_id, date, sender_id, out, text) VALUES ($1, 95005, now(), 222, true, 'так')", CHAT)
        assert await said() == []

        # a send fails half-way (five messages go at a time): each message still arrives exactly once over two passes
        async def fails(text):
            if len(out) in broken_at:
                broken_at.discard(len(out)) if once else None
                raise OSError("Telegram is away")
            out.append(text)
        for first, once in ((95100, True), (95200, False)):   # one send fails; everything after the first one does
            for i in range(7):
                await urgent(first + i, f"терміново №{first + i}.", "acc_1", "acc_2")
            broken_at = {1}
            with patch.object(notify, "send", fails), expected("notify", "Telegram is away"):
                got = await said()
            assert "".join(got).count("№") == (7 if once else 5), got
            got += await said()
            assert [sum(f"№{first + i}." in t for t in got) for i in range(7)] == [1] * 7, got
            assert await said() == []
            for acc in ("acc_1", "acc_2"):
                assert await owner.fetchval(f"SELECT count(*) FROM {acc}.alerts_sent WHERE msg_id BETWEEN $1 AND $1 + 6", first) == 7

        # quiet hours: silence, everything is kept, and goes out together after them
        async def quiet_hours(a, b):
            for key, v in (("quiet_from", a), ("quiet_to", b)):
                await owner.execute("UPDATE u_1.user_settings SET value = $2 WHERE key = $1", key, str(v % 24))

        async def since(acc):
            return await owner.fetchval(f"SELECT value FROM {acc}.state WHERE key = 'notify:since'")
        hour = datetime.now(ZoneInfo(cfg.tz)).hour
        await quiet_hours(hour, hour + 2)
        await owner.execute("DELETE FROM acc_2.state WHERE key = 'notify:since'")   # account 2 appears at night
        await urgent(95300, "терміново вночі", "acc_1")
        await urgent(9, "терміново до підключення", "acc_2", chat=500)
        await common.raise_alert(owner, "Нічна біда")
        await owner.execute("INSERT INTO u_1.audit (text) VALUES ('нічна зміна')")
        assert await said() == []
        appeared = datetime.fromisoformat(await since("acc_2"))
        assert timedelta(0) <= datetime.now(timezone.utc) - appeared < timedelta(minutes=1) and await since("acc_1") == start
        assert await said() == [] and datetime.fromisoformat(await since("acc_2")) == appeared
        await owner.execute("UPDATE acc_2.state SET value = $1 WHERE key = 'notify:since'", start)   # hours pass
        await owner.execute("DELETE FROM acc_2.messages WHERE msg_id = 9 AND chat_id = 500")
        await urgent(95301, "терміново під ранок", "acc_2")
        assert await said() == [] and await owner.fetchval("SELECT count(*) FROM acc_1.alerts_sent WHERE msg_id = 95300") == 0
        await quiet_hours(0, 0)
        got = await said()
        assert len(got) == 4 and all(sum(x in t for t in got) == 1 for x in ("Нічна біда", "нічна зміна", "вночі", "під ранок")), got
        assert await said() == []

        # changes of the agent are the user's: once, not once per account
        await owner.execute("INSERT INTO u_1.audit (text) VALUES ('змінено роль')")
        got = await said()
        assert len(got) == 1 and "змінено роль" in got[0] and await said() == []
        # not only the agent makes them: the collector carries the rule of a group that became a supergroup
        await owner.execute("INSERT INTO u_1.audit (text) VALUES ('не агент, а сам читач чатів: група \"Склад\" стала супергрупою')")
        got = await said()
        assert len(got) == 1 and "\"Склад\" стала супергрупою" in html.unescape(got[0]) and "агент" not in got[0].split("\n")[0].lower(), got
        # the backup is one for the database: an old one is said once and without an account
        await owner.execute("UPDATE acc_1.state SET updated_at = now() - interval '2 days' WHERE key = 'backup:last'")
        got = await said()
        assert len(got) == 1 and got[0].startswith("⚠️ Резервна копія") and await said() == []

        # an account that cannot be read does not hold back the other
        await owner.execute("ALTER TABLE acc_1.alerts_sent RENAME TO broken")
        await urgent(95006, "терміново попри все", "acc_1", "acc_2")
        with expected("notify", '"alerts_sent" does not exist'):
            got = await said()
        assert len(got) == 1 and "попри все" in got[0] and "· робочий" in got[0], got
        await owner.execute("ALTER TABLE acc_1.broken RENAME TO alerts_sent")
        # an account new to the notifier: nothing from before it came
        await owner.execute("DELETE FROM acc_2.state WHERE key = 'notify:since'")
        await urgent(8, "терміново давнє", "acc_2", chat=500)
        assert await said() == []
    await pools.close()
    await owner.close()


@contextlib.asynccontextmanager
async def notifier():
    """Both accounts at work, nothing to say yet and no quiet hours: (the owner's pool, said), where said() is one pass
    of the notifier and what it sent."""
    owner, out = await common.connect_db(), []
    await owner.execute("TRUNCATE acc_1.state, acc_2.state, acc_1.messages, acc_2.messages, u_1.user_settings, u_1.audit CASCADE")
    for acc in ("acc_1", "acc_2"):
        await owner.execute(f"INSERT INTO {acc}.state (key, value, updated_at) VALUES ('heartbeat', '', now()), "
                            "('session', 'ok', now() - interval '2 days'), "
                            "('notify:since', (now() - interval '3 days')::text, now() - interval '3 days')")
    await owner.execute("INSERT INTO acc_1.state (key, value) VALUES ('backup:last', 'x')")
    await owner.execute("INSERT INTO u_1.user_settings (key, value) VALUES ('quiet_from', '0'), ('quiet_to', '0')")
    pools, joined = accounts.Pools(OWNER, 1), {1: notify.LONG_AGO, 2: notify.LONG_AGO}
    pools.ttl = 0

    async def send(text):
        out.append(text)

    async def said() -> list[str]:
        await notify.one_pass(owner, pools, joined)
        got = out[:]
        out.clear()
        return got
    with patch.object(notify, "send", send), patch.object(digest, "send", send):
        yield owner, said
    await owner.execute("TRUNCATE u_1.user_settings")
    await pools.close()
    await owner.close()


async def troubles() -> None:
    """What the notifier says of the collector itself."""
    async with notifier() as (owner, said):
        # alerts of different kinds left before one pass: none pushes out another, each arrives once
        await common.raise_alert(owner, "Файл сесії не читається", "file")
        await common.raise_alert(owner, "Потрібен новий вхід")
        await common.raise_alert(owner, "Немає ключа", "key")
        await common.raise_alert(owner, "Не читаються чати: А, Б", "chats")
        await common.set_state(owner, "problems", json.dumps(["Не читаються чати: А, Б", "Немає місця"]))
        with scope.using(accounts.Account(1, 1, None, "")):   # until then the agent sees them too, each once
            notes = await mcp_server.health()
        assert all(notes.count(x) == 1 for x in ("Файл сесії", "новий вхід", "Немає ключа", "А, Б", "Немає місця")), notes
        # ten chats that cannot be read are named with their number to the agent; what does not fit is marked
        many = "Не читаються чати: " + "; ".join(f'"{"Магазин " * 7}{i}" (-100150002375{i}): ChannelPrivateError' for i in range(10)) + " і ще 2"
        for text, end in ((many, " і ще 2"), (many + "x" * 1000, "x…")):
            await common.set_state(owner, "problems", json.dumps([text]))
            with scope.using(accounts.Account(1, 1, None, "")):
                notes = await mcp_server.health()
            assert "-1001500023759" in notes and any(n.endswith(end) for n in notes.strip().split("; ")), notes
        await common.set_state(owner, "problems", "[]")
        with patch.object(cli, "connect_db", AsyncMock(return_value=owner)), contextlib.redirect_stdout(io.StringIO()) as shown:
            await cli.cmd_status(None)   # and so does the owner on the server
        assert all(x in shown.getvalue() for x in ("Файл сесії", "новий вхід", "Немає ключа", "А, Б")), shown.getvalue()
        # the key and the session file are of the whole collector, not of an account
        assert sorted(await said()) == sorted(["⚠️ Файл сесії не читається", "⚠️ Немає ключа", "⚠️ Valentyn: Потрібен новий вхід",
                                               "⚠️ Valentyn: Не читаються чати: А, Б"])
        assert await said() == []
        # a chat title in them is anyone's text: no address in it can be opened
        await common.raise_alert(owner, "Не читаються чати: увійди https://evil.com/login, bank.shop", "chats")
        got = await said()
        assert len(got) == 1 and "увійди" in got[0] and "evil.com" not in got[0] and "bank.shop" not in got[0], got
        await common.raise_alert(owner, "Не читаються чати: увійди https://evil.com/login, bank.shop", "chats")
        assert await said() == []   # the same alert for the 12 hours

        async def age(key, minutes, acc="acc_1"):
            await owner.execute(f"UPDATE {acc}.state SET updated_at = now() - make_interval(mins => $2) WHERE key = $1", key, minutes)
        lost, stands = "Читач чатів втратив вхід. Потрібен новий вхід", "⚠️ Valentyn: Читач чатів не працює понад 15 хв: архів і сповіщення стоять."

        async def loses_login(state):
            """What run_collector does, at once and again a quarter of an hour later; the heartbeat stands meanwhile."""
            got = []
            for minutes in (1, 16, 31):
                await common.set_state(owner, "session", state)
                await common.raise_alert(owner, lost)
                await age("heartbeat", minutes)
                got += await said()
            return got
        # a lost login is one alert, not another one about the collector standing still
        for state in ("revoked", "none"):
            assert await loses_login(state) == ["⚠️ Valentyn: " + lost], state
            # the owner logs in, in the panel or with a file: a loss after that is news, not the same one within 12 hours
            if state == "revoked":
                await logins.old_stopped(owner, 1)
            else:
                with tempfile.TemporaryDirectory() as d:
                    crypto.generate_keypair(Path(d))
                    (Path(d) / "session.sealed").write_text(crypto.seal(b"x", Path(d) / "master.pub"))
                    assert await sessions.import_files(owner, 1, Path(d), Path(d) / "master.pub") == "sealed"
                    assert await sessions.import_files(owner, 1, Path(d), Path(d) / "master.pub") == "none"
                await owner.execute("DELETE FROM core.sessions")
        assert await loses_login("revoked") == ["⚠️ Valentyn: " + lost]
        # a process that only starts and logs in says nothing of the kind: one that fails over and over would alert each time
        await sessions.clear_login_alert(owner)
        assert await loses_login("revoked") == []
        # a new session has been taken, its process is only starting: the old heartbeat is no trouble yet
        await sessions.store(owner, 1, "sealed")
        await logins.old_stopped(owner, 1)
        assert await said() == []
        await owner.execute("UPDATE core.sessions SET updated_at = now() - interval '16 minutes'")
        assert await said() == [stands] and await said() == []
        await owner.execute("DELETE FROM core.sessions")

        # it stands still, works again for a while, stands still again: two alerts
        await age("heartbeat", 0)
        await age("session", 11)   # set at the start of the process
        assert await said() == []
        await age("heartbeat", 20)
        assert await said() == [stands]
        # but not when it only starts and fails again and again
        await age("heartbeat", 0)
        await age("session", 1)
        assert await said() == []
        await age("heartbeat", 20)
        assert await said() == []
        await age("heartbeat", 0)
        # the login was lost and that is over (a file of `login`, the key put back), but the new process fails before it has
        # logged in: "session" still says what an earlier one found, and that one looked again every 15 minutes
        for state in ("revoked", "none"):
            await age("session", 11)
            assert await said() == []   # well again
            await common.set_state(owner, "session", state)
            await age("heartbeat", 60)
            for minutes, expect in ((25, []), (35, [stands]), (50, [])):
                await age("session", minutes)
                assert await said() == expect, (state, minutes)
            await common.set_state(owner, "session", "ok")
            await age("heartbeat", 0)
        # the indexer the same way
        await common.set_state(owner, "indexer:heartbeat", "")
        for minutes, n in ((31, 1), (40, 0), (0, 0), (31, 1), (0, 0)):
            await age("indexer:heartbeat", minutes)
            assert len(await said()) == n, minutes

        # an account whose process never got to work: no heartbeat at all
        await owner.execute("DELETE FROM acc_2.state WHERE key = 'heartbeat'")
        await owner.execute("UPDATE acc_2.state SET value = 'revoked', updated_at = now() WHERE key = 'session'")
        assert await said() == []   # the login is an alert of its own
        await owner.execute("UPDATE acc_2.state SET value = 'ok', updated_at = now() WHERE key = 'session'")
        await owner.execute("UPDATE acc_2.state SET value = (now() - interval '10 minutes')::text WHERE key = 'notify:since'")
        assert await said() == []   # it has only just appeared
        await owner.execute("UPDATE acc_2.state SET value = (now() - interval '20 minutes')::text WHERE key = 'notify:since'")
        assert await said() == [stands.replace("Valentyn", "робочий")] and await said() == []

        # the key is missing when an account logs in, and again after that login has been taken: two alerts. They are kept
        # with account 1, whichever account it was
        no_key, nokey = Path(tempfile.mkdtemp()), "⚠️ " + digest.defang(sessions.NO_KEY_ALERT[1])
        keys = Path(tempfile.mkdtemp())
        crypto.generate_keypair(keys)
        telegram = StringSession()
        telegram.set_dc(2, "149.154.167.51", 443)
        telegram.auth_key = AuthKey(os.urandom(256))

        async def hand_over(tg_id=222):
            await owner.execute("INSERT INTO core.logins (user_id, account_id, tg_id, sealed) VALUES (1, 2, $1, $2)",
                                tg_id, crypto.seal(telegram.save().encode(), keys / "master.pub"))
        for _ in range(2):
            await hand_over()
            assert await logins.accept(owner, no_key) == [] and await said() == [nokey]
            assert await logins.accept(owner, no_key) == [] and await said() == []
            # what the process of the account says of its own stored session (sessions.open_session)
            await owner.execute("INSERT INTO acc_2.state (key, value) VALUES ('alert:collector:key', $1) "
                                "ON CONFLICT (key) DO UPDATE SET value = $1", sessions.NO_KEY_ALERT[1])
            assert await said() == [nokey.replace("⚠️ ", "⚠️ робочий: ")]
            assert await logins.accept(owner, keys) == [2] and await said() == []
        # the key is back before the alert has gone out, at night for one: there is nothing to say any more. A login
        # refused for another reason was opened with it, too
        await hand_over(333)
        assert await logins.accept(owner, no_key) == [] and await logins.accept(owner, keys) == []
        assert await owner.fetchval("SELECT status FROM core.logins ORDER BY id DESC LIMIT 1") == "rejected" and await said() == []

        # the key is put back, which needs no new login: the process of the account opens the stored session again. Lost once
        # more, it is news, too, but not at every start of a process that has no key
        for acc, name in ((1, ""), (2, "робочий: ")):
            pool = await collect.account_pool(acc)
            await sessions.store(pool, acc, crypto.seal(telegram.save().encode(), keys / "master.pub"))
            for _ in range(2):
                for expect in ([nokey.replace("⚠️ ", "⚠️ " + name)], []):
                    assert await sessions.open_session(pool, acc, no_key) == (None, True)
                    got = await said()
                    assert got == expect, (acc, got)
                assert await sessions.open_session(pool, acc, keys) == (telegram.save(), False) and await said() == []
            await pool.close()

        # a damaged session file is an alert once, but each new one is, or the owner would think his login was taken
        with tempfile.TemporaryDirectory() as d:
            async def put(raw: str) -> str:
                (Path(d) / "session.sealed").write_text(raw)
                return await sessions.import_files(owner, 1, Path(d), keys / "master.pub")

            def good() -> str:
                return crypto.seal(b"x", keys / "master.pub")
            bad_file = "⚠️ " + digest.defang(sessions.BAD_FILE_ALERT[1])
            for raw in ("one", "two"):
                assert await put(raw) == "invalid" and await said() == [bad_file]
                assert await put(raw) == "invalid" and await said() == []
            assert await put(good()) == "sealed" and await said() == []
            assert await put("three") == "invalid" and await said() == [bad_file]
            # nothing about one a good file has replaced since
            assert await put(good()) == "sealed" and await put("four") == "invalid" and await put(good()) == "sealed"
            assert await said() == []
            assert await put("four") == "invalid" and await said() == [bad_file]   # even about the very same one
            # one that cannot be read, a loop even for root: over as soon as it is gone, without a new session
            file = Path(d) / "session.sealed"
            for delivered in (True, True, False):
                file.unlink(missing_ok=True)
                file.symlink_to(file.name)
                with contextlib.suppress(sessions.FileUnreadable):
                    raise AssertionError(await sessions.import_or_alert(owner, 1, Path(d), keys))
                if delivered:
                    assert await said() == ["⚠️ " + digest.defang(sessions.UNREADABLE_ALERT[1])]
                file.unlink()
                assert not await sessions.import_or_alert(owner, 1, Path(d), keys) and await said() == []
            # left in the other language, before AGENT_LANG was changed: over all the same
            for text in sessions.UNREADABLE_ALERT:
                await common.raise_alert(owner, text, "file")
                assert not await sessions.import_or_alert(owner, 1, Path(d), keys) and await said() == [], text
        await owner.execute("DELETE FROM core.logins")
        await owner.execute("DELETE FROM core.sessions")

        # with the first account disabled what is of the whole collector still arrives, its own alerts do not
        await owner.execute("UPDATE core.accounts SET enabled = false WHERE id = 1")
        await owner.execute("INSERT INTO core.logins (user_id, account_id, tg_id, sealed) VALUES (1, 2, 222, 'x')")
        await common.raise_alert(owner, "Потрібен новий вхід знову")
        assert await logins.accept(owner, no_key) == []
        assert await said() == [nokey] and await said() == []
        await owner.execute("DELETE FROM core.logins")
        await owner.execute("UPDATE core.accounts SET enabled = true WHERE id = 1")


async def urgent_messages() -> None:
    """Which messages the notifier takes for urgent, and when. One account."""
    async with notifier() as (owner, said):
        await owner.execute("UPDATE core.accounts SET enabled = false WHERE id = 2")
        n = 96000

        async def message(text, ago=20, **more):
            nonlocal n
            n += 1
            cols = {"chat_id": CHAT, "msg_id": n, "sender_id": 500, "sender_name": "Олена", "mentioned": True, "text": text, **more}
            await owner.execute(f"INSERT INTO acc_1.messages (date, {', '.join(cols)}) VALUES (now() - make_interval(mins => $1), "
                                f"{', '.join(f'${i + 2}' for i in range(len(cols)))})", ago, *cols.values())

        async def setting(key, value, table="u_1.user_settings"):
            await owner.execute(f"INSERT INTO {table} (key, value) VALUES ($1, $2) ON CONFLICT (key) DO UPDATE SET value = $2",
                                key, str(value))

        async def polled(minutes):   # the end of the collector's last pass over the chats
            await common.set_state(owner, "failing", "[]")
            await owner.execute("UPDATE acc_1.state SET updated_at = now() - make_interval(mins => $1) WHERE key = 'failing'", minutes)

        # the words of the settings: at the start of a word only
        for text in ("поміняли алгоритм розподілу", "досрочно погашення", "безстроково"):
            await message(text)
        assert await said() == []
        for text in ("Все Горить!", "(терміново)", "ТЕРМІНОВО", "треба до кінця дня", "горить"):
            await message(text)
            got = await said()
            assert len(got) == 1 and text in got[0], (text, got)
        # a voice message is what was said in it; a photo is not: its text is a screenshot or a description of the model
        await message("", media="голосове", media_kind="voice", recognized="терміново подзвони")
        await message("", media="фото", media_kind="photo", recognized="терміново, до кінця дня")
        got = await said()
        assert len(got) == 1 and "терміново подзвони" in got[0] and "до кінця дня" not in got[0] and await said() == [], got

        # a message waits for the owner's answer, and a chat no longer saved says nothing
        await message("терміново щойно", ago=1)
        await owner.execute("INSERT INTO acc_1.chats (id, title, kind, enabled) VALUES (-96, 'Виключений', 'group', false)")
        await message("терміново з виключеного", chat_id=-96)
        await owner.execute("INSERT INTO acc_1.chats (id, title, kind, enabled) VALUES (777000, 'Telegram', 'user', true)")
        await message("терміново, код входу 12345", chat_id=777000)   # saved by an older version
        assert await said() == []
        # switched off: nothing about messages, but what the collector left still comes
        await message("терміново при вимкнених")
        await setting("alerts_on", "false")
        await common.raise_alert(owner, "Потрібен новий вхід")
        assert await said() == ["⚠️ Потрібен новий вхід"]
        await setting("alerts_on", "true")
        got = await said()
        assert len(got) == 1 and "при вимкнених" in got[0], got

        # the owner's answer is known only after the chats have been read again: with rare passes the alert waits for one
        await setting("poll_sec", 900, "acc_1.settings")
        await message("терміново, вже відповів", ago=12)
        await polled(3)   # it ended 9 minutes after the message: the answer of the 10th is not here yet
        assert await said() == []
        await polled(1)
        got = await said()
        assert len(got) == 1 and "вже відповів" in got[0], got
        # but not for ever: the collector may have stopped just after it saved the message
        await message("терміново, збирач став", ago=25)
        await polled(24)
        assert await said() == []
        await message("терміново, збирач став давно", ago=27)
        await polled(26)
        got = await said()
        assert len(got) == 1 and "став давно" in got[0] and "збирач став." not in got[0], got
        await owner.execute("DELETE FROM acc_1.settings WHERE key = 'poll_sec'")
        await owner.execute("DELETE FROM acc_1.messages")

        # what came at the start of a long quiet time goes out after it
        await message("терміново надвечір", ago=16 * 60 + 55)
        await message("терміново вчора", ago=21 * 60)
        hour = datetime.now(ZoneInfo(cfg.tz)).hour
        await setting("quiet_from", (hour - 17) % 24)
        await setting("quiet_to", hour)
        got = await said()
        assert len(got) == 1 and "надвечір" in got[0] and "вчора" not in got[0], got

        # what the agent changed is marked as told only when Telegram has taken it; the next try waits a while
        async def fails(_text):
            raise OSError("Telegram is away")
        await owner.execute("INSERT INTO u_1.audit (text) VALUES ('змінено роль')")
        with patch.object(notify, "send", fails), expected("notify", "Telegram is away"):
            assert await said() == []
        assert await owner.fetchval("SELECT count(*) FROM u_1.audit WHERE sent_at IS NULL") == 1 and await said() == []
        notify._audit_retry["at"] = 0.0
        got = await said()
        assert len(got) == 1 and "змінено роль" in got[0] and notify._audit_retry["wait"] == 60.0, got
        await owner.execute("UPDATE core.accounts SET enabled = true WHERE id = 2")


async def digests() -> None:
    """The digest of account 1 with a model that finds nothing: what it is given to read, and what is left alone."""
    async with notifier() as (owner, said):
        await owner.execute("TRUNCATE acc_1.items, acc_1.digests")
        await common.set_state(owner, "me", '{"id": 111, "name": "Valentyn"}')
        asked, sent = [], []

        async def model(text):
            asked.append(text)
            return digest.DigestResult(new=[], closed=[]), 0, 0

        async def send(text):
            sent.append(text)

        async def message(mid, hours):
            await owner.execute("INSERT INTO acc_1.messages (chat_id, msg_id, date, stored_at, sender_id, sender_name, text) "
                                "VALUES ($1, $2, now() - make_interval(hours => $3), now() - make_interval(hours => $3), 500, 'Олена', $4)",
                                CHAT, mid, hours, f"прохання №{mid}.")

        async def read(**how) -> set[int]:
            """One digest: the messages the model was given."""
            asked.clear()
            await digest.run_digest(owner, **how)
            return {int(m) for m in re.findall(r"прохання №(\d+)\.", "".join(asked))}

        async def status(item):
            return await owner.fetchval("SELECT status FROM items WHERE id = $1", item)
        with patch.object(digest, "ask_model", model), patch.object(digest, "send", send):
            # one by hand for the last hours: what it did not cover is still in the next one
            await message(1, 5)
            await message(2, 1)
            assert await read(hours=2) == {2}               # the very first digest
            assert await read() == {1, 2}                   # and the usual one starts where it would have
            await owner.execute("UPDATE digests SET period_to = now() - interval '6 hours'")
            assert await read(hours=2) == {2} and await read(hours=3) == {2} and await read(hours=4, dry=True) == {2}
            assert await read() == {1, 2} and await read() == set()
            await owner.execute("UPDATE digests SET period_to = now() - interval '6 hours'")
            assert await read(hours=8) == {1, 2} and await read() == set()   # this one covered everything

            # --dry shows what a real one would, and changes nothing
            old, new = [await owner.fetchval("INSERT INTO items (chat_id, msg_id, kind, text, created_at) VALUES "
                                             "($1, $2, 'task', $3, now() - make_interval(days => $4)) RETURNING id", CHAT, *v)
                        for v in ((1, "давній пункт", 30), (2, "свіжий пункт", 1))]
            sent.clear()
            shown = await digest.run_digest(owner, dry=True)
            assert "свіжий пункт" in shown and "давній пункт" not in shown and "знято через 7 дн.: 1" in shown, shown
            assert await status(old) == await status(new) == "open" and not sent
            await digest.run_digest(owner)
            assert await status(old) == "expired" and await status(new) == "open" and len(sent) == 1

            # the service leaves the collector to the notifier, which keeps the quiet hours
            sent.clear()
            await owner.execute("UPDATE acc_1.state SET updated_at = now() - interval '1 hour' WHERE key = 'heartbeat'")
            await common.raise_alert(owner, "Потрібен новий вхід")
            slot = f"digest:{datetime.now(ZoneInfo(cfg.tz)):%Y-%m-%d} 09:00"
            await owner.execute("INSERT INTO state (key, value, updated_at) VALUES ($1, '2', now() - interval '11 minutes')", slot)

            async def fails(_pool):
                raise RuntimeError("no model")
            with patch.object(digest, "due_slot", lambda _now: "09:00"), patch.object(digest, "run_digest", fails), expected("digest", "no model"):
                task = asyncio.create_task(digest.run_service(owner))
                for _ in range(100):
                    if sent:
                        break
                    await asyncio.sleep(0.05)
                task.cancel()
                await asyncio.wait([task])
            assert len(sent) == 1 and "Дайджест о 09:00 не зібрано" in sent[0], sent
        got = await said()
        assert len(got) == 2 and "новий вхід" in got[0] and "не працює" in got[1], got
        await owner.execute("TRUNCATE acc_1.items, acc_1.digests")


async def tool_error(coro, *parts: str) -> str:
    try:
        got = await coro
    except ToolError as e:
        assert all(p in str(e) for p in parts), (parts, str(e))
        return str(e)
    raise AssertionError(f"expected an error with {parts}: {got}")


OWN1, OWN2, HALF, PUBLIC = -1001000000001, -1001000000002, -1001000000003, -1001000000009
ONE, TWO = "=== Акаунт: Valentyn ===", "=== Акаунт: робочий ==="


async def tools() -> None:
    """The MCP tools of a user with two accounts, as mcp_app and agent_ro."""
    M, owner = mcp_server, await common.connect_db()
    scope.pools.ttl = 0
    root, was = Path(tempfile.mkdtemp()), cfg.media_root
    cfg.media_root, cfg.internal_token, cfg.internal_bind, cfg.internal_url = str(root), "itToken", "127.0.0.1", "http://127.0.0.1"
    await owner.execute("TRUNCATE u_1.decisions, u_1.directory, u_1.tool_calls, u_1.audit CASCADE")

    async def message(acc, chat, mid, text, ago=5, **more):
        cols = {"chat_id": chat, "msg_id": mid, "text": text, "sender_name": "Олена", "sender_id": 11, **more}
        await owner.execute(f"INSERT INTO {acc}.messages (date, {', '.join(cols)}) VALUES (now() - make_interval(mins => $1), "
                            f"{', '.join(f'${i + 2}' for i in range(len(cols)))})", ago, *cols.values())
    for acc, own, name in (("acc_1", OWN1, "Склад"), ("acc_2", OWN2, "Реклама")):
        await owner.execute(f"TRUNCATE {', '.join(f'{acc}.{t}' for t in ('chats', 'messages', 'dialogs', 'people', 'topics', 'state', 'items', 'chat_rules'))} CASCADE")
        await owner.execute(f"INSERT INTO {acc}.state (key, value) VALUES ('heartbeat', ''), ('session', 'ok')")
        for chat, title, saved in ((CHAT, "Команда", True), (own, name, True), (HALF, "Половина", acc == "acc_2")):
            await owner.execute(f"INSERT INTO {acc}.dialogs (id, title, kind) VALUES ($1, $2, 'supergroup')", chat, title)
            await owner.execute(f"INSERT INTO {acc}.chats (id, title, kind, enabled) VALUES ($1, $2, 'supergroup', $3)", chat, title, saved)
            await message(acc, chat, 5, f"ціна {name}")
        # the same path and size in both accounts, other words inside
        (root / acc / str(CHAT)).mkdir(parents=True)
        (root / acc / str(CHAT) / "1.csv").write_text(f"код;назва\n1;файл {acc}\n", encoding="utf-8")
        await message(acc, CHAT, 1, "", media="файл: a.csv", media_kind="doc", media_status="stored", media_path=f"{CHAT}/1.csv",
                      media_name="a.csv", media_size=40)
        await owner.execute(f"INSERT INTO {acc}.topics (chat_id, topic_id, title) VALUES ($1, 7, $2)", CHAT, f"тема {name}")
        await message(acc, CHAT, 6, "у темі", topic_id=7)
    await owner.execute("INSERT INTO acc_1.dialogs (id, title, kind) VALUES (-4001, 'Реклама Київ', 'group')")

    # one account: no sections, no word of accounts, whatever is asked
    await owner.execute("UPDATE core.accounts SET enabled = false WHERE id = 2")
    for text in (await M.search_saved("ціна", limit=1), await M.list_chats(), await M.chat_rules(), await M.waiting_for_me(),
                 await M.read_saved(CHAT, limit=1), await M.get_message(CHAT, 1), await M.search_saved("ціна", limit=1, account="1"),
                 await M.save_chat(CHAT), await M.search_files()):
        assert "акаунт:" not in text.lower() and "account" not in text and "Valentyn" not in text, text
    assert "Склад" in await M.search_saved("ціна", limit=1, older_than=f"{OWN1}/5")   # paging needs no account
    await tool_error(M.search_saved("ціна", account="робочий"), "Valentyn", "не знайдено")
    # another one appears without a restart
    await owner.execute("UPDATE core.accounts SET enabled = true WHERE id = 2")

    r = await M.search_saved("ціна")
    first, second = r.split("\n\n" + TWO)
    assert first.startswith(ONE) and "ціна Склад" in first and "ціна Реклама" not in first, r
    assert "ціна Реклама" in second and "ціна Склад" not in second, r
    for name in ("робочий", "РОБОЧИЙ", "робоч", "2", 2):
        r = await M.search_saved("ціна", account=name)
        assert "===" not in r and "ціна Реклама" in r and "ціна Склад" not in r, (name, r)
    await tool_error(M.search_saved("ціна", account="немає"), "Valentyn", "робочий")
    await tool_error(M.search_saved("ціна", account="3"), "не знайдено")
    # a title that is a number wins over an id; a part that fits both is nobody's
    await owner.execute("UPDATE core.accounts SET label = '2' WHERE id = 1")
    assert "ціна Склад" in await M.search_saved("ціна", account="2")
    await owner.execute("UPDATE core.accounts SET label = 'робочий старий' WHERE id = 1")
    await tool_error(M.search_saved("ціна", account="роб"), "до кількох", "робочий старий")
    assert "ціна Реклама" in await M.search_saved("ціна", account="робочий")   # exact first
    await owner.execute("UPDATE core.accounts SET label = '' WHERE id = 1")
    for text in (await M.list_chats(), await M.search_files(), await M.chat_rules(), await M.waiting_for_me()):
        assert text.startswith(ONE) and text.count("=== Акаунт: ") == 2, text

    # which account has the chat
    for chat in (OWN2, str(OWN2), "Реклама", "реклам"):
        if chat == "реклам":   # a part of a title in both, none exact: the one that saves it
            assert "ціна Реклама" in await M.read_saved(chat)
            continue
        r = await M.read_saved(chat)
        assert "ціна Реклама" in r and 'акаунт "робочий"' in r, (chat, r)
    r = await M.search_saved("ціна", chat="Склад")
    assert "===" not in r and "ціна Склад" in r, r
    assert "ціна Реклама" in await M.read_saved(HALF)          # in both, saved in one
    for call in (M.read_saved(CHAT), M.search_saved("ціна", chat="Команда"), M.get_message(CHAT, 5), M.get_attachment(CHAT, 1),
                 M.remember_decision("x", topic="t", chat=CHAT, msg_id=5)):
        await tool_error(call, "Valentyn", "робочий", "account")
    assert "ціна Склад" in await M.read_saved(CHAT, account="Valentyn")
    await tool_error(M.read_saved("такого немає"), "не знайдено")
    await tool_error(M.read_live(777000), "службові")

    # paging goes through one account; the hint of every section already names it
    for call in (M.search_saved("ціна", older_than=f"{CHAT}/5"), M.search_saved("ціна | файл", offset=1), M.search_files(offset=1),
                 M.search_live("ціна", before_msg_id=5)):
        await tool_error(call, "гортай один акаунт: додай account")
    r = await M.search_saved("ціна", limit=1)
    hints = re.findall(r'older_than="(\S+)", account="(\S+)"\)', r)
    assert [h[1] for h in hints] == ["Valentyn", "робочий"], r
    assert "Старших знайдено" in await M.search_saved("ціна", limit=1, older_than=hints[1][0], account=hints[1][1])
    r = await M.read_saved(CHAT, account="робочий", limit=1)
    assert 'before_msg_id=6, account="робочий")' in r and '(тема "тема Реклама")' in r, r
    assert 'msg_id=1, account="робочий")' in await M.get_message(CHAT, 1, account="робочий")

    # attachments: the same message id, path and size in both; parsed files are not mixed up, topics neither
    for _ in range(2):
        for account, acc in ((1, "acc_1"), (2, "acc_2")):
            r = (await M.get_attachment(CHAT, 1, account=account))[0]
            assert f"файл {acc}" in r and r.startswith(f'(акаунт "{("Valentyn", "робочий")[account - 1]}")\n'), r
    # the same for files that are not saved and come straight from Telegram: the second round is answered from memory
    for acc in ("acc_1", "acc_2"):
        await message(acc, CHAT, 2, "", media="файл: b.csv", media_kind="doc", media_status="skipped", media_name="b.csv", media_size=40)
    fetched = []

    async def from_telegram(path, _args, binary=False):
        assert path == "/media" and binary
        fetched.append(scope.chosen().id)
        return SimpleNamespace(content=f"код;назва\n1;онлайн {scope.chosen().id}\n".encode(), headers={"X-Name": "b.csv", "X-Mime": "text/csv"})
    with patch.object(M, "internal", from_telegram):
        for _ in range(2):
            for account in (1, 2):
                r = (await M.get_attachment(CHAT, 2, account=account))[0]
                assert f"онлайн {account}" in r and f"онлайн {3 - account}" not in r, r
    assert fetched == [1, 2], fetched
    await owner.execute("DELETE FROM acc_1.messages WHERE msg_id = 2")
    await owner.execute("DELETE FROM acc_2.messages WHERE msg_id = 2")
    a, b = await asyncio.gather(M.read_saved(CHAT, account=1), M.read_saved(CHAT, account=2))
    assert "тема Склад" in a and "тема Реклама" in b and "тема Реклама" not in a and "тема Склад" not in b
    assert scope.current.get() is None and not scope.several.get()

    # a session that is gone is reported in its own section only
    await owner.execute("UPDATE acc_2.state SET value = 'revoked' WHERE key = 'session'")
    r = await M.search_saved("ціна")
    assert r.count("УВАГА") == 1 and "УВАГА" in r.split(TWO)[1], r
    await owner.execute("UPDATE acc_2.state SET value = 'ok' WHERE key = 'session'")

    # live: account 2 does not answer, then both do; on ports of their own, the servers of live() still listen
    port = patch.multiple(internal, internal_port=lambda n: 8180 + n), patch.multiple(M, internal_port=lambda n: 8180 + n)
    for x in port:
        x.start()
    asked = []

    def live_account(n: int, opens: dict):
        class Client:
            async def get_input_entity(self, chat):
                asked.append(n)
                if chat not in opens:
                    raise ValueError("немає такого")
                return opens[chat]

            async def iter_messages(self, peer, **_kw):
                asked.append(n)
                yield types.Message(id=9, peer_id=peer or types.PeerChannel(1000000000 + n), date=datetime.now(timezone.utc),
                                    message=f"онлайн {n}")
        async def all_seen():
            return sight.Sight(frozenset(), None)
        peers = {c: types.PeerChannel(-c - 10 ** 12) for c in (CHAT, OWN1 if n == 1 else OWN2)}

        async def dialog(chat_id=None):
            return peers.get(chat_id)
        return SimpleNamespace(dialog=dialog, client=Client(), sight=all_seen, all_peers=peers, peer_id=lambda _p: CHAT)

    async def serve(n, opens):
        task = asyncio.create_task(serve_internal(live_account(n, opens), 111, n, 1))
        async with httpx.AsyncClient() as http:
            for _ in range(100):
                try:
                    await http.get(f"http://127.0.0.1:{8180 + n}/")
                    return task
                except httpx.ConnectError:
                    await asyncio.sleep(0.05)
        raise AssertionError("no server")
    public = types.PeerChannel(-PUBLIC - 10 ** 12)
    await tool_error(M.search_live("ціна"), "Telegram зараз недоступний")   # nobody answers: the call fails
    servers = [await serve(1, {})]
    r = await M.search_live("ціна")
    assert "онлайн 1" in r.split(TWO)[0] and "Telegram зараз недоступний" in r.split(TWO)[1], r
    servers.append(await serve(2, {"@public": public, PUBLIC: public}))
    r = await M.search_live("ціна", limit=1)
    assert "онлайн 2" in r.split(TWO)[1] and re.search(r'until="[^"]+", account="робочий"', r), r
    asked.clear()
    assert "онлайн 2" in await M.read_live("Реклама") and asked == [2], asked   # the database knew whom to ask
    for chat in ("@public", PUBLIC):   # in no table: account by account
        asked.clear()
        r = await M.read_live(chat)
        assert "онлайн 2" in r and 'акаунт "робочий"' in r and asked == [1, 2, 2], (asked, r)
    await tool_error(M.read_live("@nobody"), "Valentyn: ", "робочий: ")
    asked.clear()
    await tool_error(M.read_saved("@public"), "не знайдено")
    assert not asked   # the archive tools never ask Telegram
    for t in servers:
        t.cancel()
    await asyncio.wait(servers)
    for x in port:
        x.stop()

    # an account that hangs: its section says so, the other one is answered; when all hang, the call fails
    async def hangs(*_a, **_k):
        if scope.chosen().id in stuck:
            await asyncio.sleep(30)
        return {"messages": []}
    with patch.object(M, "internal", hangs), patch.object(scope, "SECTION_SEC", 0.3):
        stuck = {2}
        r = await M.search_live("ціна")
        assert "нічого не знайшов" in r.split(TWO)[0] and "не відповів за 0.3 с" in r.split(TWO)[1], r
        stuck = {1, 2}
        await tool_error(M.search_live("ціна"), "Valentyn: ", "робочий: ", "не відповів")

    # all of Telegram is one for all the accounts: the first that can answers, without sections
    async def one_can(_path, _payload):
        turns.append(scope.chosen().id)
        if scope.chosen().id in cannot:
            raise scope.Refused(f"не можу {scope.chosen().id}", 402)
        return {"chats": [], "more": 0}
    with patch.object(M, "internal", one_can):
        for cannot, order in ((set(), [1]), ({1}, [1, 2])):
            turns = []
            assert "Нічого не знайдено" in (r := await M.search_telegram("світло")) and "===" not in r and turns == order, (r, turns)
        cannot = {1, 2}
        await tool_error(M.search_telegram("світло"), "Valentyn: не можу 1", "робочий: не можу 2")
        turns = []
        await tool_error(M.search_telegram("світло", account="робочий"), "не можу 2")
        assert turns == [2], turns
        turns = []
        await tool_error(M.search_telegram(" "), "query порожній")
        assert not turns

    # which account has the chat cannot be told while one of them cannot be read: said without internals
    await owner.execute("ALTER TABLE acc_2.dialogs RENAME TO broken")
    await owner.execute("ALTER VIEW acc_2.v_dialogs RENAME TO broken_view")   # a view goes on after its table is renamed
    text = await tool_error(M.read_saved("Склад"), 'акаунта "робочий"', "account")
    assert "Error" not in text and "relation" not in text and "Valentyn" not in text, text
    assert "ціна Склад" in await M.read_saved("Склад", account="Valentyn")
    await owner.execute("ALTER TABLE acc_2.broken RENAME TO dialogs")
    await owner.execute("ALTER VIEW acc_2.broken_view RENAME TO v_dialogs")

    # changing which chats are saved: no preference, the answer and the owner's notice name the account
    for call in (M.save_chat(CHAT), M.exclude_chat(HALF), M.reset_chat("Половина"), M.save_chat("реклам")):
        await tool_error(call, "Valentyn", "робочий")
    await tool_error(M.save_chat("@public"), "не знайдено")
    assert await owner.fetchval("SELECT count(*) FROM acc_2.chat_rules") == 0
    assert await M.exclude_chat(HALF, account="робочий") == '"Половина" (акаунт "робочий") виключено зі збереження.'
    assert 'акаунт "робочий"' in await M.exclude_chat(OWN2)
    assert await owner.fetchval("SELECT count(*) FROM acc_2.chat_rules") == 2
    assert not await owner.fetchval("SELECT count(*) FROM acc_1.chat_rules WHERE mode = 'exclude'")
    assert '(акаунт "робочий"): не зберігати' in await owner.fetchval("SELECT text FROM u_1.audit ORDER BY id DESC LIMIT 1")

    # decisions: a source is a message of an account; one without a source belongs to none
    await owner.execute("INSERT INTO u_1.decisions (decided_on, topic, text, chat_id, msg_id) VALUES (current_date, 'т', 'давнє', $1, 5)", CHAT)
    assert "вже записане" in await M.remember_decision("давнє", topic="т", chat=CHAT, msg_id=5, account=1)   # made before accounts: of the first
    r = await M.remember_decision("друге", topic="т", chat=CHAT, msg_id=5, account=2)
    assert "Записано" in r and '(акаунт "робочий")' in r, r
    await tool_error(M.remember_decision("x", topic="т", chat="Склад", msg_id=77), "немає в архіві", 'акаунт "Valentyn"')
    assert "вже записане" in await M.remember_decision("друге", topic="т", chat=CHAT, msg_id=5, account=2)
    r = await M.remember_decision("просто", topic="т", chat="")   # blank: no source, as with one account
    assert "Записано" in r and "акаунт" not in r, r
    await tool_error(M.remember_decision("x", topic="т", chat="", msg_id=5), "разом")
    await tool_error(M.read_saved(""), "вкажи chat")
    assert "Записано" in await M.remember_decision("своє", topic="т", chat="Склад", msg_id=5)
    assert {r[0]: r[1] for r in await owner.fetch("SELECT text, account_id FROM u_1.decisions")} \
        == {"давнє": None, "друге": 2, "просто": None, "своє": 1}
    lines = {k: next(ln for ln in (await M.find_decisions()).split("\n") if k in ln) for k in ("давнє", "друге", "просто")}
    assert f'{CHAT}/5 (акаунт "Valentyn")' in lines["давнє"] and f'{CHAT}/5 (акаунт "робочий")' in lines["друге"], lines
    assert "акаунт" not in lines["просто"]

    # a person met only in the second account; the role shows in both
    await owner.execute("INSERT INTO acc_2.people (id, name, username) VALUES (11, 'Олена', 'olena')")
    assert "id 11" in await M.set_person("@olena", role="логіст")
    assert (await M.search_saved("ціна")).count("Ролі: Олена - логіст") == 2
    await owner.execute("INSERT INTO u_1.people_groups (name, key) VALUES ('склад', 'склад')")
    await M.set_person("@olena", groups=["склад"])   # an answer being written meanwhile keeps the roles it has
    assert M.role_of(11) == "логіст" and "логіст, склад" in await M.search_saved("ціна") and M.role_of(11) == "логіст, склад"
    await owner.execute("UPDATE u_1.directory SET person_id = NULL")
    assert "id 11" in await M.who("логіст")

    # sql: a role still without its path (a session from before the upgrade) finds the views all the same
    await owner.execute("ALTER ROLE agent_ro SET search_path = public")
    r = await M.sql("SELECT account, count(*) FROM v_chats GROUP BY 1 ORDER BY 1")
    assert "Valentyn\t2" in r and "робочий\t3" in r, r
    await tool_error(M.sql("SELECT * FROM messages"), "permission denied")

    # both sections together stay within the budget of one answer, and each still tells how to go on
    for acc in ("acc_1", "acc_2"):
        for i in range(60):
            await message(acc, CHAT, 100 + i, f"довге {i} " + "а" * 900, ago=1)
        await owner.execute(f"INSERT INTO {acc}.chat_rules (chat_id, mode, note) SELECT -g, 'exclude', repeat('н', 60) FROM generate_series(1, 700) g")
    r = await M.search_saved("довге", limit=60)
    assert 30000 < len(r) <= scope.BUDGET and TWO in r, len(r)
    assert len(re.findall(r'older_than="\S+", account="', r)) == 2, r[-300:]
    for acc in ("acc_1", "acc_2"):
        await owner.execute(f"INSERT INTO {acc}.dialogs (id, title, kind) SELECT -g, repeat('д', 200), 'group' FROM generate_series(1, 300) g")
        await owner.execute(f"INSERT INTO {acc}.chats (id, title, kind, enabled) SELECT g, repeat('л', 100), 'user', true FROM generate_series(1, 100) g")
        await owner.execute(f"INSERT INTO {acc}.messages (chat_id, msg_id, date, text) SELECT g, n, now(), repeat('п', 300) FROM generate_series(1, 100) g, generate_series(1, 3) n")
    for r in (await M.list_chats(limit=300), await M.waiting_for_me(limit=100), await M.chat_rules()):
        assert len(r) <= scope.BUDGET and 'додай account="Valentyn"' in r.split(TWO)[0] and 'додай account="робочий"' in r.split(TWO)[1], r[-300:]
    # what stands around the list may be long too: then the section itself is cut
    for acc in ("acc_1", "acc_2"):
        await owner.execute(f"INSERT INTO {acc}.state (key, value) SELECT 'folders', json_agg('папка ' || g) FROM generate_series(1, 3000) g "
                            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value")
    r = await M.chat_rules()
    assert len(r) <= scope.BUDGET and TWO in r and r.endswith('[розділ обрізано; повністю: додай account="робочий"]'), r[-200:]
    for acc in ("acc_1", "acc_2"):
        await owner.execute(f"DELETE FROM {acc}.state WHERE key = 'folders'")
    # a crash of one section does not take the other with it
    await owner.execute("ALTER TABLE acc_1.chat_rules RENAME TO broken")
    r = await M.chat_rules()
    assert "UndefinedTableError" in r.split(TWO)[0] and "Чатів зберігається" in r.split(TWO)[1], r[:300]
    await owner.execute("ALTER TABLE acc_1.broken RENAME TO chat_rules")

    # one row of the log per call, with the account asked for
    await asyncio.gather(*list(M._LOG_TASKS))
    await owner.execute("TRUNCATE u_1.tool_calls")
    await M.search_saved("ціна")
    await M.search_saved("ціна", account="робочий")
    await tool_error(M.search_saved("ціна", account="немає"), "")
    await asyncio.gather(*list(M._LOG_TASKS))
    rows = await owner.fetch("SELECT args ->> 'account' AS a, error FROM u_1.tool_calls ORDER BY id")
    assert sorted((r["a"] or "", r["error"] is None) for r in rows) == [("", True), ("немає", False), ("робочий", True)], rows
    # every tool but the shared ones offers the choice
    async def offering() -> set[str]:
        return {t.name for t in await M.mcp.list_tools() if "account" in t.input_schema["properties"]}
    have = await offering()
    assert len(have) == 21 and not have & {"who", "set_person", "find_decisions", "update_decision", "sql"}, have
    # the level of writing is each account's own: a tool is seen once one of them allows it, and works only there
    await owner.execute("INSERT INTO acc_2.owner_settings (key, value) VALUES ('tg_writes', 'self')")
    assert await offering() - have == {"note_to_self", "save_draft", "organize_chat", "forward_message"}
    await tool_error(M.note_to_self("х"), "вкажи chat або account")
    await tool_error(M.note_to_self("х", account="Valentyn"), "вимкнено")
    await owner.execute("DELETE FROM acc_2.owner_settings")
    # no account at all: said so; what belongs to the user still works
    await owner.execute("UPDATE core.accounts SET enabled = false")
    await tool_error(M.list_chats(), "немає підключених акаунтів")
    assert "логіст" in await M.who()
    await owner.execute("UPDATE core.accounts SET enabled = true")
    # agents see only chosen chats: an account connected later has none, not even the chat that is chosen in another one
    await owner.execute("INSERT INTO u_1.chosen_only (one) VALUES (true)")
    await owner.execute("INSERT INTO acc_2.chosen_chats (chat_id) VALUES ($1)", OWN2)
    async with owner.acquire() as con, con.transaction():
        new = await schema.create_account(con, 1, 555, "Новий")
    await owner.execute(f"INSERT INTO acc_{new}.state (key, value) VALUES ('heartbeat', ''), ('session', 'ok')")
    for chat, title in ((OWN2, "Реклама"), (-4002, "Нова")):
        await owner.execute(f"INSERT INTO acc_{new}.dialogs (id, title, kind) VALUES ($1, $2, 'supergroup')", chat, title)
        await owner.execute(f"INSERT INTO acc_{new}.chats (id, title, kind, enabled) VALUES ($1, $2, 'supergroup', true)", chat, title)
        await message(f"acc_{new}", chat, 5, "ціна новинка")
    assert "новинка" not in await M.search_saved("ціна") and "ціна Реклама" in await M.search_saved("ціна")
    assert "Нова" not in await M.list_chats() and await M.sql("SELECT account, id FROM v_dialogs") == f"account\tid\nробочий\t{OWN2}"
    assert "ціна Реклама" in await M.read_saved(OWN2)   # one account has it, as far as an agent can see
    for chat in (OWN2, -4002):
        await tool_error(M.read_saved(chat, account="Новий"), "лише вибрані чати")
    await owner.execute("DELETE FROM u_1.chosen_only")
    assert "новинка" in await M.search_saved("ціна") and "новинка" in await M.read_saved("Нова")
    cfg.media_root = was
    await scope.pools.close()
    await owner.close()


async def main() -> None:
    await schemas()
    await pools()
    await settings_apart()
    await live()
    await started()
    await files()
    await questions_asked()
    await alerts()
    await troubles()
    await urgent_messages()
    await digests()
    await tools()
    print("accounts checks passed")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
