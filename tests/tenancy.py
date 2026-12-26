"""Schemas of the platform against a real, EMPTY Postgres named "reader": core, u_<id>, acc_<id>, and the migration
of the single-owner schema (everything in public) into them.

    DATABASE_URL=postgresql://reader:pw@localhost:5432/reader python tests/tenancy.py

Every section starts from an empty database: reset() drops what the previous one left.
"""
import asyncio
import base64
import logging
import os
import re
import struct
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit, urlunsplit

OWNER = os.environ["DATABASE_URL"]
ROOT = Path(__file__).resolve().parent.parent
PW = {"agent_ro": "itRo1234567890abc", "mcp_app": "itMcp1234567890ab", "indexer_app": "itIdx1234567890ab",
      "admin_app": "itAdm1234567890ab"}


def as_role(url: str, user: str, password: str) -> str:
    u = urlsplit(url)
    host = u.hostname + (f":{u.port}" if u.port else "")
    return urlunsplit((u.scheme, f"{user}:{password}@{host}", u.path, u.query, ""))


SQL_URL = as_role(OWNER, "agent_ro", PW["agent_ro"])
MCP_URL = as_role(OWNER, "mcp_app", PW["mcp_app"])
IDX_URL = as_role(OWNER, "indexer_app", PW["indexer_app"])
ADM_URL = as_role(OWNER, "admin_app", PW["admin_app"])
os.environ.update({"AGENT_RO_PASSWORD": PW["agent_ro"], "SQL_DATABASE_URL": SQL_URL,
                   "MCP_DB_PASSWORD": PW["mcp_app"], "INDEXER_DB_PASSWORD": PW["indexer_app"],
                   "ADMIN_DB_PASSWORD": PW["admin_app"],
                   "WORK_FOLDERS": "Робота"})   # set: a new account must not take it over

import asyncpg  # noqa: E402

from reader import accounts, common, crypto, schema  # noqa: E402

V1 = (ROOT / "tests/fixtures/schema_v1.sql").read_text(encoding="utf-8")
CHAT, OFF = -1001234567890, -1009999999999


async def reset() -> None:
    """An empty database again; the name stays "reader" (the grants name it). Role settings are cluster-wide and
    survive: the sections must not depend on the search_path a previous one gave the roles."""
    con = await asyncpg.connect(OWNER)
    for r in await con.fetch("SELECT nspname FROM pg_namespace WHERE nspname ~ '^(core|u_[0-9]+|acc_[0-9]+)$'"):
        await con.execute(f"DROP SCHEMA {schema.checked(r['nspname'])} CASCADE")
    await con.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
    await con.close()


async def legacy() -> asyncpg.Connection:
    """A database as the single-owner version left it: schema.sql of main, with data."""
    con = await asyncpg.connect(OWNER)
    await con.execute("SET search_path = public")   # the role's own path may name acc_1 from a previous section
    await con.execute(V1)
    await seed_v1(con)
    await con.execute("RESET search_path")
    return con


async def seed_v1(con) -> None:
    now = datetime.now(timezone.utc)
    await con.execute("INSERT INTO public.chats (id, title, kind, enabled) VALUES ($1, 'Команда', 'supergroup', true), "
                      "($2, 'Не в папці', 'supergroup', false)", CHAT, OFF)
    for i in range(1, 4):
        await con.execute("INSERT INTO public.messages (chat_id, msg_id, date, text, media_path, media_status) "
                          "VALUES ($1, $2, $3, $4, $5, 'stored')", CHAT, i, now, f"текст {i}", f"f/{i}.pdf")
    for i in range(1, 3):
        await con.execute("INSERT INTO public.messages (chat_id, msg_id, date, text) VALUES ($1, $2, $3, 'чуже')",
                          OFF, i, now)
    await con.execute("INSERT INTO public.directory (name, username, dept) VALUES ('Богдан', 'bohdan', 'Склад / Каса')")
    await con.execute("INSERT INTO public.decisions (decided_on, topic, text) VALUES (current_date, 'тема', 'рішення')")
    await con.execute("INSERT INTO public.audit (text) VALUES ('було')")
    await con.execute("INSERT INTO public.tool_calls (tool) VALUES ('list_chats')")
    await con.execute("INSERT INTO public.items (chat_id, msg_id, kind, text) VALUES ($1, 1, 'task', 'зробити')", CHAT)
    await con.execute("INSERT INTO public.state (key, value) VALUES ('heartbeat', 'ok')")
    await con.execute("INSERT INTO public.settings (key, value) VALUES ('quiet_from', '22'), ('poll_sec', '300')")


async def snapshot(con) -> dict:
    """What a schema layout grants and contains, comparable between a fresh database and a migrated one."""
    async with con.transaction():
        await con.execute("SET LOCAL search_path = pg_catalog")   # every name in the output comes qualified
        where = "n.nspname IN ('u_1', 'acc_1', 'public')"
        ext = ("NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = {0}.oid AND d.classid = '{1}'::regclass "
               "AND d.deptype = 'e')")
        ext_c, ext_p = ext.format("c", "pg_class"), ext.format("p", "pg_proc")
        rels = await con.fetch(
            f"SELECT n.nspname, c.relname, c.relkind::text, pg_get_userbyid(c.relowner) own, "
            f"ARRAY(SELECT unnest(c.relacl)::text ORDER BY 1) acl, "
            f"CASE WHEN c.relkind = 'v' THEN pg_get_viewdef(c.oid) END def, "
            f"CASE WHEN c.relkind = 'i' THEN pg_get_indexdef(c.oid) END idx "
            f"FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            f"WHERE {where} AND {ext_c}")
        cols = await con.fetch(
            f"SELECT n.nspname, c.relname, a.attname, format_type(a.atttypid, a.atttypmod) typ, a.attnotnull, "
            f"pg_get_expr(ad.adbin, ad.adrelid) dflt, ARRAY(SELECT unnest(a.attacl)::text ORDER BY 1) acl "
            f"FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
            f"LEFT JOIN pg_attrdef ad ON ad.adrelid = a.attrelid AND ad.adnum = a.attnum "
            f"WHERE {where} AND a.attnum > 0 AND NOT a.attisdropped AND c.relkind IN ('r', 'v')")
        cons = await con.fetch(
            f"SELECT n.nspname, c.conname, pg_get_constraintdef(c.oid) def FROM pg_constraint c "
            f"JOIN pg_namespace n ON n.oid = c.connamespace WHERE {where}")
        fns = await con.fetch(
            f"SELECT n.nspname, p.proname, pg_get_function_identity_arguments(p.oid) args, p.prosecdef, "
            f"p.proconfig, ARRAY(SELECT unnest(p.proacl)::text ORDER BY 1) acl "
            f"FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace "
            f"WHERE {where} AND {ext_p}")
        nsp = await con.fetch("SELECT nspname, ARRAY(SELECT unnest(nspacl)::text ORDER BY 1) acl FROM pg_namespace "
                              "WHERE nspname IN ('u_1', 'acc_1')")
    return {"rels": {(r[0], r[1]): tuple(r[2:]) for r in rels},
            "cols": {(r[0], r[1], r[2]): tuple(r[3:]) for r in cols},
            "cons": {(r[0], r[1]): r[2] for r in cons},
            "fns": {(r[0], r[1], r[2]): tuple(r[3:]) for r in fns},
            "nsp": {r[0]: r[1] for r in nsp}}


def same(a: dict, b: dict) -> None:
    for part in a:
        x, y = a[part], b[part]
        diff = {k: (x.get(k), y.get(k)) for k in set(x) | set(y) if x.get(k) != y.get(k)}
        assert not diff, (part, diff)


async def denied(con, q: str) -> None:
    try:
        await con.fetch(q)
    except asyncpg.InsufficientPrivilegeError:
        return
    raise AssertionError(f"allowed: {q}")


async def fresh() -> dict:
    assert schema.schema_name("user", 1) == "u_1" and schema.schema_name("account", 7) == "acc_7"
    for bad in (("user", -1), ("public", 1), ("account", "1; DROP")):
        try:
            schema.schema_name(*bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    assert schema.path_settings(3, 2) == {"search_path": "acc_3, u_2, public"}

    con = await asyncpg.connect(OWNER)   # the default of a database made before Postgres 15
    await con.execute("GRANT CREATE ON SCHEMA public TO PUBLIC")
    await con.close()
    pool = await common.connect_db()
    tables = {(r["s"], r["t"]) for r in await pool.fetch(
        "SELECT table_schema s, table_name t FROM information_schema.tables "
        "WHERE table_schema IN ('core','u_1','acc_1','public')")}
    for t in ("directory", "decisions", "audit", "tool_calls", "secrets", "recognition_usage", "user_settings", "people_groups", "people_group_members"):
        assert ("u_1", t) in tables, t
    for t in ("chats", "messages", "people", "dialogs", "chat_rules", "topics", "doc_files", "doc_rows", "state",
              "settings", "recognition", "alerts_sent", "activity", "purge_requests", "items", "digests"):
        assert ("acc_1", t) in tables, t
    assert not [t for s, t in tables if s == "public"], tables
    assert {("core", "users"), ("core", "accounts"), ("core", "sessions")} <= tables
    assert await pool.fetchval("SELECT count(*) FROM core.accounts WHERE id = 1 AND user_id = 1") == 1
    assert await pool.fetchval("SELECT is_operator FROM core.users WHERE id = 1") is True
    await common.connect_db()   # every start applies the templates again: must not fail or duplicate
    assert await pool.fetchval("SELECT count(*) FROM core.users") == 1
    assert await pool.fetchval("SELECT count(*) FROM core.accounts") == 1
    # unqualified names of the services resolve through the role's search_path
    assert await pool.fetchval("SELECT count(*) FROM messages") == 0
    assert await pool.fetchval("SELECT num('1 234,50')") == 1234.5
    async with pool.acquire() as con:
        assert not await schema.pending(con)
    # pending() keys off public.chats: only the owner creates in public
    mcp = await asyncpg.connect(MCP_URL)
    await denied(mcp, "CREATE TABLE public.chats (id int)")
    await mcp.close()
    await pool.execute("CREATE TABLE public.owner_probe (i int); DROP TABLE public.owner_probe")

    # the agent's sql role stays inside its own schemas
    ro = await asyncpg.connect(SQL_URL)
    for q in ("SELECT * FROM core.sessions", "SELECT * FROM core.users",
              "SELECT set_config('search_path', 'core', true), (SELECT count(*) FROM core.accounts)",
              # "read only" does not stop these: a query could fill the disk through the server's journal
              "SELECT pg_logical_emit_message(false, 'x', 'y')", "SELECT pg_logical_emit_message(false, 'x', '\\x00'::bytea)",
              # nor through a file for every snapshot or the queue of notifications; and the table of locks is one for all
              "SELECT pg_export_snapshot()", "SELECT pg_notify('c', 'x')", "SELECT pg_advisory_lock(4242)",
              "SELECT pg_try_advisory_lock(g) FROM generate_series(1, 3) g", "SELECT pg_advisory_lock_shared(1, 2)",
              "SELECT pg_advisory_xact_lock(1)", "SELECT pg_try_advisory_xact_lock_shared(1)"):
        await denied(ro, q)
    assert await ro.fetchval("SELECT count(*) FROM v_messages") == 0
    assert await ro.fetchval("SELECT count(*) FROM v_directory") == 0
    assert await ro.fetchval("SELECT dt('01.11.2026')") is not None
    await ro.close()

    # settings on two levels: a row in the table of the other level is ignored
    from reader import settings
    from reader.config import cfg
    assert settings.table_for("quiet_from") == "user_settings" and settings.table_for("stt_on") == "user_settings"
    assert settings.table_for("poll_sec") == "settings" and settings.table_for("folders") == "settings"
    base = cfg.poll_sec
    await pool.execute("INSERT INTO user_settings (key, value) VALUES ('poll_sec', '300'), ('quiet_from', '22')")
    await pool.execute("INSERT INTO settings (key, value) VALUES ('alert_delay_min', '99'), ('media_max_mb', '7')")
    await settings.load(pool)
    assert cfg.poll_sec == base and cfg.quiet_from == 22
    assert cfg.media_max_mb == 7 and cfg.alert_delay_min != 99
    await pool.execute("DELETE FROM user_settings")
    await pool.execute("DELETE FROM settings")
    await settings.load(pool)
    async with pool.acquire() as con:
        snap = await snapshot(con)
    await pool.close()
    return snap


async def busy_start() -> None:
    """A service that starts during a long query of the agent waits for it, and nobody waits for the service."""
    pool = await common.connect_db()
    agent, mcp = await asyncpg.connect(SQL_URL), await asyncpg.connect(MCP_URL)
    query = asyncio.create_task(agent.fetchval("SELECT count(*), pg_sleep(3) FROM v_messages"))
    await asyncio.sleep(0.3)
    start, waits = asyncio.create_task(common.connect_db()), []
    while not start.done():
        at = time.monotonic()
        await accounts.listed(mcp)   # what every tool reads first
        waits.append(time.monotonic() - at)
        await asyncio.sleep(0.05)
    assert query.done() and await query == 0
    assert max(waits) < 1.5, max(waits)
    for c in (await start, pool, agent, mcp):
        await c.close()


async def cleaning_gives_way() -> None:
    """Postgres is vacuuming a big table when a service starts: it lets in whoever waits long enough, and so the start,
    which would otherwise stand until the table is done."""
    await (await common.connect_db()).close()
    con = await asyncpg.connect(OWNER)
    slow = {"threshold": 0, "scale_factor": 0, "cost_delay": 100, "cost_limit": 1}   # any deletion counts, half a minute of work
    await con.execute(f"ALTER TABLE acc_1.messages SET ({', '.join(f'autovacuum_vacuum_{k} = {v}' for k, v in slow.items())})")
    await con.execute("INSERT INTO acc_1.chats (id, title) VALUES (1, 'Великий')")
    await con.execute("INSERT INTO acc_1.messages (chat_id, msg_id, date, text) "
                      "SELECT 1, g, now(), repeat('x', 200) FROM generate_series(1, 2000) g")
    await con.execute("ALTER SYSTEM SET autovacuum_naptime = 1")
    try:
        await con.execute("SELECT pg_reload_conf()")
        await con.execute("DELETE FROM acc_1.messages WHERE msg_id % 2 = 0")
        async with asyncio.timeout(60):
            while not await con.fetchval("SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'autovacuum worker' "
                                         "AND query LIKE '%acc_1.messages%'"):
                await asyncio.sleep(0.05)
        at = time.monotonic()
        await (await common.connect_db()).close()
        assert time.monotonic() - at < 5, time.monotonic() - at
    finally:
        await con.execute("ALTER SYSTEM RESET autovacuum_naptime")
        await con.execute("SELECT pg_reload_conf()")
        await con.close()


async def two_starts() -> None:
    """Another service starting at the same time changes the roles whose passwords the collector sets."""
    other, real, tasks = await asyncpg.connect(OWNER), schema.set_role_paths, []
    tr = other.transaction()

    async def then_the_other(con, account_id: int = 1) -> None:
        await real(con, account_id)
        await tr.start()
        await other.execute(f"SELECT pg_advisory_xact_lock({schema.LOCK}); ALTER ROLE agent_ro CONNECTION LIMIT 2")

        async def finish() -> None:
            await asyncio.sleep(0.5)
            await tr.commit()
        tasks.append(asyncio.create_task(finish()))
    schema.set_role_paths = then_the_other
    try:
        pool = await common.connect_db()
    finally:
        schema.set_role_paths = real
        await asyncio.gather(*tasks)
    await (await asyncpg.connect(SQL_URL)).close()
    await pool.close()
    await other.close()


async def connections() -> None:
    """A service has a few connections for all accounts: every query still sees the account it was asked for."""
    pool = await common.connect_db()
    async with pool.acquire() as con, con.transaction():
        await schema.create_account(con, 1, 222, "Другий")
    # the same columns in another order, as in a database that has been through upgrades
    await pool.execute("ALTER TABLE acc_2.chat_rules DROP COLUMN note, ADD COLUMN note text")
    for i in (1, 2):
        await pool.execute(f"INSERT INTO acc_{i}.chat_rules (chat_id, mode, note) VALUES ({i}, 'include', 'з {i}')")
    p = accounts.Pools(MCP_URL, 1)
    one, two = await p.all()
    for a in (one, two, one, two):
        async with (await p.get(a)).acquire() as con, con.transaction():
            row = await con.fetchrow("SELECT * FROM chat_rules")
            assert (row["chat_id"], row["note"]) == (a.id, f"з {a.id}"), dict(row)
    got = await asyncio.gather(*[(await p.get(a)).fetchval("SELECT note FROM chat_rules") for a in (one, two) * 10])
    assert got == ["з 1", "з 2"] * 10, got
    assert await (await p.user(1)).fetchval("SHOW search_path") == "u_1, public"
    # neither a failed query nor a cancelled one leaves its account to the next
    for spoil in ("SELECT nothing", "SET search_path = acc_1; SELECT pg_sleep(9)"):
        try:
            await asyncio.wait_for((await p.get(one)).execute(spoil), 0.3)
        except (asyncpg.UndefinedColumnError, TimeoutError):
            pass
        assert await (await p.get(two)).fetchval("SELECT note FROM chat_rules") == "з 2", spoil
    assert await pool.fetchval("SELECT count(*) FROM pg_stat_activity WHERE usename = 'mcp_app'") == 1
    await p.close()
    # all the services together leave the collector, with its process for each account, half of the server's connections
    limits = await pool.fetch("SELECT rolconnlimit FROM pg_roles WHERE rolname IN ('mcp_app', 'indexer_app', "
                              "'recognizer_app', 'admin_app', 'connector_app', 'courier_app', 'agent_ro')")
    assert min(r[0] for r in limits) > 0 and sum(r[0] for r in limits) <= int(await pool.fetchval("SHOW max_connections")) / 2, limits
    await pool.close()


async def directory_speed() -> None:
    """A person of the directory is found by username without reading everybody the account has met."""
    pool = await common.connect_db()
    await pool.execute("INSERT INTO people (id, name, username) SELECT g, 'x', 'User' || g FROM generate_series(1, 5000) g")
    await pool.execute("INSERT INTO directory (person_id, username, name) SELECT CASE WHEN g % 2 = 0 THEN g END, "
                       "CASE WHEN g % 2 = 1 THEN 'stranger' || g END, 'x' FROM generate_series(1, 40) g")
    await pool.execute("ANALYZE people; ANALYZE directory")
    for url, view in ((SQL_URL, "u_1.v_directory"), (ADM_URL, "acc_1.v_directory")):
        con = await asyncpg.connect(url)
        plan = "\n".join(r[0] for r in await con.fetch(f"EXPLAIN SELECT * FROM {view}"))
        assert "people_username" in plan and not re.search(r"Seq Scan on people\b", plan), plan
        await con.close()
    await pool.close()


async def shared_username() -> None:
    """A person written down by @username only is found while one person has it: whose it is after that nobody can tell."""
    pool = await common.connect_db()
    async with pool.acquire() as con, con.transaction():
        await schema.create_account(con, 1, 222, "Другий")
    await pool.execute("INSERT INTO directory (person_id, username, name) VALUES (NULL, 'boss', 'Керівник'), (300, 'old_name', 'Відомий')")

    async def found(view):
        return dict(await pool.fetch(f"SELECT name, person_id FROM {view}"))
    # both accounts have met the same person: still one
    for acc in ("acc_1", "acc_2"):
        await pool.execute(f"INSERT INTO {acc}.people (id, name, username) VALUES (100, 'Олег', 'Boss')")
    for view in ("acc_1.v_directory", "acc_2.v_directory", "u_1.v_directory"):
        assert await found(view) == {"Керівник": 100, "Відомий": 300}, view
    # another one has the username now, met in one of the accounts
    await pool.execute("INSERT INTO acc_1.people (id, name, username) VALUES (200, 'Ірина', 'boss')")
    assert await found("acc_1.v_directory") == {"Керівник": None, "Відомий": 300}
    assert await found("u_1.v_directory") == {"Керівник": None, "Відомий": 300}
    assert await found("acc_2.v_directory") == {"Керівник": 100, "Відомий": 300}
    # the last one known to have it
    await pool.execute("UPDATE acc_1.people SET username = NULL WHERE id = 100")
    assert await found("acc_1.v_directory") == {"Керівник": 200, "Відомий": 300}
    await pool.close()


OLD_VIEW = ("CREATE VIEW {0}.v_directory AS SELECT id, person_id, username, name, role, dept, team, alert, note FROM u_1.directory; "
            "GRANT SELECT ON {0}.v_directory TO mcp_app, admin_app, agent_ro")


async def groups_of_people() -> None:
    """The one department of a person becomes groups, once: what is changed in them later no start undoes. And who may touch them."""
    pool = await common.connect_db()
    # a database of the version before the groups
    await pool.execute("DROP VIEW acc_1.v_directory, u_1.v_directory; DROP TABLE u_1.people_group_members, u_1.people_groups; "
                       + "; ".join(OLD_VIEW.format(s) for s in ("acc_1", "u_1")))
    depts = ("Закупівлі", " закупівлі ", "ЗАКУПІВЛІ / Їжа\u200b", "Їжа/Напої", "", " / ", "Продажі  та\nмаркетинг", "Довга " * 13)
    await pool.executemany("INSERT INTO directory (name, dept) VALUES ($1, $2)", [(f"n{i}", d) for i, d in enumerate(depts)])

    async def seen(view="u_1.v_directory"):
        return [r[0] for r in await pool.fetch(f"SELECT groups FROM {view} ORDER BY id")]
    # a start that breaks after the groups were made leaves nothing of them
    broken = asyncpg.InsufficientPrivilegeError("stop")
    with patch.object(schema, "apply_user_views", side_effect=broken):
        try:
            await common.connect_db()
            raise AssertionError("must fail")
        except asyncpg.InsufficientPrivilegeError:
            pass
    assert await pool.fetchval("SELECT to_regclass('u_1.people_groups')") is None
    await (await common.connect_db()).close()
    want = [["Закупівлі"], ["Закупівлі"], ["Закупівлі", "Їжа"], ["Їжа/Напої"], [], [], ["Продажі та маркетинг"], [("Довга " * 13)[:59] + "…"]]
    assert await seen() == want and await seen("acc_1.v_directory") == want, await seen()
    assert [r[0] for r in await pool.fetch("SELECT dept FROM directory ORDER BY id")] == list(depts)   # for a return to that version
    # taken out of a group, a group deleted, another made: every start after it leaves that as it is
    await pool.execute("DELETE FROM people_group_members WHERE directory_id = 1")
    await pool.execute("DELETE FROM people_groups WHERE name = 'Їжа'")
    await pool.execute("INSERT INTO people_groups (name, key) VALUES ('Нова', 'нова')")
    await (await common.connect_db()).close()
    assert await seen() == [[], ["Закупівлі"], ["Закупівлі"], *want[3:]], await seen()
    assert await pool.fetchval("SELECT count(*) FROM people_groups WHERE name IN ('Їжа', 'Нова')") == 1
    # one name whatever its case is one group; a person who is gone leaves none behind
    try:
        await pool.execute("INSERT INTO people_groups (name, key) VALUES ('НОВА', 'нова')")
        raise AssertionError("two groups of one name")
    except asyncpg.UniqueViolationError:
        pass
    await pool.execute("DELETE FROM directory WHERE id = 2")
    assert await pool.fetchval("SELECT count(*) FROM people_group_members WHERE directory_id = 2") == 0

    async def may(role, table):
        return {p for p in ("SELECT", "INSERT", "UPDATE", "DELETE") if await pool.fetchval("SELECT has_table_privilege($1, $2, $3)", role, table, p)}
    for role in ("mcp_app", "admin_app", "agent_ro", "indexer_app", "recognizer_app", "connector_app", "courier_app"):
        ours = role in ("mcp_app", "admin_app")
        assert await may(role, "u_1.people_groups") == ({"SELECT", "INSERT", "UPDATE", "DELETE"} if ours else set()), role
        assert await may(role, "u_1.people_group_members") == ({"SELECT", "INSERT", "DELETE"} if ours else set()), role
        assert ("DELETE" in await may(role, "u_1.directory")) == ours, role   # to undo an addition
        for view, readers in (("acc_1.v_directory", ("mcp_app", "admin_app")), ("u_1.v_directory", ("mcp_app", "agent_ro"))):
            assert await may(role, view) == ({"SELECT"} if role in readers else set()), (role, view)
    ro = await asyncpg.connect(SQL_URL)
    assert await ro.fetchval("SELECT count(*) FROM v_directory WHERE 'Закупівлі' = ANY(groups)") == 1
    for table in ("people_groups", "people_group_members"):
        await denied(ro, f"SELECT * FROM {table}")
    await ro.close()
    await pool.close()


async def writing_at_once() -> None:
    """A chat where the owner confirmed each message in the version before is not one where agents write at once, and no agent puts one there."""
    pool = await common.connect_db()
    await pool.execute("CREATE TABLE acc_1.writable_chats (chat_id bigint PRIMARY KEY, title text NOT NULL DEFAULT ''); INSERT INTO acc_1.writable_chats VALUES (5)")
    await (await common.connect_db()).close()
    assert await pool.fetchval("SELECT count(*) FROM acc_1.direct_chats") == 0
    may = {role: {p for p in ("SELECT", "INSERT", "UPDATE", "DELETE") if await pool.fetchval("SELECT has_table_privilege($1, 'acc_1.direct_chats', $2)", role, p)}
           for role in ("mcp_app", "agent_ro", "indexer_app", "recognizer_app", "connector_app", "courier_app", "admin_app")}
    assert may == {"mcp_app": {"SELECT"}, "agent_ro": set(), "indexer_app": set(), "recognizer_app": set(), "connector_app": set(), "courier_app": set(),
                   "admin_app": {"SELECT", "INSERT", "UPDATE", "DELETE"}}, may
    await pool.execute("DROP TABLE acc_1.writable_chats")
    await pool.close()


async def connected_apps() -> None:
    """Only the panel gives an app access, and only as a code. The server makes tokens of it and takes access away, and never gives it.
    The courier sees nothing but the addresses it goes to, what it posts there, and which messages wake an app: numbers and time."""
    pool = await common.connect_db()
    adm, mcp, ro = [await asyncpg.connect(url) for url in (ADM_URL, MCP_URL, SQL_URL)]
    grant = await adm.fetchval("INSERT INTO core.app_grants (client_id, name, redirect_host, resource) VALUES ('https://a.example/c', 'А', 'a.example', "
                               "'https://mcp.example/mcp') RETURNING id")
    await adm.execute("INSERT INTO core.app_tokens (hash, grant_id, redirect_uri, challenge, expires_at) VALUES ('\\x01', $1, 'https://a.example/b', 'c', now())", grant)
    assert await pool.fetchval("SELECT kind FROM core.app_tokens") == "code"
    for q in ("INSERT INTO core.app_tokens (hash, grant_id, kind, expires_at) VALUES ('\\x02', 1, 'access', now())", "SELECT hash FROM core.app_tokens",
              "UPDATE core.app_tokens SET used_at = NULL", "UPDATE core.app_grants SET resource = ''", "UPDATE core.app_clients SET document = ''"):
        await denied(adm, q)
    await mcp.execute("INSERT INTO core.app_tokens (hash, grant_id, kind, expires_at) VALUES ('\\x02', $1, 'access', now())", grant)
    await mcp.execute("UPDATE core.app_tokens SET used_at = now(); UPDATE core.app_grants SET used_at = now()")
    for q in ("INSERT INTO core.app_grants (client_id, name, redirect_host, resource) VALUES ('', '', '', '')", "UPDATE core.app_grants SET resource = ''",
              "UPDATE core.app_tokens SET grant_id = 1", "UPDATE core.app_tokens SET expires_at = now()", "SELECT * FROM core.app_clients"):
        await denied(mcp, q)
    for q in ("SELECT * FROM core.app_clients", "SELECT * FROM core.app_grants", "SELECT * FROM core.app_tokens"):
        await denied(ro, q)
    # what wakes an app: the server asks for it, the courier alone says that the address wants it, and reads the secret; the panel looks on
    await mcp.execute("INSERT INTO core.app_events (id, grant_id, url, chat_id, secret, expires_at) VALUES ('sub_a', $1, 'https://a.example/e', NULL, 'whsec_x', now())", grant)
    await mcp.execute("UPDATE core.app_events SET secret = 'whsec_y', created_at = now(), expires_at = now() + interval '1 hour'")
    for q in ("SELECT secret FROM core.app_events", "UPDATE core.app_events SET verified_at = now()", "UPDATE core.app_events SET url = ''", "UPDATE core.app_events SET chat_id = 1",
              "INSERT INTO core.app_events (id, grant_id, url, secret, expires_at, verified_at) VALUES ('sub_b', 1, '', '', now(), now())",
              "SELECT * FROM core.app_deliveries", "INSERT INTO acc_1.wake_chats (chat_id) VALUES (1)", "DELETE FROM acc_1.wake_chats"):
        await denied(mcp, q)
    for q in ("SELECT secret FROM core.app_events", "UPDATE core.app_events SET expires_at = now()", "DELETE FROM core.app_events", "SELECT * FROM core.app_deliveries",
              "SELECT * FROM acc_1.wake_messages"):
        await denied(adm, q)
    for q in ("SELECT * FROM core.app_events", "SELECT * FROM core.app_deliveries", "SELECT * FROM wake_chats", "SELECT * FROM acc_1.wake_messages"):
        await denied(ro, q)
    await pool.execute("INSERT INTO chats (id, title, enabled) VALUES (5, 'Чат', true), (6, 'Інший', true), (7, 'Закритий', true); INSERT INTO closed_chats (chat_id) VALUES (7); "
                       "INSERT INTO messages (chat_id, msg_id, date, text, out, deleted) SELECT c, n, now() - interval '1 hour' * (n = 4)::int, 'слова', n = 2, n = 3 "
                       "FROM unnest('{5,6,7}'::bigint[]) c, generate_series(1, 4) n")
    await adm.execute("INSERT INTO acc_1.wake_chats (chat_id, title, at) VALUES (5, 'Чат', now() - interval '1 minute'), (7, 'Закритий', now() - interval '1 minute')")
    await adm.execute("INSERT INTO core.app_clients (client_id) VALUES ('https://a.example/c')")
    async with pool.acquire() as con:
        await con.execute("SET ROLE courier_app")
        assert await con.fetchval("UPDATE core.app_clients SET document = '{}', error = '' RETURNING client_id") == "https://a.example/c"
        assert await con.fetchval("UPDATE core.app_events SET verified_at = now(), error = '' RETURNING secret") == "whsec_y"
        # neither his own words, nor what was deleted or written before, nor another chat, nor a closed one
        assert [tuple(r)[:2] for r in await con.fetch("SELECT * FROM acc_1.wake_messages")] == [(5, 1)] and len(await con.fetch("SELECT id, enabled FROM core.accounts")) >= 1
        await con.execute("INSERT INTO core.app_deliveries (sub_id, account_id, chat_id, msg_id, at) VALUES ('sub_a', 1, 5, 1, now())")
        for q in ("UPDATE core.app_events SET url = ''", "UPDATE core.app_events SET secret = ''", "UPDATE core.app_events SET expires_at = now()", "SELECT client_id FROM core.app_grants",
                  "INSERT INTO core.app_events (id, grant_id, url, secret, expires_at) VALUES ('sub_b', 1, '', '', now())", "SELECT * FROM acc_1.messages",
                  "SELECT * FROM acc_1.v_messages", "SELECT * FROM acc_1.wake_chats", "SELECT * FROM u_1.closed_chats", "SELECT name FROM core.accounts"):
            await denied(con, q)
        for q in ("SELECT * FROM core.app_grants", "SELECT * FROM core.app_tokens", "SELECT * FROM core.accounts", "SELECT * FROM core.sessions", "SELECT * FROM core.users",
                  "SELECT * FROM acc_1.chats", "SELECT * FROM u_1.directory", "UPDATE core.app_clients SET client_id = ''", "DELETE FROM core.app_clients",
                  "INSERT INTO core.app_clients (client_id) VALUES ('https://b.example/c')"):
            await denied(con, q)
        await con.execute("RESET ROLE")
    assert not await pool.fetch("SELECT r, t FROM unnest(ARRAY['agent_ro', 'indexer_app', 'recognizer_app', 'connector_app']) r, unnest(ARRAY['app_clients', "
                                "'app_grants', 'app_tokens', 'app_events', 'app_deliveries']) t WHERE has_any_column_privilege(r, 'core.' || t, 'SELECT, INSERT, UPDATE') OR has_table_privilege(r, 'core.' || t, 'DELETE')")
    # taken away: the tokens go with it, whoever does it
    assert await adm.fetchval("DELETE FROM core.app_grants RETURNING id") == grant and await pool.fetchval("SELECT count(*) FROM core.app_tokens") == 0
    assert await pool.fetchval("SELECT (SELECT count(*) FROM core.app_events) + (SELECT count(*) FROM core.app_deliveries)") == 0
    await pool.execute("DELETE FROM messages; DELETE FROM chats WHERE id IN (5, 6, 7); DELETE FROM closed_chats; DELETE FROM wake_chats")
    for con in (adm, mcp, ro):
        await con.close()
    await pool.close()


async def files_to_send() -> None:
    """The server of the tools puts a file there and neither reads it back nor puts another in its place. The panel gets the one file of
    a request that waits, by the number of that request."""
    from reader import outgoing
    pool = await common.connect_db()
    mcp, adm = await asyncpg.connect(MCP_URL), await asyncpg.connect(ADM_URL)
    held = await outgoing.keep(mcp, b"%PDF-1")
    assert await outgoing.keep(mcp, b"%PDF-1") == await outgoing.known(mcp, held["sha256"]) == held
    for q in ("SELECT data FROM outgoing", "SELECT * FROM outgoing", "UPDATE outgoing SET data = '1'", "UPDATE outgoing SET head = 'x'", "UPDATE outgoing SET sha256 = 'x'",
              "INSERT INTO outgoing (sha256, at, size, looks, head, data) VALUES ('x', now() + interval '9 years', 1, '', '', '1')", "SELECT waiting_file(1)"):
        await denied(mcp, q)
    for q in ("SELECT data FROM outgoing", "INSERT INTO outgoing (sha256, size, looks, head, data) VALUES ('x', 1, '', '', '1')", "UPDATE outgoing SET data = '1'"):
        await denied(adm, q)
    others = await pool.fetch("SELECT r FROM unnest(ARRAY['agent_ro', 'indexer_app', 'recognizer_app', 'connector_app', 'courier_app']) r WHERE has_any_column_privilege(r, 'u_1.outgoing', "
                              "'SELECT, INSERT, UPDATE') OR has_table_privilege(r, 'u_1.outgoing', 'DELETE') OR has_function_privilege(r, 'u_1.waiting_file(bigint)', 'EXECUTE')")
    assert not others, others

    async def ask(payload: str, kind: str = "send", ago: int = 0) -> int:
        return await pool.fetchval("INSERT INTO requests (account_id, kind, payload, at) VALUES (1, $1, $2, now() - make_interval(hours => $3)) RETURNING id", kind, payload, ago)
    named = '{"sha256": "%s"}' % held["sha256"]
    n = await ask(named)
    assert await adm.fetchval("SELECT waiting_file($1)", n) == b"%PDF-1"
    for other in (await ask(named + " ", ago=25), await ask(named, "edit"), await ask('{"text": "%s"}' % held["sha256"]), 404):
        assert await adm.fetchval("SELECT waiting_file($1)", other) is None, other
    await pool.execute("DELETE FROM requests WHERE id <> $1", n)
    async with adm.transaction():   # as confirm.decide() of the panel does
        await adm.execute("UPDATE requests SET status = 'approved' WHERE id = $1", n)
        await outgoing.drop(adm, named)
    assert await adm.fetchval("SELECT waiting_file($1)", n) is None and await pool.fetchval("SELECT count(*) FROM outgoing") == 1, "it is being sent"
    # one that is being asked for at this very moment is not lost with the request before it
    async with mcp.transaction():
        await outgoing.known(mcp, held["sha256"])
        await adm.execute("UPDATE requests SET status = 'declined' WHERE id = $1", n)

        async def drop():
            async with adm.transaction():
                await outgoing.drop(adm, named)
        going = asyncio.ensure_future(drop())
        await asyncio.sleep(0.3)
        assert not going.done()
        n = await mcp.fetchval("INSERT INTO requests (account_id, kind, payload) VALUES (1, 'send', $1) RETURNING id", named)
    await going
    assert await adm.fetchval("SELECT waiting_file($1)", n) == b"%PDF-1"
    await adm.execute("UPDATE requests SET status = 'declined' WHERE id = $1", n)
    await drop()
    assert await pool.fetchval("SELECT count(*) FROM outgoing") == 0
    for con in (mcp, adm):
        await con.close()
    await pool.close()


async def deleted_items() -> None:
    """What the digest made of a message goes out of the agent's sight together with the message."""
    pool = await common.connect_db()
    await pool.execute("INSERT INTO chats (id, title, enabled) VALUES (5, 'Чат', true)")
    await pool.execute("INSERT INTO messages (chat_id, msg_id, date, text, deleted) VALUES (5, 1, now(), '', true), "
                       "(5, 2, now(), 'є', false)")
    await pool.execute("INSERT INTO items (chat_id, msg_id, kind, text) SELECT 5, g, 'task', 'зробити ' || g FROM generate_series(1, 3) g")
    con = await asyncpg.connect(SQL_URL)
    # 3: its message is past the storage period, not deleted
    assert [r[0] for r in await con.fetch("SELECT text FROM v_items ORDER BY msg_id")] == ["зробити 2", "зробити 3"]
    await con.close()
    await pool.close()


async def migrated(want: dict) -> None:
    from reader import migrate
    con = await legacy()
    assert await schema.pending(con)
    try:
        await common.connect_db()
        raise AssertionError("must refuse")
    except schema.MigrationPending as e:
        assert "python -m reader migrate" in str(e)
    for s in ("core", "u_1", "acc_1"):   # a service started on the old database creates nothing
        assert await con.fetchval("SELECT count(*) FROM information_schema.schemata WHERE schema_name = $1", s) == 0, s
    report = await migrate.migrate(con)
    assert report["messages"] == 5 and report["directory"] == 1 and report["chats"] == 2, report
    assert report["settings"] == 2 and report["user_settings"] == 1, report
    assert await con.fetchval("SELECT count(*) FROM acc_1.messages") == 5
    assert await con.fetchval("SELECT count(*) FROM u_1.directory") == 1
    assert await con.fetchval("SELECT value FROM u_1.user_settings WHERE key='quiet_from'") == "22"
    assert await con.fetchval("SELECT value FROM acc_1.settings WHERE key='poll_sec'") == "300"
    assert await con.fetchval("SELECT count(*) FROM acc_1.settings WHERE key='quiet_from'") == 0
    assert await con.fetchval("SELECT count(*) FROM u_1.user_settings WHERE key='poll_sec'") == 0
    assert await migrate.migrate(con) == {}
    assert not await schema.pending(con)

    # public keeps only num(), dt() and the extension
    left = await con.fetch("SELECT c.relname FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace "
                           "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype = 'e')")
    assert not left, left
    fns = {r[0] for r in await con.fetch(
        "SELECT p.proname FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace "
        "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')")}
    assert fns == {"num", "dt"}, fns
    assert await con.fetchval("SELECT extnamespace::regnamespace::text FROM pg_extension WHERE extname = 'pg_trgm'") \
        == "public"
    # functions with the rights of the owner run in the account's schemas, not in public
    cfgs = {r[0]: r[1] for r in await con.fetch(
        "SELECT proname, proconfig FROM pg_proc WHERE prosecdef AND pronamespace = 'acc_1'::regnamespace")}
    assert set(cfgs) == {"request_rules_refresh", "indexer_heartbeat", "recognizer_report"}, cfgs
    assert all(c == ["search_path=acc_1, u_1, pg_temp"] for c in cfgs.values()), cfgs

    pool = await common.connect_db()
    # the layout, the grants and the functions are exactly those of a fresh database
    async with pool.acquire() as c:
        same(want, await snapshot(c))
    # the views of the account see the moved tables of the user
    assert await pool.fetchval("SELECT count(*) FROM v_messages") == 3
    assert tuple(await pool.fetchrow("SELECT name, groups FROM v_directory")) == ("Богдан", ["Каса", "Склад"])

    # the sequences continue, the service roles still do their jobs
    mcp = await asyncpg.connect(MCP_URL)
    assert await mcp.fetchval("SELECT count(*) FROM acc_1.messages") == 5
    await mcp.execute("INSERT INTO directory (name) VALUES ('Після міграції')")
    assert await mcp.fetchval("SELECT max(id) FROM directory") == 2
    await mcp.execute("INSERT INTO decisions (decided_on, topic, text) VALUES (current_date, 'т', 'р')")
    assert await mcp.fetchval("SELECT max(id) FROM decisions") == 2
    await mcp.execute("INSERT INTO audit (text) VALUES ('нове')")
    # an agent can neither write as the owner, nor hide a change from him, nor rewrite the journal
    for q in ("INSERT INTO audit (text, made_by) VALUES ('x', 'owner')", "INSERT INTO audit (text, sent_at) VALUES ('x', now())",
              "UPDATE audit SET text = ''", "UPDATE audit SET sent_at = now()", "DELETE FROM audit"):
        await denied(mcp, q)
    await mcp.execute("INSERT INTO tool_calls (tool) VALUES ('who')")
    await mcp.execute("SELECT request_rules_refresh()")
    await mcp.close()
    assert await pool.fetchval("SELECT max(id) FROM audit") == 2
    assert await pool.fetchval("SELECT max(id) FROM tool_calls") == 2
    assert await pool.fetchval("SELECT value FROM acc_1.state WHERE key = 'rules_changed'") == "1"
    assert await pool.fetchval("INSERT INTO items (chat_id, msg_id, kind, text) VALUES ($1, 2, 'task', 'x') "
                               "RETURNING id", CHAT) == 2

    ro = await asyncpg.connect(SQL_URL)
    assert await ro.fetchval("SELECT count(*) FROM v_messages") == 3
    assert await ro.fetchval("SELECT count(*) FROM v_directory") == 2
    for q in ("SELECT * FROM core.users", "SELECT * FROM messages", "SELECT * FROM directory"):
        await denied(ro, q)
    await ro.close()

    idx = await asyncpg.connect(IDX_URL)
    assert len(await idx.fetch("SELECT chat_id, msg_id, media_path, media_status FROM messages "
                               "WHERE media_status = 'stored'")) == 3
    await denied(idx, "SELECT text FROM messages")
    await idx.execute("SELECT indexer_heartbeat()")
    await idx.close()

    # nor what a message has besides its text: only the MCP server and the collector read that
    assert not await con.fetch("SELECT r, c FROM unnest(ARRAY['indexer_app', 'admin_app', 'recognizer_app']) r, unnest(ARRAY['text', 'quote', 'links', "
                               "'reactions']) c WHERE has_column_privilege(r, 'acc_1.messages', c, 'SELECT, INSERT, UPDATE')")

    adm = await asyncpg.connect(ADM_URL)
    assert await adm.fetchval("SELECT value FROM v_admin_state WHERE key = 'heartbeat'") == "ok"
    await denied(adm, "SELECT text FROM messages")
    await adm.close()
    await pool.close()
    await con.close()


async def atomic() -> None:
    """A migration that fails half way leaves the old database as it was."""
    from reader import migrate
    con = await legacy()
    await con.execute("CREATE SCHEMA acc_1; CREATE TABLE acc_1.chats (id int)")
    try:
        await migrate.migrate(con)
        raise AssertionError("must fail")
    except asyncpg.DuplicateTableError as e:   # moving chats into acc_1, after the user's tables were moved
        assert "chats" in str(e), e
    assert await con.fetchval("SELECT count(*) FROM public.messages") == 5
    assert await con.fetchval("SELECT count(*) FROM public.directory") == 1
    for s in ("core", "u_1"):
        assert await con.fetchval("SELECT count(*) FROM information_schema.schemata WHERE schema_name = $1", s) == 0, s
    assert await con.fetchval("SELECT count(*) FROM pg_proc WHERE proname = 'request_rules_refresh' "
                              "AND pronamespace = 'public'::regnamespace") == 1
    await con.close()


async def unknown() -> None:
    """An object in public the migration does not know stops it before anything changes."""
    from reader import migrate
    con = await legacy()
    await con.execute("CREATE TABLE public.notes (x int); CREATE FUNCTION public.mine() RETURNS int LANGUAGE sql "
                      "AS 'SELECT 1'")
    try:
        await migrate.migrate(con)
        raise AssertionError("must fail")
    except migrate.MigrationError as e:
        assert "notes" in str(e) and "mine" in str(e), e
    assert await con.fetchval("SELECT count(*) FROM public.messages") == 5
    for s in ("core", "u_1", "acc_1"):
        assert await con.fetchval("SELECT count(*) FROM information_schema.schemata WHERE schema_name = $1", s) == 0, s
    await con.close()


async def cli() -> None:
    """migrate --check: 0 when nothing is to do, 3 when the database is in the old format."""
    async def run(*args) -> tuple[int, str]:
        p = await asyncio.create_subprocess_exec(sys.executable, "-m", "reader", "migrate", *args, cwd=ROOT,
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await p.communicate()
        return p.returncode, out.decode()
    con = await legacy()
    await con.close()
    assert (await run("--check"))[0] == 3
    code, out = await run()
    assert code == 0 and "messages: 5" in out, out
    assert (await run("--check"))[0] == 0
    code, out = await run()
    assert code == 0 and "не потрібна" in out, out


async def keys_section() -> None:
    """keygen: the offline copy of master.key alone is enough to go on; a damaged key file is said to be damaged."""
    async def keygen(folder: Path) -> tuple[int, str]:
        p = await asyncio.create_subprocess_exec(sys.executable, "-m", "reader", "keygen", "--dir", str(folder), cwd=ROOT,
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        out, _ = await p.communicate()
        return p.returncode, out.decode()
    d = Path(tempfile.mkdtemp())
    pub, key = d / "master.pub", d / "master.key"
    assert (await keygen(d))[0] == 0
    was, private = pub.read_bytes(), key.read_bytes()
    pub.unlink()
    code, out = await keygen(d)
    assert code == 0 and "master.pub" in out and "нічого не змінено" not in out, out
    assert pub.read_bytes() == was and key.read_bytes() == private and pub.stat().st_mode & 0o777 == 0o644
    code, out = await keygen(d)
    assert code == 0 and "нічого не змінено" in out, out
    pub.unlink()
    key.write_text("garbage")
    code, out = await keygen(d)
    assert code == 1 and "Traceback" not in out and "master.key" in out and not pub.exists(), out
    key.write_bytes(private)

    # Notepad puts a mark at the start of the file
    pub.write_bytes(was)
    token = crypto.seal(b"x", pub)
    for path in (pub, key):
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    for call in (lambda: crypto.seal(b"x", pub), lambda: crypto.unseal(token, key)):
        try:
            call()
            raise AssertionError("a key file with a mark must be refused")
        except crypto.CryptoError as e:
            assert str(e) == "пошкоджено", e


async def config_section() -> None:
    """A secret put into the variable of a number by mistake stops the start and stays out of the log."""
    for name in ("TG_API_ID", "OWNER_ID"):
        for value, ok in (("0123456789abcdef0123456789abcdef", False), (" 12345 ", True), ("", True)):
            p = await asyncio.create_subprocess_exec(sys.executable, "-c", "import reader.config", cwd=ROOT,
                                                     env=os.environ | {name: value},
                                                     stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            out = (await p.communicate())[0].decode()
            assert (p.returncode == 0) == ok, out
            assert ok or name in out and value not in out, out


async def sessions_section() -> None:
    """The Telegram session lives sealed in core.sessions: imported from the files, unsealed only with the key."""
    from reader import sessions
    pool = await common.connect_db()
    d = Path(tempfile.mkdtemp())
    k = Path(tempfile.mkdtemp())
    crypto.generate_keypair(k)
    assert await sessions.import_files(pool, 1, d, k / "master.pub") == "none"
    assert await sessions.load_session(pool, 1, k / "master.key") is None
    # a plain file that holds no session is not taken: said once for each content, and a good one still gets in
    for bad in (b"not a session at all", tg("LEGACY")[:-8], b"SQLite format 3\x00\xff"):
        await common.set_state(pool, "alert:collector:key", "")
        (d / "session").write_bytes(bad)
        assert await sessions.import_or_alert(pool, 1, d, k) is True, bad
        assert await sessions.open_session(pool, 1, k) == (None, True), bad   # the child leaves that alert alone
        assert "Файл сесії Telegram (session) пошкоджено" in (await common.get_state(pool, "alert:collector:key"))["value"], bad
        await common.set_state(pool, "alert:collector:key", "")   # delivered
        assert await sessions.import_or_alert(pool, 1, d, k) is True
        assert (await common.get_state(pool, "alert:collector:key"))["value"] == "", bad
    legacy_session = tg("LEGACY").decode()
    (d / "session").write_text(legacy_session + "\n")
    assert await sessions.import_files(pool, 1, d, k / "master.pub") == "legacy"
    assert await sessions.load_session(pool, 1, k / "master.key") == legacy_session
    assert legacy_session not in await pool.fetchval("SELECT sealed FROM core.sessions WHERE account_id = 1")
    assert await sessions.import_files(pool, 1, d, k / "master.pub") == "none"   # a row exists: legacy is not redone
    (d / "session.sealed").write_text(crypto.seal(b"new-session", k / "master.pub"))
    assert await sessions.import_files(pool, 1, d, k / "master.pub") == "sealed"
    assert await sessions.import_files(pool, 1, d, k / "master.pub") == "none"   # same file: nothing to do
    assert await sessions.load_session(pool, 1, k / "master.key") == "new-session"
    (d / "session.sealed").write_text(crypto.seal(b"newer-session", k / "master.pub"))
    assert await sessions.import_files(pool, 1, d, k / "master.pub") == "sealed"   # a different file replaces the row
    assert await sessions.load_session(pool, 1, k / "master.key") == "newer-session"
    k2 = Path(tempfile.mkdtemp())
    crypto.generate_keypair(k2)
    try:
        await sessions.load_session(pool, 1, k2 / "master.key")
        raise AssertionError("wrong key")
    except crypto.CryptoError:
        pass
    assert await common.get_state(pool, "alert:collector") is None or not (await common.get_state(
        pool, "alert:collector"))["value"]
    assert await sessions.open_session(pool, 1, k2) == (None, True)
    assert "розшифрувати" in (await common.get_state(pool, "alert:collector:key"))["value"]
    assert await sessions.open_session(pool, 1, k) == ("newer-session", False)
    assert (await common.get_state(pool, "alert:collector:key"))["value"] == ""   # the key is back: no longer true
    assert await sessions.open_session(pool, 1, k2) == (None, True)
    # a bad session.sealed neither raises nor replaces the working session
    await pool.execute("DELETE FROM state WHERE key = 'alert:collector'")
    for bad in (b"garbage", b"", b"\xff\xfe", b"v1:deadbeef:AAAA", b"v1:" + crypto.key_id(
            (k2 / "master.pub").read_text().strip()).encode() + b":AAAA"):
        (d / "session.sealed").write_bytes(bad)
        assert await sessions.import_files(pool, 1, d, k / "master.pub") == "invalid", bad
        assert await sessions.load_session(pool, 1, k / "master.key") == "newer-session", bad
    assert "пошкоджено" in (await common.get_state(pool, "alert:collector:file"))["value"]
    assert (await common.get_state(pool, "alert:collector:key"))["value"]   # the one about the key waits as well
    await common.set_state(pool, "alert:collector:file", "")   # delivered: the same file is not reported again
    assert await sessions.import_files(pool, 1, d, k / "master.pub") == "invalid"
    assert (await common.get_state(pool, "alert:collector:file"))["value"] == ""
    # the right key id and valid base64, but a damaged payload: with the private key it is tried and rejected
    kid = crypto.key_id((k / "master.pub").read_text().strip())
    damaged = f"v1:{kid}:" + base64.b64encode(os.urandom(96)).decode()
    (d / "session.sealed").write_text(damaged)
    assert await sessions.import_files(pool, 1, d, k / "master.pub", k / "master.key") == "invalid"
    assert await sessions.load_session(pool, 1, k / "master.key") == "newer-session"
    # opens, but Telethon cannot work with what is inside
    await common.set_state(pool, "alert:collector:file", "")
    for bad in (b"", b"not a session", b"1", b"1AAAA", b"2" + tg("X")[1:], tg("X")[:-8], "сесія".encode()):
        (d / "session.sealed").write_text(crypto.seal(bad, k / "master.pub"))
        assert await sessions.import_files(pool, 1, d, k / "master.pub", k / "master.key") == "invalid", bad
        assert await sessions.load_session(pool, 1, k / "master.key") == "newer-session", bad
    assert (await common.get_state(pool, "alert:collector:file"))["value"] == sessions.BAD_FILE_ALERT[1]
    assert await sessions.import_or_alert(pool, 1, d, k) is True
    assert await sessions.load_session(pool, 1, k / "master.key") == "newer-session"
    # a login with the old session keeps that alert (the notifier delivers and clears it); other alerts go
    await sessions.clear_login_alert(pool)
    assert "пошкоджено" in (await common.get_state(pool, "alert:collector:file"))["value"]
    await common.raise_alert(pool, sessions.NO_KEY_ALERT[1], "key")
    assert "пошкоджено" in (await common.get_state(pool, "alert:collector:file"))["value"]
    await sessions.clear_login_alert(pool)
    assert (await common.get_state(pool, "alert:collector:key"))["value"] == ""
    # which alert survives: the key one is not overwritten by the generic one. The supervisor imports the files,
    # the account's child process only opens the session.
    async def prepare(data_dir: Path, key_dir: Path) -> tuple:
        await sessions.import_or_alert(pool, 1, data_dir, key_dir)
        return await sessions.open_session(pool, 1, key_dir)
    d2 = Path(tempfile.mkdtemp())
    await pool.execute("DELETE FROM core.sessions")
    await pool.execute("DELETE FROM state WHERE key LIKE 'alert:collector%'")
    assert await prepare(d2, k) == (None, False)   # genuinely no session: caller alerts
    assert await common.get_state(pool, "alert:collector") is None
    (d2 / "session").write_text(legacy_session)
    assert await prepare(d2, k) == (legacy_session, False)
    assert await prepare(d2, k2) == (None, True)   # row sealed with another key
    assert "розшифрувати" in (await common.get_state(pool, "alert:collector:key"))["value"]
    d3 = Path(tempfile.mkdtemp())
    await pool.execute("DELETE FROM core.sessions")
    await pool.execute("DELETE FROM state WHERE key LIKE 'alert:collector%'")
    (d3 / "session").write_text(legacy_session)
    assert await sessions.import_or_alert(pool, 1, d3, d3) is True   # no public key to seal with
    assert await sessions.open_session(pool, 1, d3) == (None, True)   # the child keeps the supervisor's alert
    assert "розшифрувати" in (await common.get_state(pool, "alert:collector:key"))["value"]
    d4 = Path(tempfile.mkdtemp())
    (d4 / "session.sealed").write_bytes(b"garbage")
    assert await sessions.import_or_alert(pool, 1, d4, k) is True
    assert await sessions.open_session(pool, 1, k) == (None, True)
    # an alert already delivered, or of another kind, does not hold back "not logged in"
    text = (await common.get_state(pool, "alert:collector:file"))["value"]
    await pool.execute("DELETE FROM state WHERE key LIKE 'alert:collector%'")
    assert await sessions.open_session(pool, 1, k) == (None, False)
    await common.raise_alert(pool, "Потрібен новий вхід")
    assert await sessions.open_session(pool, 1, k) == (None, False)
    await common.raise_alert(pool, text, "file")
    assert "пошкоджено" in (await common.get_state(pool, "alert:collector:file"))["value"]
    # master.pub not readable as a key (binary, or a directory docker made in place of a missing file)
    for make in (lambda p: p.write_bytes(b"\xff\xfe\x00binary"), lambda p: p.mkdir()):
        k5, d5 = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        make(k5 / "master.pub")
        await pool.execute("DELETE FROM core.sessions")
        await pool.execute("DELETE FROM state WHERE key LIKE 'alert:collector%'")
        (d5 / "session").write_text(legacy_session)
        assert await sessions.import_or_alert(pool, 1, d5, k5) is True
        assert "розшифрувати" in (await common.get_state(pool, "alert:collector:key"))["value"]
        (d5 / "session.sealed").write_text(crypto.seal(b"new-session", k / "master.pub"))
        assert await sessions.import_files(pool, 1, d5, k5 / "master.pub") == "sealed"   # only the shape is checked
    await pool.close()


async def supervisor_section() -> None:
    """One child process per account: files of the single-owner layout move under acc_1, restarts back off, the
    child works in its account's schemas and records who it logged in as, SIGTERM reaches the children."""
    from reader import collect, supervisor
    root = Path(tempfile.mkdtemp()); (root / "-1001").mkdir(); (root / "-1001" / "7.xlsx").write_bytes(b"x")
    assert supervisor.move_legacy_media(root, 1) == 1
    assert (root / "acc_1" / "-1001" / "7.xlsx").read_bytes() == b"x"
    assert supervisor.move_legacy_media(root, 1) == 0
    assert supervisor.move_legacy_media(root / "missing", 1) == 0
    # readers see acc_1 only complete: the entries gather in .acc_1.moving, which becomes acc_1 in one rename
    root = Path(tempfile.mkdtemp())
    for chat in ("-1001", "-1002"):
        (root / chat).mkdir(); (root / chat / "1.pdf").write_bytes(b"p")
    renames = []
    real_rename = supervisor.os.rename
    supervisor.os.rename = lambda a, b: (renames.append((Path(a).name, Path(b).parent.name, Path(b).name)),
                                         real_rename(a, b))
    try:
        assert supervisor.move_legacy_media(root, 1) == 2
    finally:
        supervisor.os.rename = real_rename
    assert renames == [("-1001", ".acc_1.moving", "-1001"), ("-1002", ".acc_1.moving", "-1002"),
                       (".acc_1.moving", root.name, "acc_1")], renames
    assert sorted(x.name for x in root.iterdir()) == ["acc_1"]
    # a crash halfway: the temp folder is finished on the next start
    root = Path(tempfile.mkdtemp())
    (root / ".acc_1.moving" / "-1001").mkdir(parents=True); (root / "-1002").mkdir()
    assert supervisor.move_legacy_media(root, 1) == 1
    assert sorted(x.name for x in (root / "acc_1").iterdir()) == ["-1001", "-1002"]
    assert sorted(x.name for x in root.iterdir()) == ["acc_1"]
    # acc_1 exists (a re-run): the rest goes straight in; a taken name is left in place, not overwritten
    (root / "-1003").mkdir(); (root / "-1001").mkdir(); (root / "-1001" / "keep").write_bytes(b"old")
    (root / "acc_9").mkdir()
    skipped = []
    assert supervisor.move_legacy_media(root, 1, skipped) == 1
    assert skipped == ["-1001"] and (root / "-1001" / "keep").exists() and (root / "acc_1" / "-1003").is_dir()
    assert (root / "acc_9").is_dir() and not (root / "acc_1" / "acc_9").exists()
    # a fresh install: nothing to move, no folder made here (the supervisor makes acc_<id> for each account)
    root = Path(tempfile.mkdtemp())
    assert supervisor.move_legacy_media(root, 1) == 0 and not list(root.iterdir())

    assert [supervisor.next_delay(n) for n in (0, 1, 2, 3, 20)] == [0, 5, 10, 20, 900]

    pool = await common.connect_db()
    assert await supervisor.enabled_accounts(pool) == [1]
    await supervisor.report_skipped(pool, ["-1001"])
    assert await common.get_state(pool, "media:skipped") is not None
    await pool.execute("UPDATE state SET updated_at = '2000-01-01' WHERE key = 'media:skipped'")
    await supervisor.report_skipped(pool, ["-1001"])   # the same list: nothing new to say
    assert (await common.get_state(pool, "media:skipped"))["updated_at"].year == 2000
    assert await pool.fetchval("SELECT value FROM v_admin_state WHERE key = 'media:skipped'") == '["-1001"]'
    await supervisor.report_skipped(pool, [])   # sorted out by hand: no longer a problem
    assert await common.get_state(pool, "media:skipped") is None
    await pool.execute("UPDATE core.accounts SET enabled = false WHERE id = 1")
    assert await supervisor.enabled_accounts(pool) == []
    await pool.execute("UPDATE core.accounts SET enabled = true WHERE id = 1")
    apool = await collect.account_pool(1)
    assert await apool.fetchval("SHOW search_path") == "acc_1, u_1, public"
    assert await collect.record_login(apool, 1, 777, "Власник", "owner") is True
    r = await pool.fetchrow("SELECT tg_id, name FROM core.accounts WHERE id = 1")
    assert (r["tg_id"], r["name"]) == (777, "Власник"), dict(r)
    assert '"id": 777' in (await common.get_state(apool, "me"))["value"]
    assert await collect.record_login(apool, 1, 777, "Новий", "owner") is True   # the same Telegram, renamed
    # signed in as another Telegram than before, or as that of another account: an alert, not an exception, and
    # nothing recorded
    async with pool.acquire() as con, con.transaction():
        await schema.create_account(con, 1, 888, "Другий")
    assert await collect.record_login(apool, 1, 888, "Другий", None) is False
    assert "іншому Telegram" in (await common.get_state(apool, "alert:collector"))["value"]
    assert (await common.get_state(apool, "session"))["value"] == "revoked"
    assert await collect.record_login(apool, 1, 999, "Третій", None) is False
    await common.set_state(apool, "session", "ok")
    await pool.execute("UPDATE core.accounts SET tg_id = NULL WHERE id = 1")
    assert await collect.record_login(apool, 1, 888, "Другий", None) is False
    assert "іншим акаунтом" in (await common.get_state(apool, "alert:collector"))["value"]
    assert (await common.get_state(apool, "session"))["value"] == "revoked"
    assert await pool.fetchrow("SELECT tg_id, name FROM core.accounts WHERE id = 1") == (None, "Новий")
    assert '"id": 777' in (await common.get_state(apool, "me"))["value"]
    await pool.execute("DELETE FROM core.accounts WHERE id = 2")
    await apool.close()
    try:
        await collect.account_pool(99)
        raise AssertionError("an unknown account must not start")
    except ValueError:
        pass
    # a new login (data/session.sealed) while the collector runs: imported before the next start of the child
    from reader import sessions
    d, k = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
    crypto.generate_keypair(k)
    (d / "session.sealed").write_text(crypto.seal(tg("old-session"), k / "master.pub"))
    assert await sessions.import_files(pool, 1, d, k / "master.pub") == "sealed"
    (d / "session.sealed").write_text(crypto.seal(tg("fresh-session"), k / "master.pub"))
    starts = []

    async def children(n: int) -> None:
        async def before(account_id: int) -> None:
            await supervisor.import_session(pool, account_id, d, k)
            starts.append(account_id)
        c = supervisor.Children(lambda a: [sys.executable, "-c", "import sys; sys.exit(1)", str(a)], before,
                                delay=lambda f: 0.1)
        want = len(starts) + n
        await c.sync({1})
        while len(starts) < want:
            await asyncio.sleep(0.05)
        await asyncio.wait_for(c.stop(), 10)
    await children(1)
    assert await sessions.load_session(pool, 1, k / "master.key") == tg("fresh-session").decode()
    at = await pool.fetchval("SELECT updated_at FROM core.sessions WHERE account_id = 1")
    await children(3)   # the same file: not imported again (source_sha)
    assert await pool.fetchval("SELECT updated_at FROM core.sessions WHERE account_id = 1") == at
    await pool.execute("DELETE FROM state WHERE key = 'alert:collector'")
    (d / "session.sealed").write_bytes(b"garbage")
    await children(2)   # a bad file: alert, the row stays
    assert await sessions.load_session(pool, 1, k / "master.key") == tg("fresh-session").decode()
    assert "пошкоджено" in (await common.get_state(pool, "alert:collector:file"))["value"]
    await supervisor.import_session(pool, 2, d, k)   # only account 1 has session files
    await pool.close()

    # a stop forwards SIGTERM to the child and waits for it: no restart, no process left behind
    stop, starts = asyncio.Event(), []
    argv = [sys.executable, "-c", "import time; time.sleep(60)"]
    run = asyncio.create_task(supervisor.keep_running(argv, stop, on_start=starts.append))
    await until(lambda: starts, 60)
    stop.set()
    code = await asyncio.wait_for(run, 10)
    assert code == -15, code
    # a child that keeps failing is started again after the pause
    starts = []
    argv = [sys.executable, "-c", "import sys; sys.exit(1)"]
    run = asyncio.create_task(supervisor.keep_running(argv, stop := asyncio.Event(), on_start=starts.append,
                                                      delay=lambda n: 0.1))
    await until(lambda: len(starts) >= 3, 60)   # a busy machine starts a process for seconds
    stop.set()
    await asyncio.wait_for(run, 60)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


async def until(ok, sec: float = 10) -> None:
    async with asyncio.timeout(sec):
        while not ok():
            await asyncio.sleep(0.02)


async def children_section() -> None:
    """Each account's process is started, restarted and stopped on its own."""
    from reader import supervisor
    code = {a: "import time; time.sleep(60)" for a in (1, 2, 3)}
    c = supervisor.Children(lambda a: [sys.executable, "-c", code[a]], delay=lambda n: 0.05)
    await c.sync({1})
    await until(lambda: 1 in c.pids)
    one = c.pids[1]
    await c.sync({1, 2})
    await until(lambda: 2 in c.pids)
    two = c.pids[2]
    assert c.pids[1] == one and alive(one) and alive(two)
    await c.restart(2)
    await until(lambda: c.pids.get(2, two) != two)
    assert c.pids[1] == one and alive(one) and not alive(two)
    two = c.pids[2]
    await c.sync({1})
    assert set(c.pids) == {1} and not alive(two) and alive(one)
    # 2 keeps crashing: started again and again, 1 does not notice
    code[2] = "import sys; sys.exit(1)"
    seen = set()
    await c.sync({1, 2})
    await until(lambda: seen.add(c.pids.get(2)) or len(seen - {None}) >= 3)
    assert c.pids[1] == one and alive(one)
    # a process that cannot even be started does not harm the others either; the next sync tries again
    argv = c.argv
    c.argv = lambda a: ["/nonexistent/python"] if a == 3 else argv(a)
    await c.sync({1, 3})
    await asyncio.sleep(0.2)
    await c.sync({1, 3})
    assert c.pids == {1: one} and alive(one)
    c.argv = argv
    await asyncio.sleep(0.2)
    await c.sync({1, 3})
    await until(lambda: 3 in c.pids)
    three = c.pids[3]
    # a caller cancelled while it stops a child (docker stop during a restart) leaves the child to stop()
    cut = asyncio.create_task(c.restart(1))
    await asyncio.sleep(0)
    cut.cancel()
    await asyncio.wait({cut})
    await asyncio.wait_for(c.stop(), 10)
    assert not c.pids and not alive(one) and not alive(three)


    # a child that ignores SIGTERM is killed after stop_wait
    ready = Path(tempfile.mkdtemp()) / "ready"
    deaf = ("import pathlib, signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            f"pathlib.Path({str(ready)!r}).touch(); time.sleep(60)")
    c = supervisor.Children(lambda a: [sys.executable, "-c", deaf], stop_wait=0.3)
    await c.sync({1})
    await until(ready.exists)
    one = c.pids[1]
    await asyncio.wait_for(c.stop(), 5)
    assert not c.pids and not alive(one)


def tg(name: str) -> bytes:
    """A session as Telethon saves it, with a key of its own for each name."""
    raw = struct.pack(">B4sH256s", 2, bytes([149, 154, 167, 51]), 443, name.encode())
    return b"1" + base64.urlsafe_b64encode(raw)


async def logins_section() -> None:
    """Sign-ins the connector left in core.logins: each becomes a session of an account or a refusal."""
    from reader import collect, logins, sessions, settings, supervisor
    pool = await common.connect_db()
    data, keys, other = (Path(tempfile.mkdtemp()) for _ in range(3))
    crypto.generate_keypair(keys)
    crypto.generate_keypair(other)
    pub, key = keys / "master.pub", keys / "master.key"
    assert await pool.fetchval("INSERT INTO core.users (name) VALUES ('Інший') RETURNING id") == 2
    await schema_for(pool)

    async def hand_over(tg_id: int, name: str = "S", *, account_id=None, user_id=1, sealed=None) -> int:
        return await pool.fetchval(
            "INSERT INTO core.logins (user_id, account_id, tg_id, name, sealed) VALUES ($1, $2, $3, 'Імя', $4) RETURNING id",
            user_id, account_id, tg_id, sealed or crypto.seal(tg(name), pub))

    async def outcome(login_id: int) -> tuple:
        r = await pool.fetchrow("SELECT status, error, sealed FROM core.logins WHERE id = $1", login_id)
        assert r["status"] == "new" or r["sealed"] is None, dict(r)   # nothing is left of the session here
        return r["status"], r["error"]

    async def session_of(account_id: int) -> str | None:
        return await sessions.load_session(pool, account_id, key)

    async def state(account_id: int, k: str) -> str | None:
        return await pool.fetchval(f"SELECT value FROM acc_{account_id}.state WHERE key = $1", k)
    assert await logins.accept(pool, keys) == []

    # an old session.sealed on disk must not come back over a login made in the panel. Account 1 has never logged in
    # through this version: its tg_id is still empty and is taken from the login
    (data / "session.sealed").write_text(crypto.seal(tg("OLD"), pub))
    assert await sessions.import_files(pool, 1, data, pub, key) == "sealed"
    await common.raise_alert(pool, "Потрібен новий вхід")
    await common.set_state(pool, "session", "revoked")
    n = await hand_over(111, "NEW", account_id=1)
    assert await logins.accept(pool, keys) == [1] and await outcome(n) == ("done", "")
    assert await sessions.import_files(pool, 1, data, pub, key) == "none"
    assert await session_of(1) == tg("NEW").decode()
    assert await pool.fetchval("SELECT tg_id FROM core.accounts WHERE id = 1") == 111
    assert await state(1, "alert:collector") == "" and await state(1, "session") == "ok"
    assert await pool.fetchval("SELECT value FROM v_admin_state WHERE key = 'session'") == "ok"

    # a new account, which starts small
    n = await hand_over(222, "SECOND")
    assert await logins.accept(pool, keys) == [2] and await outcome(n) == ("done", "")
    assert await session_of(2) == tg("SECOND").decode() and await session_of(1) == tg("NEW").decode()
    # and saves nothing by itself: no folder of .env is taken over, neither to save nor as a work one
    assert {r[0]: r[1] for r in await pool.fetch("SELECT key, value FROM acc_2.settings")} \
        == {"media_max_gb": "5", "folders": "[]", "work_folders": "[]"}
    child = await collect.account_pool(2)
    new, first = await settings.values(child), await settings.values(pool)
    assert new.folders == new.work_folders == [] and first.folders and first.work_folders
    await child.close()
    assert await pool.fetchval("SELECT count(*) FROM acc_1.settings") == 0
    assert await state(2, "session") == "ok"
    r = await pool.fetchrow("SELECT user_id, tg_id, name, enabled FROM core.accounts WHERE id = 2")
    assert tuple(r) == (1, 222, "Імя", True)

    # already connected by this user: the session is replaced, a disabled account works again; once per account
    await pool.execute("UPDATE core.accounts SET enabled = false WHERE id = 2")
    await pool.execute("INSERT INTO acc_2.state (key, value) VALUES ('alert:collector', 'старе')")
    first, n = await hand_over(222, "THIRD"), await hand_over(222, "FOURTH", account_id=2)
    assert await logins.accept(pool, keys) == [2]
    assert await outcome(first) == await outcome(n) == ("done", "") and await session_of(2) == tg("FOURTH").decode()
    assert await pool.fetchval("SELECT enabled FROM core.accounts WHERE id = 2")
    assert await state(2, "alert:collector") == ""

    # refusals: nothing changes but the row
    broken, wrong = "сесія пошкоджена, спробуй ще раз", "увійшли іншим акаунтом Telegram"
    taken = "цей акаунт уже підключений іншим користувачем"
    cases = [(await hand_over(333, sealed="garbage"), broken),
             (await hand_over(333, sealed=crypto.seal(tg("S"), other / "master.pub")), broken),
             # opens, but is not a session of Telethon: must not replace a working one
             *[(await hand_over(111, account_id=1, sealed=crypto.seal(x, pub)), broken)
               for x in (b"\xff\xfe", b"", b"1", b"hello", b"1AAAA", tg(""))],
             (await hand_over(333, account_id=1), wrong), (await hand_over(222, account_id=1), wrong),
             (await hand_over(222, user_id=2), taken), (await hand_over(222, account_id=2, user_id=2), taken)]
    empty = await pool.fetchval("INSERT INTO core.logins (user_id, tg_id) VALUES (1, 333) RETURNING id")
    assert await logins.accept(pool, keys) == []
    for login_id, reason in cases + [(empty, broken)]:
        assert await outcome(login_id) == ("rejected", reason), (login_id, reason)
    assert await pool.fetchval("SELECT count(*) FROM core.accounts") == 2
    assert await session_of(1) == tg("NEW").decode() and await session_of(2) == tg("FOURTH").decode()

    # no key, or not a key: the login waits for it, the owner is told
    n = await hand_over(111, "NEW", account_id=1)
    nokey = Path(tempfile.mkdtemp())
    for content in (None, "garbage"):
        if content:
            (nokey / "master.key").write_text(content)
        await common.set_state(pool, "alert:collector:key", "")
        assert await logins.accept(pool, nokey) == [] and await outcome(n) == ("new", "")
        assert "розшифрувати" in await state(1, "alert:collector:key")
    await common.raise_alert(pool, "інше", "key")   # said again every pass, it must not push out an alert not delivered yet
    assert await logins.accept(pool, nokey) == [] and await state(1, "alert:collector:key") == "інше"
    assert await logins.accept(pool, keys) == [1] and await outcome(n) == ("done", "")

    # whatever goes wrong with one row, the next one is handled
    n, quick = await hand_over(222, "FOURTH"), await hand_over(111, "NEW")
    real_store = sessions.store
    async def store(con, account_id, *a):
        if account_id == 2:
            raise RuntimeError("secret detail")
        await real_store(con, account_id, *a)
    sessions.store = store
    try:
        assert await logins.accept(pool, keys) == [1]
    finally:
        sessions.store = real_store
    assert await outcome(n) == ("new", "") and await outcome(quick) == ("done", "")
    # a commit that fails: the row is still new, and the log does not claim a session that is not there
    await pool.execute(
        "CREATE FUNCTION core.no() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE 'secret detail'; END $$;"
        "CREATE CONSTRAINT TRIGGER no AFTER UPDATE ON core.logins DEFERRABLE INITIALLY DEFERRED "
        "FOR EACH ROW EXECUTE FUNCTION core.no()")
    said, handler = [], logging.Handler()
    handler.emit = lambda rec: said.append(rec.getMessage())
    level = logins.log.level
    logins.log.addHandler(handler)
    logins.log.setLevel(logging.INFO)
    try:
        assert await logins.accept(pool, keys) == [] and await outcome(n) == ("new", "")
        assert said == [f"login {n}: RaiseError, will try again"], said
        await pool.execute("DROP FUNCTION core.no() CASCADE")
        assert await logins.accept(pool, keys) == [2]
        assert said[1:] == [f"login {n}: account 2 has a new session"], said
    finally:
        logins.log.removeHandler(handler)
        logins.log.setLevel(level)

    # account 1 has no tg_id yet, but this Telegram is account 2 already: account 1 would stay as it is, and the owner
    # who signed in to it is told so
    await pool.execute("UPDATE core.accounts SET tg_id = NULL WHERE id = 1")
    n = await hand_over(222, "FIFTH", account_id=1)
    assert await logins.accept(pool, keys) == []
    assert await outcome(n) == ("rejected", "цей Telegram уже підключений як інший акаунт")
    assert await session_of(2) == tg("FOURTH").decode() and await session_of(1) == tg("NEW").decode()
    assert await pool.fetchval("SELECT tg_id FROM core.accounts WHERE id = 1") is None
    await pool.execute("UPDATE core.accounts SET user_id = 2 WHERE id = 2")
    n = await hand_over(222, account_id=1)
    assert await logins.accept(pool, keys) == [] and await outcome(n) == ("rejected", taken)
    await pool.execute("UPDATE core.accounts SET user_id = 1 WHERE id = 2")

    # a new account is being made while the agent, who has read one view, goes on to another: each would wait for the
    # other. It is the account that gives way, before Postgres breaks the query of the agent
    reading, n = await asyncpg.connect(OWNER), await hand_over(444, "BUSY")
    async with reading.transaction():
        await reading.fetch("SELECT * FROM u_1.v_directory")
        making = asyncio.create_task(logins.accept(pool, keys))
        await asyncio.sleep(1.5)   # past the deadlock_timeout of the one that waited first
        await reading.fetch("SELECT * FROM u_1.v_messages")
        assert await making == [] and await outcome(n) == ("new", "")

    # a running query of the agent holds the views a new account has to replace: that row waits for the next pass,
    # the one after it does not
    tr = reading.transaction()
    await tr.start()
    await reading.fetch("SELECT * FROM u_1.v_messages")
    old_wait, logins.LOCK_WAIT = logins.LOCK_WAIT, "100ms"
    try:
        quick = await hand_over(111, "QUICK", account_id=1)
        assert await logins.accept(pool, keys) == [1]
        assert await outcome(n) == ("new", "") and await outcome(quick) == ("done", "")
        assert await pool.fetchval("SELECT count(*) FROM core.accounts") == 2
        await tr.rollback()
        third = await logins.accept(pool, keys)
        assert len(third) == 1 and await outcome(n) == ("done", "") and await session_of(third[0]) == tg("BUSY").decode()
    finally:
        logins.LOCK_WAIT = old_wait
        await reading.close()

    # one pass of the supervisor: the new login's process is restarted, the others are left alone. A file from `login`
    # nobody has imported yet is older than the login in the panel: it must not win on the restart
    children = supervisor.Children(lambda a: [sys.executable, "-c", "import time; time.sleep(60)"],
                                   lambda a: supervisor.import_session(pool, a, data, keys))
    try:
        await supervisor.one_pass(pool, children, data, keys)
        await until(lambda: set(children.pids) == {1, 2, third[0]})
        before = dict(children.pids)
        (data / "session.sealed").write_text(crypto.seal(tg("FILE"), pub))
        await hand_over(111, "PANEL", account_id=1)
        await pool.execute("UPDATE core.accounts SET enabled = false WHERE id = $1", third[0])
        await supervisor.one_pass(pool, children, data, keys)
        await until(lambda: children.pids.get(1, before[1]) != before[1])
        assert set(children.pids) == {1, 2} and children.pids[2] == before[2]
        assert await session_of(1) == tg("PANEL").decode()
        # a file that cannot be read may be older than the login, and would replace it once readable: the login waits
        (data / "session.sealed").unlink()
        os.symlink("session.sealed", data / "session.sealed")   # a loop: unreadable even for root
        n = await hand_over(111, "LATER", account_id=1)
        await common.set_state(pool, "alert:collector:file", "")
        await pool.execute("UPDATE core.accounts SET enabled = false WHERE id = 2")
        await supervisor.one_pass(pool, children, data, keys)
        assert await outcome(n) == ("new", "") and "не читається" in await state(1, "alert:collector:file")
        assert set(children.pids) == {1}   # the list of accounts is followed all the same
        (data / "session.sealed").unlink()
        (data / "session.sealed").write_text(crypto.seal(tg("FILE2"), pub))
        # the old child notices its dead session after the new one is stored: that must not stay
        end = children._end
        async def late(ids):
            await end(ids)
            if ids:
                await common.set_state(pool, "session", "revoked")
                await common.raise_alert(pool, "Потрібен новий вхід")
        children._end = late
        await supervisor.one_pass(pool, children, data, keys)
        children._end = end
        assert await outcome(n) == ("done", "") and await session_of(1) == tg("LATER").decode()
        assert await state(1, "session") == "ok" and await state(1, "alert:collector") == ""
        # accept() as a whole fails: the list of accounts is followed all the same
        await pool.execute("UPDATE core.accounts SET enabled = true WHERE id = 2")
        n = await hand_over(111, "LAST", account_id=1)
        real_accept = logins.accept
        async def no_accept(*a):
            raise RuntimeError("no")
        logins.accept = no_accept
        try:
            await supervisor.one_pass(pool, children, data, keys)
        finally:
            logins.accept = real_accept
        await until(lambda: set(children.pids) == {1, 2})
        assert await outcome(n) == ("new", "")
        # the database fails for a while: the processes go on, and so does the loop
        calls = []
        real = supervisor.one_pass
        async def failing(*a):
            calls.append(a)
            raise OSError("no database")
        supervisor.one_pass, before = failing, dict(children.pids)
        try:
            watch = asyncio.create_task(supervisor.watch(pool, children, data, keys, every=0.01))
            await until(lambda: len(calls) >= 3)
            watch.cancel()
        finally:
            supervisor.one_pass = real
        assert children.pids == before and all(alive(p) for p in before.values())
    finally:
        await children.stop()
    await pool.close()


async def first_login() -> None:
    """A new installation has account 1, which nobody has signed in to: "connect an account" fills it. An account with
    anything of its own, whose Telegram is just not known, never goes to another Telegram."""
    from reader import logins, sessions
    pool = await common.connect_db()
    keys, data = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
    crypto.generate_keypair(keys)

    async def alerts() -> list[str]:
        """What the notifier has still to deliver about account 1."""
        return [r[0] for r in await pool.fetch(
            "SELECT value FROM acc_1.state WHERE key LIKE 'alert:collector%' AND value <> ''")]

    async def connect(tg_id: int, user_id: int = 1) -> int:
        """The account this Telegram ends up in."""
        await pool.execute("INSERT INTO core.logins (user_id, tg_id, name, sealed) VALUES ($1, $2, 'Імя', $3)",
                           user_id, tg_id, crypto.seal(tg("S"), keys / "master.pub"))
        account_id, = await logins.accept(pool, keys)
        return account_id
    await pool.execute("INSERT INTO core.users (id) VALUES (2)")
    await schema_for(pool)
    assert await connect(900, user_id=2) == 2   # not the empty account of another user
    # a damaged old session file asks for a new sign-in: once there is one, the owner must not be told to sign in again
    (data / "session").write_bytes(b"garbage")
    assert await sessions.import_or_alert(pool, 1, data, keys) and await alerts() == [sessions.BAD_PLAIN_ALERT[1]]
    assert await connect(111) == 1 and await alerts() == []
    assert not await sessions.import_or_alert(pool, 1, data, keys) and await alerts() == []
    assert tuple(await pool.fetchrow("SELECT tg_id, name, enabled FROM core.accounts WHERE id = 1")) == (111, "Імя", True)
    assert await pool.fetchval("SELECT count(*) FROM acc_1.settings") == 0   # those of .env are its own
    assert await pool.fetchval("SELECT value FROM acc_1.state WHERE key = 'session'") == "ok"
    assert await connect(222) == 3 and await connect(111) == 1

    n = 3
    for own in ("INSERT INTO core.sessions (account_id, sealed) VALUES (1, 'v1')",
                "INSERT INTO acc_1.state (key, value) VALUES ('me', '{}')",
                "INSERT INTO acc_1.chats (id) VALUES (5); INSERT INTO acc_1.messages (chat_id, msg_id, date) VALUES (5, 1, now())"):
        await pool.execute("UPDATE core.accounts SET tg_id = NULL WHERE id = 1; DELETE FROM core.sessions WHERE account_id = 1; "
                           "DELETE FROM acc_1.state WHERE key = 'me'; " + own)
        n += 1
        assert await connect(n * 111) == n, own
    await pool.close()


async def schema_for(pool) -> None:
    """The schema of a user added by hand."""
    async with pool.acquire() as con:
        await schema.apply_all(con)


async def supervisor_pending() -> None:
    """A new collector on a database not migrated yet stops before it moves any file: the old version, started
    again, still finds its media where it left them."""
    from reader import supervisor
    from reader.config import cfg
    con = await legacy()
    await con.close()
    root = Path(tempfile.mkdtemp()); (root / "-1001").mkdir()
    old_root, cfg.media_root = cfg.media_root, str(root)
    try:
        await supervisor.supervise()
        raise AssertionError("must not start on an unmigrated database")
    except schema.MigrationPending:
        pass
    finally:
        cfg.media_root = old_root
        loop = asyncio.get_running_loop()
        for sig in (supervisor.signal.SIGTERM, supervisor.signal.SIGINT):
            loop.remove_signal_handler(sig)
    assert sorted(x.name for x in root.iterdir()) == ["-1001"]


async def main() -> None:
    want = await fresh()
    for section in (busy_start, cleaning_gives_way, two_starts, connections, directory_speed, shared_username, groups_of_people, writing_at_once, connected_apps, files_to_send, deleted_items,
                    migrated, atomic, unknown, cli, config_section, keys_section, sessions_section, supervisor_section, children_section,
                    logins_section, first_login, supervisor_pending):
        await reset()
        await section(want) if section is migrated else await section()
    print("tenancy checks passed")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
