# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The single-owner database (everything in schema public) moved into the multi-user layout: u_1 and acc_1.

One transaction under the schema lock: either everything is moved or nothing is. Tables move with ALTER ... SET SCHEMA,
so rows, indexes, constraints and the sequences of their ids go along untouched; the templates then add what is new
and grant exactly what a fresh database grants. A second run finds nothing to do."""
import re

import asyncpg

from . import schema
from .lang import tr
from .settings import table_for

USER_TABLES = ("directory", "decisions", "audit", "tool_calls", "secrets", "recognition_usage")
ACCOUNT_TABLES = ("chats", "people", "messages", "items", "digests", "state", "chat_rules", "dialogs", "alerts_sent",
                  "topics", "doc_files", "doc_rows", "activity", "purge_requests", "settings", "recognition")
VIEWS = ("v_messages", "v_items", "v_chats", "v_dialogs", "v_directory", "v_decisions", "v_files", "v_doc_rows",
         "v_tool_calls", "v_admin_state", "v_admin_people")
DEFINER = ("request_rules_refresh()", "indexer_heartbeat()", "recognizer_report(text)")   # account.sql makes them anew
KEEP = {("num", "t text"), ("dt", "t text")}                                             # stay in public
OLD_FUNCS = KEEP | {("request_rules_refresh", ""), ("indexer_heartbeat", ""), ("recognizer_report", "report text")}
IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")
KINDS = {"r": "таблиця", "p": "таблиця", "v": "view", "m": "materialized view", "S": "sequence", "i": "індекс",
         "c": "тип", "f": "foreign table"}
# objects of other kinds that live in a schema; extended statistics do not move with their table
CATALOGS = (("pg_operator", "oprnamespace", "oprname", "оператор"),
            ("pg_collation", "collnamespace", "collname", "collation"),
            ("pg_ts_config", "cfgnamespace", "cfgname", "text search config"),
            ("pg_ts_dict", "dictnamespace", "dictname", "text search dictionary"),
            ("pg_conversion", "connamespace", "conname", "conversion"),
            ("pg_opclass", "opcnamespace", "opcname", "opclass"),
            ("pg_opfamily", "opfnamespace", "opfname", "opfamily"),
            ("pg_statistic_ext", "stxnamespace", "stxname", "статистика"))


class MigrationError(RuntimeError):
    pass


def _ext(alias: str, catalog: str) -> str:
    """Objects of an extension (pg_trgm) stay where the extension is."""
    return (f"EXISTS (SELECT 1 FROM pg_depend e WHERE e.classid = '{catalog}'::regclass "
            f"AND e.objid = {alias}.oid AND e.deptype = 'e')")


def _not_ext(alias: str, catalog: str) -> str:
    return "NOT " + _ext(alias, catalog)


async def unknown(con: asyncpg.Connection) -> list[str]:
    """Objects in public that the migration would leave behind: it moves only what it knows."""
    tables = set(USER_TABLES + ACCOUNT_TABLES)
    out = []
    for r in await con.fetch(
            f"""SELECT c.relname, c.relkind::text, o.relname AS owner, o.relnamespace = 'public'::regnamespace AS here
                FROM pg_class c
                LEFT JOIN pg_index i ON i.indexrelid = c.oid
                LEFT JOIN pg_depend d ON c.relkind = 'S' AND d.classid = 'pg_class'::regclass AND d.objid = c.oid
                     AND d.refclassid = 'pg_class'::regclass AND d.deptype IN ('a', 'i')
                LEFT JOIN pg_class o ON o.oid = coalesce(i.indrelid, d.refobjid)
                WHERE c.relnamespace = 'public'::regnamespace AND {_not_ext('c', 'pg_class')}
                ORDER BY c.relname"""):
        name, kind = r["relname"], r["relkind"]
        if kind in ("r", "p") and name in tables or kind == "v" and name in VIEWS \
                or kind in ("S", "i") and r["here"] and r["owner"] in tables:
            continue
        out.append(f"{KINDS.get(kind, kind)} {name}")
    for r in await con.fetch(
            f"""SELECT p.proname, pg_get_function_identity_arguments(p.oid) AS args FROM pg_proc p
                WHERE p.pronamespace = 'public'::regnamespace AND {_not_ext('p', 'pg_proc')} ORDER BY 1, 2"""):
        if (r["proname"], r["args"]) not in OLD_FUNCS:
            out.append(f"функція {r['proname']}({r['args']})")
    # types of their own: not the row types of tables, not arrays of those or of the extension's types
    for r in await con.fetch(
            f"""SELECT t.typname FROM pg_type t LEFT JOIN pg_type el ON el.oid = t.typelem AND t.typcategory = 'A'
                WHERE t.typnamespace = 'public'::regnamespace AND t.typrelid = 0 AND {_not_ext('t', 'pg_type')}
                  AND NOT (el.oid IS NOT NULL AND (el.typrelid <> 0 OR {_ext('el', 'pg_type')}))
                ORDER BY 1"""):
        out.append(f"тип {r['typname']}")
    for catalog, nsp, col, what in CATALOGS:
        for r in await con.fetch(f"SELECT x.{col} AS name FROM {catalog} x WHERE x.{nsp} = 'public'::regnamespace "
                                 f"AND {_not_ext('x', catalog)} ORDER BY 1"):
            out.append(f"{what} {r['name']}")
    return out


async def migrate(con: asyncpg.Connection) -> dict[str, int]:
    """Rows in every moved table (and in user_settings: the user's settings taken out of settings); {} when the
    database is not in the old format."""
    report: dict[str, int] = {}
    async with con.transaction():
        await con.execute(f"SELECT pg_advisory_xact_lock({schema.LOCK})")
        if not await schema.pending(con):
            return {}
        # a service still running on the old code holds its tables: better to stop than to queue behind it
        await con.execute("SET LOCAL lock_timeout = '60s'")
        left = await unknown(con)
        if left:
            raise MigrationError("у public є обʼєкти, яких міграція не знає, нічого не змінено: " + ", ".join(left))
        await schema.apply_core(con)
        if await con.fetchval("SELECT user_id FROM core.accounts WHERE id = 1") != 1:
            raise MigrationError("у core немає акаунта 1 користувача 1, нічого не змінено")
        usr, acc = schema.schema_name("user", 1), schema.schema_name("account", 1)
        await con.execute(f"CREATE SCHEMA IF NOT EXISTS {usr}")
        await con.execute(f"CREATE SCHEMA IF NOT EXISTS {acc}")
        for to, names in ((usr, USER_TABLES), (acc, ACCOUNT_TABLES)):
            for t in names:
                if await con.fetchval("SELECT to_regclass($1)", f"public.{t}") is None:
                    continue   # an older database: the template creates it
                report[t] = await con.fetchval(f"SELECT count(*) FROM public.{t}")
                await con.execute(f"ALTER TABLE public.{t} SET SCHEMA {to}")
        for v in VIEWS:
            if await con.fetchval("SELECT to_regclass($1)", f"public.{v}") is not None:
                await con.execute(f"ALTER VIEW public.{v} SET SCHEMA {acc}")
        # the grants the tables had in public are dropped: the templates grant what a fresh database has
        roles = ", ".join(["PUBLIC"] + [r for r in schema.ROLES if r != "reader"])
        for r in await con.fetch("SELECT n.nspname, c.relname, c.relkind::text FROM pg_class c "
                                 "JOIN pg_namespace n ON n.oid = c.relnamespace "
                                 "WHERE n.nspname = ANY($1::text[]) AND c.relkind IN ('r', 'p', 'v', 'S') "
                                 "AND c.relacl IS NOT NULL", [usr, acc]):   # revoking a default ACL writes one out
            if not IDENT.match(r["relname"]):
                raise MigrationError(f"незвичне імʼя {r['relname']!r}, нічого не змінено")
            what = "SEQUENCE" if r["relkind"] == "S" else "TABLE"
            await con.execute(f"REVOKE ALL ON {what} {schema.checked(r['nspname'])}.{r['relname']} FROM {roles}")
        for f in DEFINER:   # their search_path named public
            await con.execute(f"DROP FUNCTION IF EXISTS public.{f}")
        await schema.apply_templates(con)
        keys = [k for k in await con.fetchval(f"SELECT coalesce(array_agg(key), '{{}}') FROM {acc}.settings")
                if table_for(k) == "user_settings"]
        await con.execute(f"INSERT INTO {usr}.user_settings (key, value, updated_at) "
                          f"SELECT key, value, updated_at FROM {acc}.settings WHERE key = ANY($1::text[])", keys)
        await con.execute(f"DELETE FROM {acc}.settings WHERE key = ANY($1::text[])", keys)
        if "settings" in report:
            report["user_settings"] = len(keys)
        await schema.set_role_paths(con, 1)
    return report


def describe(report: dict[str, int]) -> str:
    if not report:
        return tr("No migration is needed: the database has the new layout already.",
                  "Міграція не потрібна: база вже в новому форматі.")
    lines = ["Міграцію виконано: дані перенесено в u_1 (користувач 1) і acc_1 (акаунт 1).", "Рядків:"]
    for t, n in report.items():
        to = "u_1" if t in USER_TABLES or t == "user_settings" else "acc_1"
        note = {"user_settings": " (налаштування користувача, взяті з settings)",
                "settings": f" (з них {report.get('user_settings', 0)} перейшли в u_1.user_settings)"}.get(t, "")
        lines.append(f"  {to}.{t}: {n}{note}")
    return "\n".join(lines)
