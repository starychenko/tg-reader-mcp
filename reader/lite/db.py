# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""One SQLite file with the interface of asyncpg, as much of it as the collector, the indexer and the tools use.

One connection writes, a few read: a reader sees the last finished change and waits for nobody. Several processes may work
with one file (every window of an AI client starts a server of its own): they write in turn. SQLite blocks while it works,
so every statement runs in a thread of this pool."""
import asyncio
import json
import re
import sqlite3
import time
from collections.abc import AsyncIterator, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import asyncpg

from .functions import register
from .translate import translate

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
MICRO = timedelta(microseconds=1)
BUSY_SEC = 30          # for another process to finish its change
# the file or the disk is in trouble, not the query: the callers wait and try again
AWAY = {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_FULL, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_READONLY}
# SQLite keeps numbers, texts and nothing else: what a column holds is told by its name, the same in every table
TIMES = {"date", "last_date", "at", "last", "since", "stored_at", "edited_at", "created_at", "updated_at", "closed_at", "sent_at",
         "checked_at", "parsed_at", "asked_at", "undone_at", "decided_at", "done_at", "told_at"}
FLAGS = {"enabled", "mentioned", "out", "deleted", "team", "alert", "saved", "archived", "cut", "exact", "both", "capped",
         "backfill_done", "sent", "edit_hide"}
LISTS = {"folders", "cells", "hdr", "groups"}
DAYS = {"decided_on"}


def micros(moment: datetime) -> int:
    return (moment - EPOCH) // MICRO


def _bound(v):
    """A parameter as SQLite takes it."""
    if isinstance(v, datetime):
        if v.tzinfo is None:
            raise asyncpg.DataError("a moment without a time zone")
        return micros(v)
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, timedelta):
        return v // MICRO
    if isinstance(v, (list, tuple, set, frozenset)):
        return json.dumps([_bound(x) if isinstance(x, str) else x for x in v], ensure_ascii=False)
    if isinstance(v, str) and "\0" in v:   # Postgres takes none, and what hides secrets in the answers counts on it
        return v.replace("\0", "")
    return v


def _moment(v):
    # a flag or a count may have the same name: a moment has 15 digits or more
    return EPOCH + timedelta(microseconds=v) if type(v) is int and v > 10 ** 14 else v


def _flag(v):
    return bool(v) if v in (0, 1) else v


def _list(v):
    return json.loads(v) if isinstance(v, str) else v


def _day(v):
    return date.fromisoformat(v) if isinstance(v, str) else v


@lru_cache(maxsize=1000)
def _shape(columns: tuple[str, ...]) -> tuple[dict[str, int], list[tuple]]:
    """Where each name stands (of two alike, the last one, as asyncpg has it), and what is to be done with which value."""
    todo = []
    for i, name in enumerate(columns):
        plain = m[1] if (m := re.fullmatch(r"(?:max|min)\((?:\w+\.)?(\w+)\)", name)) else name
        for names, how in ((TIMES, _moment), (FLAGS, _flag), (LISTS, _list), (DAYS, _day)):
            if plain in names:
                todo.append((i, how))
    return {name: i for i, name in enumerate(columns)}, todo


class Record:
    """A row: by name, by number, as a sequence of its values."""
    __slots__ = ("_index", "_values")

    def __init__(self, index: dict[str, int], values: list) -> None:
        self._index, self._values = index, values

    def __getitem__(self, key):
        return self._values[self._index[key] if isinstance(key, str) else key]

    def __iter__(self):
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __contains__(self, name) -> bool:
        return name in self._index

    def __eq__(self, other) -> bool:
        return tuple(self) == tuple(other) if isinstance(other, (Record, tuple)) else NotImplemented

    def __hash__(self) -> int:
        return hash(tuple(self))

    def __repr__(self) -> str:
        return f"<Record {' '.join(f'{k}={self[k]!r}' for k in self._index)}>"

    def get(self, name: str, default=None):
        return self[name] if name in self._index else default

    def keys(self):
        return self._index.keys()

    def values(self):
        return iter(self._values)

    def items(self):
        return ((k, self[k]) for k in self._index)


def _records(cursor: sqlite3.Cursor) -> list[Record]:
    if cursor.description is None:
        return []
    index, todo = _shape(tuple(c[0] for c in cursor.description))
    out = []
    for row in cursor:
        values = list(row)
        for i, how in todo:
            if values[i] is not None:
                values[i] = how(values[i])
        out.append(Record(index, values))
    return out


def told_apart(e: Exception) -> Exception:
    """The error the callers know, for one of SQLite."""
    text = str(e)
    if isinstance(e, sqlite3.IntegrityError):
        for word, kind in (("UNIQUE", asyncpg.UniqueViolationError), ("PRIMARY KEY", asyncpg.UniqueViolationError),
                           ("FOREIGN KEY", asyncpg.ForeignKeyViolationError), ("CHECK", asyncpg.CheckViolationError),
                           ("NOT NULL", asyncpg.NotNullViolationError)):
            if word in text:
                return kind(text)
        return asyncpg.IntegrityConstraintViolationError(text)
    if isinstance(e, (OverflowError, UnicodeEncodeError)):
        return asyncpg.DataError(text)
    if getattr(e, "sqlite_errorcode", 0) & 0xff in AWAY:
        return asyncpg.CannotConnectNowError(text)
    if "interrupted" in text:
        return asyncpg.QueryCanceledError(text)
    if "syntax error" in text:
        return asyncpg.PostgresSyntaxError(text)
    if isinstance(e, sqlite3.Error):
        return asyncpg.PostgresError(text)
    return e


class Connection:
    """One connection of the pool while somebody has it."""

    def __init__(self, pool: "Pool", raw: "_Raw") -> None:
        self._pool, self._raw, self._depth = pool, raw, 0

    def _prepared(self, query: str, args: tuple) -> tuple[str, list]:
        st = translate(query)
        if len(args) != st.params:
            raise asyncpg.InterfaceError(f"the query expects {st.params} arguments, {len(args)} given")
        return st.sql, [_bound(a) for a in args] + ([time.time_ns() // 1000] if st.now else [])

    async def execute(self, query: str, *args, timeout: float | None = None) -> str:
        del timeout   # a statement waits for BUSY_SEC at most
        if special := self._pool.special(query):
            return await special(self, *args)
        sql, bound = self._prepared(query, args)

        def run(con: sqlite3.Connection) -> str:
            cur = con.execute(sql, bound)
            cur.fetchall()
            word = sql.split(None, 1)[0].upper()
            return f"INSERT 0 {cur.rowcount}" if word == "INSERT" else f"{word} {max(cur.rowcount, 0)}"
        return await self._raw.run(run)

    async def executemany(self, query: str, args: Iterable, timeout: float | None = None) -> None:
        del timeout
        rows = [self._prepared(query, tuple(a)) for a in args]

        def run(con: sqlite3.Connection) -> None:
            own = not con.in_transaction
            if own:
                con.execute("BEGIN IMMEDIATE")
            try:
                for sql, bound in rows:
                    con.execute(sql, bound)
                if own:
                    con.execute("COMMIT")
            except BaseException:
                if own and con.in_transaction:
                    con.execute("ROLLBACK")
                raise
        if rows:
            await self._raw.run(run)

    async def copy_records_to_table(self, table: str, *, records: Iterable, columns: list[str]) -> None:
        marks = ", ".join(f"${i + 1}" for i in range(len(columns)))
        await self.executemany(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({marks})", records)

    async def fetch(self, query: str, *args, timeout: float | None = None) -> list[Record]:
        del timeout
        if special := self._pool.special(query):
            return await special(self, *args)
        sql, bound = self._prepared(query, args)
        return await self._raw.run(lambda con: _records(con.execute(sql, bound)))

    async def fetchrow(self, query: str, *args, timeout: float | None = None) -> Record | None:
        rows = await self.fetch(query, *args, timeout=timeout)
        return rows[0] if rows else None

    async def fetchval(self, query: str, *args, timeout: float | None = None):
        row = await self.fetchrow(query, *args, timeout=timeout)
        return row[0] if row else None

    @asynccontextmanager
    async def transaction(self, *, readonly: bool = False) -> AsyncIterator[None]:
        """Inside another one: a part of it that can be taken back alone."""
        del readonly
        mark = f"part_{self._depth}"
        begin, commit, back = ("BEGIN IMMEDIATE", "COMMIT", ("ROLLBACK",)) if not self._depth else \
            (f"SAVEPOINT {mark}", f"RELEASE {mark}", (f"ROLLBACK TO {mark}", f"RELEASE {mark}"))
        begun = False
        self._depth += 1

        def start(con: sqlite3.Connection) -> None:
            nonlocal begun
            con.execute(begin)
            begun = True

        def undo(con: sqlite3.Connection) -> None:
            if begun and con.in_transaction:   # SQLite may have taken it back itself: an interrupted change, a full disk
                for statement in back:
                    con.execute(statement)
        try:
            await self._raw.run(start)   # cancelled, it may have begun all the same
            yield
            await self._raw.run(lambda con: con.execute(commit), whole=True)
        except BaseException:
            await self._raw.run(undo, whole=True)
            raise
        finally:
            self._depth -= 1


class _Raw:
    """A connection of sqlite3 and the thread it works in."""

    def __init__(self, path: Path, name: str, read_only: bool) -> None:
        self.path, self.read_only = path, read_only
        self.con: sqlite3.Connection | None = None
        self.thread = ThreadPoolExecutor(1, thread_name_prefix=name)

    def _open(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=BUSY_SEC, isolation_level=None, check_same_thread=False, cached_statements=300)
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA synchronous = NORMAL")
        con.execute("PRAGMA secure_delete = ON")   # what is deleted is not left in the free pages of the file
        if self.read_only:
            con.execute("PRAGMA query_only = ON")
        else:
            until = time.monotonic() + BUSY_SEC
            while con.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                try:
                    con.execute("PRAGMA journal_mode = WAL")
                except sqlite3.OperationalError:   # another copy is making the file: SQLite does not wait here by itself
                    if time.monotonic() > until:
                        raise
                    time.sleep(0.02)
        register(con)
        return con

    async def run(self, work, whole: bool = False):
        """work(connection) in the thread. Cancelled, it is interrupted and waited for: the next one to take the connection
        finds it free. whole: it is let to finish."""
        def job():
            if self.con is None:
                self.con = self._open()
            return work(self.con)
        try:
            done = asyncio.get_running_loop().run_in_executor(self.thread, job)
        except RuntimeError:
            raise asyncpg.InterfaceError("the database is closed") from None
        try:
            return await asyncio.shield(done)
        except asyncio.CancelledError:
            while not done.done():
                if self.con is not None and not whole:
                    self.con.interrupt()   # again and again: the statement may not have begun at the first one
                try:
                    await asyncio.wait([done], timeout=0.05)
                except asyncio.CancelledError:
                    pass
            if not done.cancelled():
                done.exception()   # nobody will ask for it
            raise
        except (sqlite3.Error, OverflowError, UnicodeEncodeError) as e:
            raise told_apart(e) from e

    def close(self) -> None:
        def job():
            if self.con is not None:
                self.con.close()
        self.thread.submit(job)
        self.thread.shutdown(wait=True)


class Pool:
    def __init__(self, path: str | Path, readers: int = 3) -> None:
        self.path = Path(path)
        self._writer = _Raw(self.path, "sqlite-write", False)
        self._turn = asyncio.Lock()   # to write
        self._all = [_Raw(self.path, f"sqlite-read-{i}", True) for i in range(readers)]
        self._free: asyncio.Queue[_Raw] = asyncio.Queue()
        for raw in self._all:
            self._free.put_nowait(raw)
        self._special: dict[str, object] = {}
        self._closed = False

    # ---------- statements that SQLite has no words for ----------
    def replace(self, mark: str, call) -> None:
        """A query with this in it is done by call(connection, *arguments) instead."""
        self._special[mark] = call

    def special(self, query: str):
        return next((call for mark, call in self._special.items() if mark in query), None)

    # ---------- as asyncpg.Pool ----------
    @asynccontextmanager
    async def acquire(self, *, timeout: float | None = None) -> AsyncIterator[Connection]:
        """The connection that writes: whoever takes one is going to change something."""
        self._check()
        async with asyncio.timeout(timeout):
            await self._turn.acquire()
        try:
            yield Connection(self, self._writer)
        finally:
            self._turn.release()

    @asynccontextmanager
    async def _reader(self) -> AsyncIterator[Connection]:
        self._check()
        raw = await self._free.get()
        try:
            yield Connection(self, raw)
        finally:
            self._free.put_nowait(raw)

    def _check(self) -> None:
        if self._closed:
            raise asyncpg.InterfaceError("the database is closed")

    def _for(self, query: str):
        return self.acquire() if self.special(query) or translate(query).write else self._reader()

    async def execute(self, query: str, *args, timeout: float | None = None) -> str:
        async with self.acquire(timeout=timeout) as con:
            return await con.execute(query, *args)

    async def executemany(self, query: str, args: Iterable, timeout: float | None = None) -> None:
        async with self.acquire(timeout=timeout) as con:
            await con.executemany(query, args)

    async def fetch(self, query: str, *args, timeout: float | None = None) -> list[Record]:
        del timeout
        async with self._for(query) as con:
            return await con.fetch(query, *args)

    async def fetchrow(self, query: str, *args, timeout: float | None = None) -> Record | None:
        rows = await self.fetch(query, *args, timeout=timeout)
        return rows[0] if rows else None

    async def fetchval(self, query: str, *args, timeout: float | None = None):
        row = await self.fetchrow(query, *args, timeout=timeout)
        return row[0] if row else None

    async def script(self, sql: str) -> None:
        """Statements of SQLite itself, one after another: the tables."""
        async with self.acquire():
            await self._writer.run(lambda con: con.executescript(sql), whole=True)

    async def change(self, work):
        """work(connection of SQLite), to its end."""
        async with self.acquire():
            return await self._writer.run(work, whole=True)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        async with self._turn:
            for raw in (*self._all, self._writer):   # the writer last: it folds the journal into the file
                await asyncio.to_thread(raw.close)
