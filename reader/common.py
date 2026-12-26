# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import hashlib
import logging
import os
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

import asyncpg

from . import schema
from .config import cfg

TOKEN_RE = re.compile(r"(?:bot)?\d{6,}:[\w-]{30,}|sk-[\w-]{20,}|sk_[0-9a-f]{32,}|gsk_\w{20,}|tg[ar]_[\w-]{30,}|whsec_[\w+/=-]{20,}")


class MaskSecrets(logging.Formatter):
    """Last line of defence: a bot or API token never reaches the logs, whatever library prints it, tracebacks
    (which carry request URLs) included."""

    def format(self, record: logging.LogRecord) -> str:
        return TOKEN_RE.sub("<hidden>", super().format(record))


def no_dump() -> None:
    """Make this process non-dumpable: /proc/<pid>/environ and memory become unreadable to other processes of
    the same user, so a parse child that a hostile file took over cannot read this process's tokens."""
    try:
        import ctypes
        ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0)   # PR_SET_DUMPABLE = 4
    except (OSError, AttributeError, TypeError):
        pass   # not Linux: nothing to do


def setup_logging() -> None:
    no_dump()   # every service starts here
    logging.basicConfig(level=logging.INFO)
    for h in logging.getLogger().handlers:
        h.setFormatter(MaskSecrets("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    for noisy in ("telethon", "httpx", "httpcore", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger("telethon.client.users").setLevel(logging.INFO)   # how long Telegram makes us wait and with which request


async def connect_db() -> asyncpg.Pool:
    pool = await asyncpg.create_pool(cfg.database_url, min_size=1, max_size=4,
                                     server_settings=schema.path_settings(1, 1))
    async with pool.acquire() as con:
        await schema.apply_all(con)
        # before the passwords: a service that logs in in between must get its path, not the default one for good
        await schema.set_role_paths(con, 1)
    # only the collector gets these: the MCP and the indexer log in with what the collector set
    passwords = {}
    for env, role in (("MCP_DB_PASSWORD", "mcp_app"), ("INDEXER_DB_PASSWORD", "indexer_app"),
                      ("AGENT_RO_PASSWORD", "agent_ro"), ("ADMIN_DB_PASSWORD", "admin_app"),
                      ("RECOGNIZER_DB_PASSWORD", "recognizer_app"), ("CONNECTOR_DB_PASSWORD", "connector_app"),
                      ("COURIER_DB_PASSWORD", "courier_app")):
        pw = os.environ.get(env, "")
        if pw:
            if not pw.isalnum():  # goes into DDL, which takes no parameters
                raise ValueError(f"{env} must be letters and digits only")
            if len(pw) < 16 or pw.lower().startswith("changeme"):
                raise ValueError(f"{env} is a placeholder or too short: openssl rand -hex 24 (deploy.sh sets it)")
            passwords[role] = pw
    if passwords:
        async with pool.acquire() as con, con.transaction():
            # another service starting now changes the same roles under this lock: without it one of the two fails
            await con.execute(f"SELECT pg_advisory_xact_lock({schema.LOCK})")
            await con.execute("SET LOCAL log_min_error_statement = 'panic'")   # Postgres logs a failed statement whole
            for role, pw in passwords.items():
                await con.execute(f"ALTER ROLE {role} LOGIN PASSWORD '{pw}'")
    return pool


def month() -> date:
    """The first day of this month: what recognition has cost is counted by it."""
    return datetime.now(ZoneInfo(cfg.tz)).date().replace(day=1)


async def set_state(pool: asyncpg.Pool, key: str, value: str) -> None:
    await pool.execute(
        "INSERT INTO state (key, value, updated_at) VALUES ($1, $2, now()) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()", key, value)


async def get_state(pool: asyncpg.Pool, key: str) -> asyncpg.Record | None:
    return await pool.fetchrow("SELECT value, updated_at FROM state WHERE key = $1", key)


# in chat_rules.note, whatever the language: the panel looks for the first one
REGULAR_NOTE, PANEL_NOTE = "регулярне спілкування", "з адмінки"


def alert_key(kind: str) -> str:
    """Each kind of alert has a row of its own, so that none pushes out another one not delivered yet. That of the login
    keeps the name every earlier version delivers."""
    return "alert:collector" if kind == "login" else f"alert:collector:{kind}"


def sent_key(text: str, kind: str = "") -> str:
    """The mark of a delivered alert: digest.alert is silent about the same one for 12 hours. With the kind, all marks of
    a kind can be removed when its trouble is over (sessions.logged_in_again)."""
    return "alert:sent:" + (f"{kind}:" if kind else "") + hashlib.sha1(text.encode()).hexdigest()[:16]


async def raise_alert(pool: asyncpg.Pool, text: str, kind: str = "login") -> None:
    """The collector has no bot token: it leaves the alert in the database, the notifier delivers it and empties the row.
    kind: login | chats, of the account; key | file, of the whole collector: these are delivered whether account 1, in
    whose schema the supervisor leaves them, is enabled or not. A second alert of a kind replaces the first."""
    await set_state(pool, alert_key(kind), text)
