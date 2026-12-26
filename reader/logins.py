# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Sign-ins the connector left in core.logins: the collector, which alone has the private key, turns each into the
session of an account, or refuses it with a reason for the owner."""
import json
import logging
from pathlib import Path

import asyncpg

from . import schema, sessions
from .common import set_state
from .crypto import CryptoError, key_works, unseal
from .lang import tr

log = logging.getLogger("reader.logins")

BROKEN = tr("the session is damaged, try again", "сесія пошкоджена, спробуй ще раз")
OTHER_TELEGRAM = tr("the sign-in was with another Telegram account", "увійшли іншим акаунтом Telegram")
CONNECTED = tr("this Telegram is already connected as another account", "цей Telegram уже підключений як інший акаунт")
OTHER_USER = tr("this account is already connected by another user", "цей акаунт уже підключений іншим користувачем")
NEW_MEDIA_GB = 5     # the default (30) for every account may not fit on the disk; the owner raises it in the panel
# a new account replaces views that a query of the agent or the backup may be reading. Less than deadlock_timeout (1 s), as in
# schema.py: it is the account that waits for the next pass, never the reader that fails
LOCK_WAIT = "500ms"


class Refused(Exception):
    """str() is the reason shown to the owner."""


class NoKey(Exception):
    """master.key is missing or broken: no login can be opened, which is no fault of theirs."""


async def accept(pool: asyncpg.Pool, key_dir: Path) -> list[int]:
    """Handle the new rows, one transaction each. Returns the accounts whose process must be started or restarted.
    A row that could not be taken now (a lock, a deadlock, a lost connection, no private key) stays new for the next
    pass."""
    changed: list[int] = []
    for r in await pool.fetch("SELECT id FROM core.logins WHERE status = 'new' ORDER BY id"):
        try:
            async with pool.acquire() as con, con.transaction():
                account_id, refusal = await _handle(con, r["id"], Path(key_dir) / "master.key")
            if refusal:
                log.warning("login %s rejected: %s", r["id"], refusal)
            elif account_id is not None:
                log.info("login %s: account %s has a new session", r["id"], account_id)
                if account_id not in changed:
                    changed.append(account_id)
        except Exception as e:  # noqa: BLE001 - one row never blocks the others
            # the type only: the details of a database error may quote the row
            log.warning("login %s: %s, will try again", r["id"], type(e).__name__)
            if isinstance(e, NoKey):
                try:
                    await sessions.alert_if_quiet(pool, tr(*sessions.NO_KEY_ALERT), "key")
                except Exception as err:  # noqa: BLE001 - what is accepted already must still be returned
                    log.warning("the alert about the key: %s", type(err).__name__)
    return changed


async def _handle(con: asyncpg.Connection, login_id: int, private_path: Path) -> tuple[int | None, str]:
    """(account, "") or (None, why it was refused)."""
    await con.execute("SELECT set_config('lock_timeout', $1, true)", LOCK_WAIT)
    row = await con.fetchrow("SELECT * FROM core.logins WHERE id = $1 AND status = 'new' FOR UPDATE", login_id)
    if row is None:
        return None, ""
    account_id, error = None, ""
    try:
        account_id = await _connect(con, row, private_path)
    except Refused as e:   # raised before anything of the account is written
        error = str(e)
    await con.execute("UPDATE core.logins SET status = $2, error = $3, sealed = NULL WHERE id = $1",
                      login_id, "rejected" if error else "done", error)
    return account_id, error


def _check(row: asyncpg.Record, private_path: Path) -> None:
    """Refused unless the row holds a session Telethon can work with: a bad one must never replace a good one."""
    try:
        ok = sessions.usable(unseal(row["sealed"] or "", private_path))
    except CryptoError as e:
        if not key_works(private_path):
            raise NoKey() from None
        log.error("cannot unseal the session of login %s: %s", row["id"], e)
        ok = False
    if not ok:
        raise Refused(BROKEN)


async def _connect(con: asyncpg.Connection, row: asyncpg.Record, private_path: Path) -> int:
    """Store the session of the row under its account, made here if this Telegram is not connected yet."""
    _check(row, private_path)
    # the key works. The alert that it does not is where the pool of accept() looks, whichever account the login is of
    await sessions.solved(con, sessions.NO_KEY_ALERT, "key")
    user_id, tg_id = row["user_id"], row["tg_id"]
    found = await con.fetch("SELECT id, user_id, tg_id FROM core.accounts WHERE id = $1 OR tg_id = $2 ORDER BY id "
                            "FOR UPDATE", row["account_id"], tg_id)
    asked = next((a for a in found if a["id"] == row["account_id"]), None)
    known = next((a for a in found if a["tg_id"] == tg_id), None)
    if asked and asked["user_id"] != user_id:
        raise Refused(OTHER_USER)
    if asked and asked["tg_id"] not in (None, tg_id):
        raise Refused(OTHER_TELEGRAM)
    if known and known["user_id"] != user_id:
        raise Refused(OTHER_USER)
    if asked and known and asked["id"] != known["id"]:
        raise Refused(CONNECTED)
    # an account that has never logged in has no tg_id: it is the one asked for, or the empty one of a new installation
    account = known or asked or await _unused(con, user_id)
    if account:
        account_id = account["id"]
        await con.execute("UPDATE core.accounts SET tg_id = $2, name = coalesce(nullif(name, ''), $3), enabled = true "
                          "WHERE id = $1", account_id, tg_id, row["name"])
    else:
        account_id = await schema.create_account(con, user_id, tg_id, row["name"])
    await sessions.store(con, account_id, row["sealed"])
    await _mark_ok(con, account_id, user_id)
    if not account:
        # no folders: those of .env are the first account's. Nothing is saved until the owner chooses
        await con.execute("INSERT INTO settings (key, value) VALUES ('media_max_gb', $1), ('folders', '[]'), "
                          "('work_folders', '[]')", json.dumps(NEW_MEDIA_GB))
    return account_id


async def _unused(con: asyncpg.Connection, user_id: int) -> asyncpg.Record | None:
    """An account of the user nobody has ever signed in to. No tg_id is not enough: an archive whose session is lost
    (a restored old database) must not go on with the chats of another Telegram."""
    for a in await con.fetch(
            "SELECT id FROM core.accounts a WHERE user_id = $1 AND tg_id IS NULL AND NOT EXISTS "
            "(SELECT 1 FROM core.sessions s WHERE s.account_id = a.id) ORDER BY id FOR UPDATE OF a", user_id):
        acc = schema.schema_name("account", a["id"])
        if not await con.fetchval(f"SELECT EXISTS (SELECT 1 FROM {acc}.messages) "
                                  f"OR EXISTS (SELECT 1 FROM {acc}.state WHERE key = 'me')"):
            return a
    return None


async def _mark_ok(con: asyncpg.Connection, account_id: int, user_id: int) -> None:
    """The caller holds the transaction, the rest of which works in the account's schemas."""
    await con.execute("SELECT set_config('search_path', $1, true)", schema.search_path(account_id, user_id))
    await sessions.logged_in_again(con)
    await set_state(con, "session", "ok")


async def old_stopped(pool: asyncpg.Pool, account_id: int) -> None:
    """After the process with the previous session has ended: it may have reported that session dead after accept()
    stored the new one."""
    async with pool.acquire() as con, con.transaction():
        await _mark_ok(con, account_id, await con.fetchval("SELECT user_id FROM core.accounts WHERE id = $1", account_id))
