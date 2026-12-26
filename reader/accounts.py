# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The Telegram accounts a service works with, and the tables of each: the services' SQL names no schema, it finds the
tables of an account through the search_path set for as long as a connection is taken for that account."""
import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import asyncpg

from . import schema
from .config import cfg

log = logging.getLogger("reader.accounts")

# what a service meets until the collector has made its role, set the password, and applied the schema and the grants
NOT_READY = (OSError, asyncpg.CannotConnectNowError, asyncpg.InvalidPasswordError,
             asyncpg.InvalidAuthorizationSpecificationError, asyncpg.InsufficientPrivilegeError,
             asyncpg.InvalidSchemaNameError, asyncpg.UndefinedTableError)


@dataclass(frozen=True)
class Account:
    id: int
    user_id: int
    tg_id: int | None
    title: str   # core.account_titles: the owner's label, else the name in Telegram, else "account <id>"


def media_dir(a: Account) -> Path:
    """Its attachments: the collector makes the folder, messages.media_path is relative to it."""
    return Path(cfg.media_root) / schema.schema_name("account", a.id)


async def listed(con, user_id: int | None = None) -> list[Account]:
    """Enabled accounts, of one user or of all."""
    return [Account(**r) for r in await con.fetch(
        "SELECT id, user_id, tg_id, title FROM core.account_titles "
        "WHERE enabled AND ($1::int IS NULL OR user_id = $1) ORDER BY id", user_id)]


class Tables:
    """The tables of one account or user, on connections shared with the others. Used as asyncpg's Pool, whose methods
    these are."""

    def __init__(self, pool: asyncpg.Pool, path: str) -> None:
        self._pool, self._path = pool, path

    @asynccontextmanager
    async def acquire(self, *, timeout: float | None = None) -> AsyncIterator[asyncpg.Connection]:
        # given back, it is reset: the next one to take it sets its own path. timeout: also for the answer and for giving back
        async with self._pool.acquire(timeout=timeout) as con:
            await con.execute(f"SET search_path = {self._path}", timeout=timeout)
            yield con

    async def execute(self, query: str, *args, **kwargs) -> str:
        async with self.acquire() as con:
            return await con.execute(query, *args, **kwargs)

    async def executemany(self, query: str, args, **kwargs) -> None:
        async with self.acquire() as con:
            return await con.executemany(query, args, **kwargs)

    async def fetch(self, query: str, *args, **kwargs) -> list[asyncpg.Record]:
        async with self.acquire() as con:
            return await con.fetch(query, *args, **kwargs)

    async def fetchrow(self, query: str, *args, **kwargs) -> asyncpg.Record | None:
        async with self.acquire() as con:
            return await con.fetchrow(query, *args, **kwargs)

    async def fetchval(self, query: str, *args, **kwargs):
        async with self.acquire() as con:
            return await con.fetchval(query, *args, **kwargs)


class Pools:
    """The connections of a service: max_size of them, however many accounts there are, since its role may open only so
    many (CONNECTION LIMIT in schema/core.sql). When all are taken, a query waits for its turn."""

    def __init__(self, url: str, max_size: int, *, pause: float = 5, tries: int = 60, connect: float = 60) -> None:
        self.url, self.max_size, self.pause, self.tries = url, max_size, pause, tries
        self.connect = connect   # seconds to wait for a connection to open
        self.ttl = 15.0   # seconds the list of accounts is kept
        self._pool: asyncpg.Pool | None = None
        self._tables: dict[str, Tables] = {}   # by search_path
        self._list: list[Account] | None = None
        self._read_at = 0.0
        self._reading: asyncio.Task | None = None
        self._pool_lock = asyncio.Lock()

    async def _shared(self) -> asyncpg.Pool:
        async with self._pool_lock:
            if self._pool is None:
                # min_size=0: nothing connects before the first query. No kept statements: one prepared on the tables of
                # an account fails on those of another whose columns stand in another order (an older database). The time
                # zone: the role may still have the previous one, until the collector has started
                self._pool = await asyncpg.create_pool(self.url, min_size=0, max_size=self.max_size, timeout=self.connect,
                                                       statement_cache_size=0, server_settings={"timezone": cfg.tz})
            return self._pool

    async def _at(self, path: str) -> Tables:
        pool = await self._shared()
        return self._tables.setdefault(path, Tables(pool, path))

    async def get(self, a: Account) -> Tables:
        return await self._at(schema.search_path(a.id, a.user_id))

    async def user(self, user_id: int) -> Tables:
        """The user's own tables and the views of all his accounts, no account's tables."""
        return await self._at(f"{schema.schema_name('user', user_id)}, public")

    async def all(self) -> list[Account]:
        """Enabled accounts. The first call waits until the collector has prepared the role; later errors go up.
        Calls that come together share one reading; shield: a cancelled caller does not end it for the others."""
        if self._list is None or time.monotonic() - self._read_at >= self.ttl:
            if self._reading is None or self._reading.done():
                self._reading = asyncio.create_task(self._read())
            await asyncio.shield(self._reading)
        return list(self._list)

    async def _read(self) -> None:
        pool = await self._shared()
        for left in range(self.tries - 1, -1, -1):
            try:
                self._list = await listed(pool)
                self._read_at = time.monotonic()
                return
            except NOT_READY as e:
                if self._list is not None or not left:
                    raise
                if left == self.tries - 1:
                    log.warning("waiting for the collector to prepare the database (%s)", type(e).__name__)
                await asyncio.sleep(self.pause)
        raise ValueError("tries must be at least 1")

    async def close(self) -> None:
        old, self._pool, self._tables = self._pool, None, {}   # at once: get() must not hand out a pool being closed
        if old:
            await old.close()
