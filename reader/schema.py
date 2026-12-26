# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The database layout: schema core (platform), u_<id> per user, acc_<id> per Telegram account.

schema/core.sql runs once, schema/user.sql for each user and schema/account.sql for each account; the templates name
their tables without a schema and run under SET LOCAL search_path, so the services keep their unqualified SQL and
find their tables through the search_path of their role (set_role_paths) or of their pool (path_settings)."""
import asyncio
import logging
import re
from pathlib import Path
from zoneinfo import ZoneInfo

import asyncpg

from . import groups
from .config import SERVICE_CHATS, cfg
from .lang import tr

log = logging.getLogger("reader.schema")

DIR = Path(__file__).resolve().parent.parent / "schema"
NAME_RE = re.compile(r"^(core|u_\d+|acc_\d+)$")
PREFIX = {"user": "u_", "account": "acc_"}
ROLES = ("reader", "mcp_app", "agent_ro", "indexer_app", "admin_app", "recognizer_app")
SHARED_VIEWS = ("v_messages", "v_items", "v_chats", "v_dialogs", "v_files", "v_doc_rows")   # one part per account
USER_VIEWS = ("v_directory", "v_decisions", "v_tool_calls")                                  # the user's own data
SERVICE = ", ".join(map(str, sorted(SERVICE_CHATS)))
LOCK = 4242   # serialises concurrent first runs of the services
# a start replaces tables and views that a query of the agent (35 s at most) or the backup (minutes) may be reading.
# One try waits less than deadlock_timeout of the reader (1 s): it is the start that steps back, never the reader. But
# more than its own: Postgres makes autovacuum give way only to who has waited that long. 10 minutes in all
LOCK_WAIT, LOCK_PAUSE, LOCK_TRIES, DEADLOCK_CHECK = "500ms", 0.7, 500, "200ms"


def schema_name(kind: str, id: int) -> str:
    if kind not in PREFIX or not isinstance(id, int) or isinstance(id, bool) or id < 1:
        raise ValueError(f"bad schema: {kind} {id!r}")
    return checked(f"{PREFIX[kind]}{id}")


def checked(name: str) -> str:
    """Every schema name that goes into SQL passes here: it is spliced into DDL, which takes no parameters."""
    if not NAME_RE.match(name):
        raise ValueError(f"bad schema name: {name!r}")
    return name


def search_path(account_id: int, user_id: int) -> str:
    return f"{schema_name('account', account_id)}, {schema_name('user', user_id)}, public"


def path_settings(account_id: int, user_id: int) -> dict:
    return {"search_path": search_path(account_id, user_id)}


def agent_path(account_id: int, user_id: int) -> str:
    """For the agent's sql: the views of all accounts win; the account stays on the path so that its tables read
    "permission denied", not "missing"."""
    return f"{schema_name('user', user_id)}, {schema_name('account', account_id)}, public"


def visible(chat: str, account: str = "", at: str = "") -> str:
    """SQL: agents may see this chat, the only place that says so. account: the column that tells whose chat it is, where the rows are
    the user's: a private chat has the same id in two accounts; NULL is the first one, from before there were several (scope.FIRST_ACCOUNT).
    at: where the tables are, with the dot. Arrays, not joins, as the views of schema/account.sql say; a parameter is $1::bigint."""
    chosen = (f"EXISTS (SELECT 1 FROM {at}chosen_now n WHERE n.id = {chat} AND n.acc = coalesce({account}, 1))" if account
              else f"{chat} = ANY (ARRAY(SELECT id FROM {at}chosen_now))")
    return (f"({chat} NOT IN ({SERVICE}) AND {chat} <> ALL (ARRAY(SELECT chat_id FROM {at}closed_chats)) "
            f"AND (NOT EXISTS (SELECT 1 FROM {at}chosen_only) OR {chosen}))")


def placed(sql: str, spoken=str) -> str:
    """The mark {visible:<column>[,<account>]} of a template. spoken: into the SQL of the light edition."""
    return re.sub(r"\{visible:([\w.]+)(?:,([\w.]+))?\}", lambda m: spoken(visible(m[1], m[2] or "")), sql)


def template(name: str, usr: str, acc: str | None = None) -> str:
    """Only the markers are replaced: the SQL has braces of its own ('{}' defaults, jsonb paths)."""
    sql = placed((DIR / name).read_text(encoding="utf-8").replace("{usr}", checked(usr)))
    return sql.replace("{acc}", checked(acc)) if acc else sql


class MigrationPending(RuntimeError):
    """The database is still in the single-owner layout (everything in public): reader/migrate.py moves it."""

    def __init__(self) -> None:
        super().__init__(tr("the database is in the old layout: run python -m reader migrate first (see docs/operations.md)",
                            "база в старому форматі: спершу python -m reader migrate (див. docs/operations.md)"))


async def pending(con: asyncpg.Connection) -> bool:
    return await con.fetchval("SELECT to_regclass('public.chats') IS NOT NULL")


async def apply_all(con: asyncpg.Connection) -> None:
    """Whoever reads the list of accounts queues behind a start that waits for a lock, so a start that does not get it
    soon lets go of everything and tries again."""
    for left in range(LOCK_TRIES - 1, -1, -1):
        try:
            async with con.transaction():
                await con.execute(f"SELECT pg_advisory_xact_lock({LOCK})")   # no limit: waiting here holds up nobody
                await con.execute("SELECT set_config('lock_timeout', $1, true), set_config('deadlock_timeout', $2, true)",
                                  LOCK_WAIT, DEADLOCK_CHECK)
                if await pending(con):   # before anything is created: no empty u_1/acc_1 next to the old tables
                    raise MigrationPending()
                await apply_core(con)
                await apply_templates(con)
            return
        except (asyncpg.LockNotAvailableError, asyncpg.DeadlockDetectedError) as e:
            if not left:
                raise
            if left == LOCK_TRIES - 1:
                log.warning("the database is being read, waiting to update its layout (%s)", type(e).__name__)
        await asyncio.sleep(LOCK_PAUSE)


async def apply_core(con: asyncpg.Connection) -> None:
    """core.sql and, on an empty core, user 1 and account 1. The caller holds the transaction and the lock."""
    await con.execute("SET LOCAL search_path = core, public")
    # an unknown time zone fails here, by its name: it goes into ALTER ROLE, which takes no parameters
    await con.execute((DIR / "core.sql").read_text(encoding="utf-8").replace("{tz}", ZoneInfo(cfg.tz).key)
                      .replace("{account}", tr("account", "акаунт")))
    if not await con.fetchval("SELECT EXISTS (SELECT 1 FROM core.users)"):
        # fixed ids: a failed first run must not leave the owner as user 2 when the services expect 1
        owner = cfg.owner_id or None
        await con.execute("INSERT INTO core.users (id, tg_id, is_operator) VALUES (1, $1, true)", owner)
        await con.execute("INSERT INTO core.accounts (id, user_id) VALUES (1, 1)")
        for t in ("users", "accounts"):
            await con.execute(f"SELECT setval(pg_get_serial_sequence('core.{t}', 'id'), "
                              f"(SELECT max(id) FROM core.{t}))")


async def apply_templates(con: asyncpg.Connection) -> None:
    """user.sql for every user, account.sql for every account, then the shared views. The caller holds the transaction
    and the lock."""
    users = [r["id"] for r in await con.fetch("SELECT id FROM core.users ORDER BY id")]
    for uid in users:
        await apply_user(con, uid)
    for r in await con.fetch("SELECT id, user_id FROM core.accounts ORDER BY id"):
        await apply_account(con, r["id"], r["user_id"])
    for uid in users:
        await apply_user_views(con, uid)


async def apply_user(con: asyncpg.Connection, user_id: int) -> None:
    usr = schema_name("user", user_id)
    await con.execute(f"CREATE SCHEMA IF NOT EXISTS {usr}")   # before search_path: tables must land here
    await con.execute(f"SET LOCAL search_path = {usr}, public")
    first = await con.fetchval("SELECT to_regclass($1) IS NULL", f"{usr}.people_groups")
    await con.execute(template("user.sql", usr))
    if first:   # only then: a person taken out of a group since, or a group deleted, does not come back with a start
        names, members = groups.from_depts(await con.fetch("SELECT id, dept FROM directory ORDER BY id"))
        await con.executemany("INSERT INTO people_groups (name, key) VALUES ($2, $1)", names.items())
        await con.executemany("INSERT INTO people_group_members (group_id, directory_id) SELECT id, $2::int FROM people_groups WHERE key = $1",
                              members)


async def apply_account(con: asyncpg.Connection, account_id: int, user_id: int) -> None:
    acc, usr = schema_name("account", account_id), schema_name("user", user_id)
    await con.execute(f"CREATE SCHEMA IF NOT EXISTS {acc}")
    await con.execute(f"SET LOCAL search_path = {acc}, {usr}, public")
    await con.execute(template("account.sql", usr, acc))


async def apply_user_views(con: asyncpg.Connection, user_id: int) -> None:
    """The views of the agent's sql in u_<id>: all accounts of the user together, "account" is the last column.
    Dropped and made again: CREATE OR REPLACE cannot put a new column of an account's view before "account".
    Titles and "enabled" are read when a view is queried: renaming or disabling an account acts at once."""
    usr = schema_name("user", user_id)
    accs = [(r["id"], schema_name("account", r["id"])) for r in await con.fetch(
        "SELECT id FROM core.accounts WHERE user_id = $1 ORDER BY id", user_id)]
    on = "WHERE (SELECT t.enabled FROM core.account_titles t WHERE t.id = {})"   # once per query, not per row
    views = {v: " UNION ALL ".join(
        f"SELECT v.*, (SELECT t.title FROM core.account_titles t WHERE t.id = {i}) AS account FROM {acc}.{v} v "
        + on.format(i)
        for i, acc in accs) for v in SHARED_VIEWS if accs}
    known = " UNION ALL ".join(f"SELECT id, username FROM {acc}.people {on.format(i)}" for i, acc in accs) \
        or "SELECT NULL::bigint AS id, NULL::text AS username"
    views["v_directory"] = (
        f"SELECT d.id, coalesce(d.person_id, p.id) AS person_id, d.username, d.name, d.role, "
        f"ARRAY(SELECT g.name FROM {usr}.people_group_members m JOIN {usr}.people_groups g ON g.id = m.group_id "
        f"WHERE m.directory_id = d.id ORDER BY g.key) AS groups, d.team, d.alert, d.note "
        f"FROM {usr}.directory d LEFT JOIN LATERAL (SELECT min(k.id) AS id FROM ({known}) k "
        f"WHERE d.username IS NOT NULL AND lower(k.username) = lower(d.username) HAVING count(DISTINCT k.id) = 1) p "
        f"ON NOT EXISTS (SELECT 1 FROM {usr}.directory o WHERE o.person_id = p.id)")
    views["v_decisions"] = (f"SELECT id, decided_on, topic, text, who, chat_id, msg_id, status, note, created_at, "
                            f"account_id FROM {usr}.decisions WHERE chat_id IS NULL OR " + visible("chat_id", "account_id", usr + "."))
    # the log keeps what was asked before the mode was on, chats by name too, and does not know which chat it was
    said = {c: f"CASE WHEN NOT EXISTS (SELECT 1 FROM {usr}.chosen_only) THEN {c} END AS {c}" for c in ("args", "head", "tail", "error")}
    views["v_tool_calls"] = "SELECT id, at, tool, {args}, ms, chars, {head}, {tail}, {error} FROM ".format(**said) + f"{usr}.tool_calls"
    chosen = " UNION ALL ".join(f"SELECT {i} AS acc, id FROM {acc}.chosen_now {on.format(i)}" for i, acc in accs) \
        or "SELECT 0 AS acc, 0::bigint AS id WHERE false"
    await con.execute("DROP VIEW IF EXISTS " + ", ".join(f"{usr}.{v}" for v in (*SHARED_VIEWS, *USER_VIEWS, "chosen_now")))
    # not one of the views of the agent: only visible() reads it. acc, not account_id: that one would hide the caller's own column
    await con.execute(f"CREATE VIEW {usr}.chosen_now WITH (security_barrier) AS {chosen}")
    await con.execute(f"GRANT SELECT ON {usr}.chosen_now TO mcp_app, admin_app")
    for v, query in views.items():
        await con.execute(f"CREATE VIEW {usr}.{v} WITH (security_barrier) AS {query}")
    await con.execute(f"GRANT SELECT ON {', '.join(f'{usr}.{v}' for v in views)} TO agent_ro")
    await con.execute(f"GRANT SELECT ON {usr}.v_directory TO mcp_app")   # who is who, known to any of the accounts


async def create_account(con: asyncpg.Connection, user_id: int, tg_id: int, name: str) -> int:
    """A new Telegram account of the user, with its schema. The caller holds the transaction; its search_path is kept."""
    await con.execute(f"SELECT pg_advisory_xact_lock({LOCK})")
    path = await con.fetchval("SELECT current_setting('search_path')")
    account_id = await con.fetchval("INSERT INTO core.accounts (user_id, tg_id, name) VALUES ($1, $2, $3) RETURNING id",
                                    user_id, tg_id, name)
    await apply_account(con, account_id, user_id)
    await apply_user_views(con, user_id)
    await con.execute("SELECT set_config('search_path', $1, true)", path)
    return account_id


async def set_role_paths(con: asyncpg.Connection, account_id: int = 1) -> None:
    """New sessions of the service roles find the account's tables, those of the agent's sql the views of all
    accounts of the user; open ones keep what they had."""
    async with con.transaction():
        await con.execute(f"SELECT pg_advisory_xact_lock({LOCK})")   # concurrent ALTER ROLE of one role fails
        user_id = await con.fetchval("SELECT user_id FROM core.accounts WHERE id = $1", account_id)
        if user_id is None:
            raise ValueError(f"no account {account_id}")
        path = search_path(account_id, user_id)
        shared = agent_path(account_id, user_id)
        for role in ROLES:
            await con.execute(f"ALTER ROLE {role} SET search_path = {shared if role == 'agent_ro' else path}")
