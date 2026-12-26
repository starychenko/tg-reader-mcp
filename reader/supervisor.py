# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Supervisor of the collector: one child process per enabled Telegram account (python -m reader collect-account <id>).

Before the children start it checks that the database is migrated and moves the files of the single-owner layout
(/media/<chat>/...) under /media/acc_1/. Before every start of a child it imports the session files of account 1
into core.sessions, so a new `login` is picked up on the next start. Logins made by the connector (reader/logins.py)
and accounts enabled or disabled are picked up every few seconds without a restart. A child that exits is started
again after a pause that grows with failures in a row; SIGTERM (docker stop) is passed on to the children, which are
waited for.
"""
import asyncio
import json
import logging
import os
import re
import signal
import sys
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path

import asyncpg

from . import logins, schema, sessions
from .common import connect_db, set_state
from .config import cfg

log = logging.getLogger("supervisor")

ACCOUNT_DIR = re.compile(r"acc_\d+")
MOVING_DIR = re.compile(r"\.acc_\d+\.moving")
STABLE_SEC = 600      # a child that lived this long starts again without a pause
PASS_SEC = 5          # how often new logins and the list of accounts are looked at
STOP_WAIT_SEC = 8     # docker stop kills everything after 10 s


def move_legacy_media(root: Path, account_id: int, skipped: list[str] | None = None) -> int:
    """Everything in root except the acc_<n> folders goes into root/acc_<id>/ (os.rename: same volume, instant).
    When acc_<id> does not exist yet, the entries are gathered in .acc_<id>.moving first and that folder is renamed
    in one step, so readers of acc_<id> (which wait for it) never see half of the files. media_path in the database
    is relative to the account's folder, so it stays as it is. Names already present in the target are left where
    they are and added to `skipped`. Returns how many entries moved."""
    root = Path(root)
    if not root.is_dir():
        return 0
    target, tmp = root / f"acc_{account_id}", root / f".acc_{account_id}.moving"
    legacy = [i for i in sorted(root.iterdir()) if not (ACCOUNT_DIR.fullmatch(i.name) or MOVING_DIR.fullmatch(i.name))]
    if not legacy and not tmp.exists():
        return 0
    dest = target if target.is_dir() else tmp
    dest.mkdir(exist_ok=True)
    moved = 0
    for item in legacy:
        if os.path.lexists(dest / item.name):   # os.rename would replace a file or an empty folder silently
            if skipped is not None:
                skipped.append(item.name)
            continue
        os.rename(item, dest / item.name)
        moved += 1
    if dest == tmp:
        os.rename(tmp, target)
    return moved


def next_delay(fails: int) -> float:
    """Pause before a child is started again after `fails` failures in a row."""
    return 0 if fails <= 0 else min(5 * 2 ** (fails - 1), 900)


async def enabled_accounts(pool) -> list[int]:
    return [r["id"] for r in await pool.fetch("SELECT id FROM core.accounts WHERE enabled ORDER BY id")]


async def import_session(pool, account_id: int, data_dir: Path, key_dir: Path) -> bool:
    """Before each start of an account's child: session files newer than the stored row go into core.sessions (only
    account 1 has files). A key or file problem is an alert (sessions.import_or_alert); any other failure, such as
    the database being away, is logged and the child starts anyway: it reports what it finds itself.
    False: what the files hold is still unknown."""
    if account_id != 1:
        return True
    try:
        await sessions.import_or_alert(pool, 1, data_dir, key_dir)
        return True
    except sessions.FileUnreadable as e:
        log.error("a session file of account %s cannot be read: %s", account_id, e)
    except Exception:
        log.exception("importing the session files of account %s failed", account_id)
    return False


async def keep_running(argv: list[str], stop: asyncio.Event, on_start=None, delay=next_delay,
                       before_start=None, stop_wait: float = STOP_WAIT_SEC) -> int | None:
    """Run argv until stop is set, starting it again after it exits; before_start() is awaited before each start.
    Returns the last exit code."""
    fails, code = 0, None
    while not stop.is_set():
        if before_start:
            await before_start()
        if stop.is_set():
            break
        started = time.monotonic()
        proc = await asyncio.create_subprocess_exec(*argv)
        if on_start:
            on_start(proc.pid)
        waiter = asyncio.create_task(proc.wait())
        stopper = asyncio.create_task(stop.wait())
        await asyncio.wait({waiter, stopper}, return_when=asyncio.FIRST_COMPLETED)
        stopper.cancel()
        if not waiter.done():   # stopping: pass SIGTERM on, then wait (killed if it hangs)
            proc.send_signal(signal.SIGTERM)
            try:
                await asyncio.wait_for(asyncio.shield(waiter), stop_wait)
            except asyncio.TimeoutError:
                proc.kill()
            return await waiter
        code = waiter.result()
        if stop.is_set():
            break
        fails = 0 if time.monotonic() - started > STABLE_SEC else fails + 1
        pause = delay(fails)
        log.warning("%s exited with %s; again in %s s", " ".join(argv[-2:]), code, pause)
        try:
            await asyncio.wait_for(stop.wait(), pause)
        except asyncio.TimeoutError:
            pass
    return code


class Children:
    """keep_running for each account, each with its own stop: one starts, restarts and ends without the others.
    argv(account_id) is the command, before_start(account_id) is awaited before each start of it."""

    def __init__(self, argv: Callable[[int], list[str]], before_start=None, *, delay=next_delay,
                 stop_wait: float = STOP_WAIT_SEC) -> None:
        self.argv, self.before_start, self.delay, self.stop_wait = argv, before_start, delay, stop_wait
        self.pids: dict[int, int] = {}   # the last process started for each account
        self._running: dict[int, tuple[asyncio.Event, asyncio.Task]] = {}

    async def sync(self, wanted: set[int]) -> None:
        """Start what is missing, stop what is no longer wanted. keep_running ends by itself only when the process
        could not be started at all: that account is tried again here."""
        failed = {a for a, (_, task) in self._running.items() if task.done()}
        await self._end({a for a in self._running if a not in wanted} | failed)
        for a in sorted(wanted - self._running.keys()):
            self._start(a)

    async def restart(self, account_id: int, between=None) -> None:
        """between() is awaited when the old process has ended and the new one has not started."""
        await self._end({account_id} & self._running.keys())
        if between:
            await between()
        self._start(account_id)

    async def stop(self) -> None:
        await self._end(set(self._running))

    def _start(self, a: int) -> None:
        stop = asyncio.Event()
        self._running[a] = stop, asyncio.create_task(keep_running(
            self.argv(a), stop, on_start=partial(self.pids.__setitem__, a), delay=self.delay, stop_wait=self.stop_wait,
            before_start=partial(self.before_start, a) if self.before_start else None))

    async def _end(self, ids: set[int]) -> None:
        for a in ids:
            self._running[a][0].set()
        if ids:   # wait, not gather: when the caller is cancelled, the children still get their SIGTERM and are reaped
            await asyncio.wait([self._running[a][1] for a in ids])
        for a in ids:
            _, task = self._running.pop(a)
            self.pids.pop(a, None)
            if task.exception():
                log.error("account %s could not be started: %r", a, task.exception())


async def take_logins(pool, children: Children, data_dir: Path, key_dir: Path) -> None:
    if not await pool.fetchval("SELECT EXISTS (SELECT 1 FROM core.logins WHERE status = 'new')"):
        return
    # a file from `login` not imported yet would replace the login made in the panel on a later start: it goes first,
    # and while it cannot be read (the owner has the alert) the logins wait
    if not await import_session(pool, 1, data_dir, key_dir):
        log.warning("new logins wait until the session files can be imported")
        return

    async def old_stopped(a: int) -> None:
        try:
            await logins.old_stopped(pool, a)
        except Exception as e:  # noqa: BLE001 - the new process sets the same once it has logged in
            log.warning("account %s: the state of the new session is not set: %s", a, type(e).__name__)
    for a in await logins.accept(pool, key_dir):
        await children.restart(a, partial(old_stopped, a))


async def one_pass(pool, children: Children, data_dir: Path, key_dir: Path) -> set[int]:
    """Take over new logins, then run exactly the enabled accounts, whatever became of the logins. Returns them."""
    try:
        await take_logins(pool, children, data_dir, key_dir)
    except Exception as e:  # noqa: BLE001
        log.error("taking over new logins failed: %s", type(e).__name__)
    wanted = set(await enabled_accounts(pool))
    await children.sync(wanted)
    return wanted


async def watch(pool, children: Children, data_dir: Path, key_dir: Path, every: float = PASS_SEC) -> None:
    """one_pass again and again until cancelled. A failed one (the database is away) leaves the children as they are."""
    idle = False
    while True:
        try:
            wanted = await one_pass(pool, children, data_dir, key_dir)
            if not wanted and not idle:
                log.error("no enabled accounts in core.accounts: nothing to collect")
            idle = not wanted
        except Exception as e:  # noqa: BLE001
            log.error("looking for new accounts failed, the running ones go on: %s: %s", type(e).__name__, e)
        await asyncio.sleep(every)


async def supervise() -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    # an unmigrated database: stop before any file moves, so the old version started again finds them in place
    con = await asyncpg.connect(cfg.database_url)
    try:
        not_migrated = await schema.pending(con)
    finally:
        await con.close()
    if not_migrated:
        log.error("the database is still in the single-owner layout: media left in place")
        raise schema.MigrationPending()
    root = Path(cfg.media_root)
    skipped: list[str] = []
    # first of all: the indexer and the recognizer may already be waiting for acc_1
    moved = await asyncio.to_thread(move_legacy_media, root, 1, skipped)
    if moved:
        log.info("media: moved %s items into acc_1", moved)
    pool = await connect_db()   # kept for the passes and the session imports; each child opens its own pool
    try:
        await report_skipped(pool, skipped)
        if stop.is_set():
            return
        data_dir, key_dir = Path(cfg.session_file).parent, Path(cfg.key_dir)

        async def before_start(account_id: int) -> None:
            # a fresh install or a new account: nothing was moved, the readers wait for the folder
            (root / f"acc_{account_id}").mkdir(parents=True, exist_ok=True)
            await import_session(pool, account_id, data_dir, key_dir)
        children = Children(lambda a: [sys.executable, "-m", "reader", "collect-account", str(a)], before_start)
        watching = asyncio.create_task(watch(pool, children, data_dir, key_dir))
        stopping = asyncio.create_task(stop.wait())
        try:
            await asyncio.wait({watching, stopping}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (watching, stopping):   # a login being taken over is rolled back and stays new
                t.cancel()
            await asyncio.wait({watching, stopping})
            await children.stop()
    finally:
        await pool.close()
    log.info("stopped")


async def report_skipped(pool, names: list[str]) -> None:
    """Entries of the old layout that could not move (the name is taken in acc_1): logged once per new list and
    kept in state "media:skipped". Not an alert: the service works, only these files are left where they were. The panel
    shows it; no names: the problem is gone and so is the state."""
    if not names:
        await pool.execute("DELETE FROM state WHERE key = 'media:skipped'")
        return
    value = json.dumps(sorted(names), ensure_ascii=False)
    if await pool.fetchval("SELECT value FROM state WHERE key = 'media:skipped'") == value:
        return
    log.warning("media: left in place, the name is taken in acc_1: %s", ", ".join(sorted(names)[:20]))
    await set_state(pool, "media:skipped", value)
