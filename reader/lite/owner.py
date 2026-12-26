# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Which copy of the program holds the connection to Telegram.

Every window of an AI client starts a copy of its own, and Telegram ends a session used by two at once. So the first to
take the lock connects, collects and answers the live questions of all, over 127.0.0.1 with a token; the others read the
same database and wait for the lock. The system frees it when a process ends, however it ends. A copy that hangs keeps it:
to take over by force would be two connections."""
import asyncio
import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path

import httpx

from ..lang import tr
from . import home
from .store import VERSION

WAIT = 15.0     # for the next owner, when the last one has just ended
OTHER = 5.0     # for one of another version: it may be gone, and only its file is left
SETTLED = 10.0  # for all the copies of the last version to see that the database is of a newer one, and to end: run.behind()


def take(path: Path) -> int | None:
    """Keep what it returns open for as long as the lock is needed."""
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def ours(lock: int) -> bool:
    """On Windows a file that is open cannot be deleted. Elsewhere the one locked may be gone, and the next copy locks a new one."""
    if sys.platform == "win32":
        return True
    try:
        return os.path.samestat(os.fstat(lock), os.stat(home.LOCK))
    except OSError:
        return False


def forget() -> None:
    try:
        home.OWNER.unlink(missing_ok=True)
    except OSError:
        pass   # somebody is reading it: its port answers no more, that is enough


@contextmanager
def announced(port: int, token: str):
    """The others find the owner by this file."""
    home.write(home.OWNER, json.dumps({"pid": os.getpid(), "port": port, "token": token, "db": VERSION}))
    try:
        yield
    finally:
        forget()


def address() -> dict | None:
    try:
        return json.loads(home.read(home.OWNER))
    except (ValueError, OSError):
        return None


async def older(pool) -> dict | None:
    """Waits until no copy of an older version has the database: it does not know of what is new in this one. What is returned has not
    ended: it holds the connection to Telegram. An empty one has not said who it is: it is starting, or is not signed in."""
    began = time.monotonic()
    while True:
        new = await pool.fetchval("SELECT 1 FROM state WHERE key = 'upgraded' AND updated_at > now() - make_interval(secs => $1)", SETTLED)
        at = address()
        if at and at.get("db") == VERSION:
            at = None
        elif (lock := take(home.LOCK)) is not None:
            os.close(lock)   # nobody is connected, or it was killed, and only its file is left
            at = None
        else:
            at = at or {}
        if at is None and not new or time.monotonic() - began > WAIT:
            return at
        await asyncio.sleep(0.3)


async def ask(path: str, payload: dict, headers: dict[str, str]) -> httpx.Response:
    began = time.monotonic()
    while True:
        at = address()
        if at and at.get("db") != VERSION:   # it may not know what is asked for, and answers in another way
            if time.monotonic() - began > OTHER:
                raise ValueError(tr("another copy of this program, of another version, holds the connection to Telegram: close all AI clients and "
                                    "tg-reader-mcp serve, then open them again. The saved archive is available",
                                    "зʼєднання з Telegram тримає інша копія цієї програми, іншої версії: закрий усі AI-клієнти і tg-reader-mcp serve, "
                                    "потім відкрий знову. Збережене доступне"))
        elif at:
            try:
                # trust_env: a proxy of the computer must not get the token and the chats
                async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=2), trust_env=False) as http:
                    r = await http.post(f"http://127.0.0.1:{at['port']}{path}", json=payload,
                                        headers={**headers, "X-Internal-Token": at["token"]})
                if r.status_code != 401:   # 401: another program has the port now
                    return r
            except (httpx.ConnectError, httpx.ConnectTimeout):
                pass   # it has just ended
            except (httpx.ReadError, httpx.RemoteProtocolError):   # and in the middle of an answer
                if path == "/act":   # asked once more, a note would be written twice
                    raise
        if time.monotonic() - began > WAIT:
            raise httpx.ConnectError("nobody is connected to Telegram")
        await asyncio.sleep(0.3)
