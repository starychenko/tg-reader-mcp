"""Recognition of voice and photos against a real, EMPTY Postgres and stand-ins of the services (nothing goes outside);
then the indexer: which files it takes, and how many times.

    DATABASE_URL=postgresql://reader:pw@localhost:5432/reader python tests/recognize.py
"""
import asyncio
import io
import json
import os
import signal
import struct
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

OWNER, PW = os.environ["DATABASE_URL"], "itRec1234567890ab"
REC, IDX = (f"postgresql://{role}:{PW}@{urlsplit(OWNER).hostname}:{urlsplit(OWNER).port or 5432}/reader"
            for role in ("recognizer_app", "indexer_app"))
MEDIA_ROOT = Path(tempfile.mkdtemp())
MEDIA = MEDIA_ROOT / "acc_1"
MEDIA.mkdir()
os.environ.update({"RECOGNIZER_DB_PASSWORD": PW, "RECOGNIZER_DATABASE_URL": REC, "INDEXER_DB_PASSWORD": PW, "INDEXER_DATABASE_URL": IDX,
                   "MEDIA_ROOT": str(MEDIA_ROOT), "READ_FOLDERS": "Work", "ANTHROPIC_BASE_URL": "http://127.0.0.1:8098"})

import asyncpg  # noqa: E402
import httpx  # noqa: E402
from aiohttp import web  # noqa: E402
from PIL import Image  # noqa: E402

from reader import accounts, collect, common, indexer, recognizer, schema, settings  # noqa: E402
from reader.config import cfg  # noqa: E402

WORK, HOME = -1001, 11
KEY = "k" * 40


RATE = 500   # bytes a second: as small as a real recording gets


def ogg(seconds: float) -> bytes:
    return b"OggS\x00\x02" + bytes(60) + b"OggS\x00\x04" + struct.pack("<q", int(seconds * 48000)) + bytes(int(seconds * RATE))


def mp4(seconds: int) -> bytes:
    return (b"\x00\x00\x00\x18ftypmp42" + bytes(8) + b"\x00\x00\x00\x6cmvhd" + bytes(12) + struct.pack(">II", 1000, seconds * 1000)
            + bytes(80 + seconds * RATE))


FORGED = b"OggS\x00\x02" + bytes(30) + b"OggS\x00\x04" + struct.pack("<q", 2 ** 55) + bytes(10)


async def until(check, what: str) -> None:
    for _ in range(200):
        if await check():
            return
        await asyncio.sleep(0.02)
    raise AssertionError(what)


async def service_away(pool, rp) -> None:
    """The service is away for hours, or refuses everything for a day: when it is back every file is recognized."""
    await pool.execute("DELETE FROM messages; DELETE FROM recognition_usage; UPDATE secrets SET status = 'ok'")
    await pool.execute("INSERT INTO user_settings (key, value) VALUES ('stt_on', 'true'), ('stt_month_hours', '100')")
    seen, bad = [], set()
    folder = MEDIA / str(WORK)

    async def stt(req: httpx.Request) -> httpx.Response:
        body = req.read()
        seen.append(body)
        if mode == "no network" or any(b in body for b in bad):
            raise httpx.ConnectError("away")
        return httpx.Response(200, text="<html>Maintenance") if mode == "a page" else httpx.Response(mode, json={"text": "слова"})

    async def add(mid) -> None:
        (folder / f"{mid}.bin").write_bytes(ogg(5) + b"#%d#" % mid)
        await pool.execute("INSERT INTO messages (chat_id, msg_id, date, media_kind, media_status, media_path) VALUES "
                           "($1, $2, now() - make_interval(mins => $2::bigint::int), 'voice', 'stored', $3)", WORK, mid, f"{WORK}/{mid}.bin")
    http = httpx.AsyncClient(transport=httpx.MockTransport(stt))

    async def hours(n: float, idle: float = 600) -> None:
        """The pauses are not waited for: the end of the stop and the dates of what is recorded are moved back instead."""
        nonlocal cleaned, loaded
        left = n * 3600
        while left > 0:
            asked = len(seen)
            wait = await q.step(await settings.values(rp))
            wait = wait if len(seen) > asked else max(wait, idle)
            left -= wait
            if cleaned is not None:   # the collector: removes old files every hour, downloads what was asked for
                cleaned += wait
                if cleaned >= 3600:
                    cleaned = 0
                    await pool.execute("UPDATE messages SET media_status = 'expired', media_path = NULL WHERE media_status = 'stored'")
                done = await pool.execute("UPDATE messages SET media_status = 'stored', media_path = chat_id || '/' || msg_id || '.bin' "
                                          "WHERE media_status = 'pending'")
                loaded += int(done.split()[1])
            q.stopped = q.stopped and (*q.stopped[:2], q.stopped[2] - wait)
            await pool.execute("UPDATE recognition SET at = at - make_interval(secs => $1)", wait)

    async def left() -> int:
        return await pool.fetchval("SELECT count(*) FROM messages WHERE recognized = ''")
    q, mode, cleaned, loaded = recognizer.Queue(rp, http, "voice", MEDIA), 200, None, 0
    await add(100)
    await hours(0.1)
    assert await left() == 0
    for i in range(1, 31):
        await add(i)
    for mode, n, most in (("no network", 6, 25), ("no network", 6, 25), (429, 6, 25), (400, 24, 55), ("a page", 6, 20)):
        before = len(seen)
        await hours(n)
        assert await left() == 30 and len(seen) - before < most, (mode, len(seen) - before)
        assert "сервіс" in q.note, (mode, q.note)   # the panel says why the queue stands
        assert await pool.fetchval("SELECT status FROM secrets WHERE name = 'elevenlabs'") == "ok" or mode in (400, "a page")
        q = recognizer.Queue(rp, http, "voice", MEDIA)   # restarted, not once
    assert await pool.fetchval("SELECT max(tries) FROM recognition WHERE status = 'error'") == 1
    mode = 200
    await hours(4)
    assert await left() == 0 and q.note == "" and await pool.fetchval("SELECT status FROM secrets WHERE name = 'elevenlabs'") == "ok"

    # the files themselves are the reason: the others do not wait for them, and they are given up on in the end
    await pool.execute("DELETE FROM messages")
    for i in range(1, 11):
        await add(i)
    bad |= {b"#%d#" % i for i in range(1, 4)}
    await hours(3)
    assert {r[0] for r in await pool.fetch("SELECT msg_id FROM messages WHERE recognized = ''")} == {1, 2, 3}
    for i in range(11, 24):
        await add(i)
        await hours(1.5)
    asked = len(seen)
    await hours(12)
    assert await left() == 3 and len(seen) == asked and (q.waiting, q.note) == (0, "")

    bad.clear()
    # the database is lost at the moment the queue stops: it goes on when both are back
    await pool.execute("DELETE FROM messages")
    await add(1)
    await add(2)
    mode = "no network"
    for _ in range(9):
        await q.step(await settings.values(rp))
    await pool.execute("REVOKE INSERT ON recognition FROM recognizer_app")
    with unittest.TestCase().assertRaises(asyncpg.InsufficientPrivilegeError):
        await q.step(await settings.values(rp))
    await pool.execute("GRANT INSERT ON recognition TO recognizer_app")
    mode = 200
    await hours(2)
    assert await left() == 0

    # or after the service has answered: what is paid for waits for the database, and the file is neither sent nor counted twice
    await pool.execute("DELETE FROM messages; DELETE FROM recognition_usage")
    await add(1)
    asked = len(seen)
    await pool.execute("REVOKE INSERT ON recognition FROM recognizer_app")
    with patch.object(recognizer, "PAUSE_DB", 0.02), unittest.TestCase().assertLogs("recognize", "ERROR"):
        task = asyncio.create_task(q.step(await settings.values(rp)))
        await until(lambda: asyncio.sleep(0, "база" in q.note), "the queue says nothing")
        await asyncio.sleep(0.2)
        assert not task.done() and len(seen) == asked + 1
        await pool.execute("GRANT INSERT ON recognition TO recognizer_app")
        await asyncio.wait_for(task, 5)
    assert len(seen) == asked + 1 and await left() == 0 and await pool.fetchval("SELECT sum(n) FROM recognition_usage") == 1

    # nothing but old files, removed again before their turn: one is asked for after each pause, all of them when the service is back
    await pool.execute("DELETE FROM messages; INSERT INTO user_settings (key, value) VALUES ('stt_old', 'true')")
    for i in range(1, 41):
        await add(i)
    await pool.execute("UPDATE messages SET media_status = 'expired', media_path = NULL")
    mode, cleaned = "no network", 0
    await hours(1)
    asked, loaded = len(seen), 0
    await hours(6)
    assert 6 <= len(seen) - asked <= 12 and loaded <= 12 and await left() == 40, (len(seen) - asked, loaded)
    mode = 200
    await hours(6)
    assert await left() == 0 and q.note == ""

    # one file alone, which is never taken: tried less and less often, after a restart and when it is an old one too
    for service, mode, bad, cleaned in (("works", 200, {b"#1#"}, None), ("", 200, {b"#1#"}, 0), ("works", 400, set(), 0), ("", 400, set(), None)):
        await pool.execute("DELETE FROM messages")
        q = recognizer.Queue(rp, http, "voice", MEDIA)
        q.service = service
        await add(1)
        asked, loaded = len(seen), 0
        await hours(7 * 24, 3600)
        assert await left() == 1 and len(seen) - asked < 25 and loaded < 25, (service, mode, len(seen) - asked, loaded)
    # but not given up on when it was the service
    bad, cleaned = set(), None
    for mode, n in (("no network", 5), (429, 24)):
        await pool.execute("DELETE FROM messages")
        q = recognizer.Queue(rp, http, "voice", MEDIA)
        q.service = "works"
        await add(1)
        await hours(n)
        assert await left() == 1
        mode = 200
        await hours(n)
        assert await left() == 0 and q.note == "", (n, q.note)

    # another key, model or language: nothing is known about the service with it, the next file goes at once
    setting = "INSERT INTO user_settings (key, value) VALUES ('{}', '\"{}\"')"
    for change in ("UPDATE secrets SET value = repeat('n', 40), status = ''", setting.format("stt_model", "elevenlabs/scribe_v2"),
                   setting.format("stt_lang", "uk")):
        for mode in (400, "no network"):
            await pool.execute("DELETE FROM messages")
            q = recognizer.Queue(rp, http, "voice", MEDIA)
            for i in range(1, 4):
                await add(i)
            await hours(24)
            assert await left() == 3 and "сервіс" in q.note
            await pool.execute(change)
            asked, away, mode = len(seen), mode, 200
            await q.step(await settings.values(rp))
            assert (len(seen), await left(), q.note) == (asked + 1, 2, ""), (change, away, q.note)
            await hours(2)
            assert await left() == 0
            await pool.execute("DELETE FROM user_settings WHERE key IN ('stt_model', 'stt_lang')")
            await pool.execute("UPDATE secrets SET value = $1", KEY)
    await pool.execute("DELETE FROM messages; DELETE FROM user_settings")


async def files(pool) -> None:
    """The indexer: a long paragraph is found to its last word; a file is read again once after the parser has changed,
    and once more when the first try was cut short."""
    pools = accounts.Pools(IDX, 1)
    ip = await pools.get((await pools.all())[0])

    async def add(mid, name, text, status="stored") -> str:
        (MEDIA / f"{mid}.f").write_text(text, encoding="utf-8")
        await pool.execute("INSERT INTO messages (chat_id, msg_id, date, media_kind, media_status, media_path, media_name) "
                           "VALUES ($1, $2, now(), 'doc', $3, $4, $5)", WORK, mid, status, f"{mid}.f", name)
        return f"{mid}.f:0"

    async def lines(mid):
        return [r[0] for r in await pool.fetch("SELECT line FROM doc_rows WHERE msg_id = $1 ORDER BY row_num", mid)]

    async def state(mid):
        return await pool.fetchrow("SELECT kind, error, parsed_at FROM doc_files WHERE msg_id = $1", mid)

    async def once():
        return await indexer.index_once(ip, MEDIA)
    await add(100, "нарада.txt", " ".join(["слово"] * 1000) + " домовленість")
    assert await once() == 1 and len(await lines(100)) == 4 and "домовленість" in (await lines(100))[-1] and await once() == 0

    # what the parser before this one left: read again where the file is still here; Excel as it was
    for mid, name, kind, error, status in ((101, "a.csv", "csv", None, "stored"), (102, "b.xlsx", "excel", None, "stored"),
                                           (103, "c.csv", "csv", None, "expired"), (104, "d.csv", "", "не вдалося розібрати (KeyError)", "stored"),
                                           (105, "e.csv", "", "розбір не завершився", "stored")):
        source = await add(mid, name, "Ціна, грн;Сума, грн\n1;2\n", status)
        await pool.execute("INSERT INTO doc_files (chat_id, msg_id, source, name, kind, error) VALUES ($1, $2, $3, $4, $5, $6)",
                           WORK, mid, source, name, kind, error)
        await pool.execute("INSERT INTO doc_rows (chat_id, msg_id, sheet, row_num, cells, line) VALUES ($1, $2, 0, 1, '{x}', 'x')", WORK, mid)
    assert await once() == 3
    assert [await lines(i) for i in range(101, 106)] == [["Ціна, грн | Сума, грн", "1 | 2"], ["x"], ["x"]] + [["Ціна, грн | Сума, грн", "1 | 2"]] * 2
    assert await once() == 0

    # the process ended in the middle of a file: it is taken once more, a file that ends it every time is not taken a third time
    class Killed(BaseException):
        """The end of the process, as far as the database can tell."""

    def killed(*_):
        raise Killed
    started, go = threading.Event(), threading.Event()

    def slow(*_):
        started.set()
        go.wait(10)
        return "err", "ніхто не чекав"

    async def cut_short() -> None:
        with patch.object(indexer, "parse_isolated", killed), unittest.TestCase().assertRaises(Killed):
            await once()
    await add(110, "f.csv", "а;б\n")
    await cut_short()
    assert (await state(110))["error"] == "розбір не завершився"   # search_files knows these words
    assert await once() == 1 and await lines(110) == ["а | б"] and await once() == 0
    await add(111, "g.csv", "а;б\n")
    await cut_short()
    await cut_short()
    assert await once() == 0 and (await state(111))["error"] == "розбір не завершився двічі"
    # told to stop, as every update does it: not one of the tries of the file, while it is read and while its rows are written
    await add(113, "i.csv", "а;б\n")

    async def stop(what: str, instead) -> None:
        started.clear()
        go.clear()
        with patch.object(indexer, what, instead):
            task = asyncio.create_task(once())
            await asyncio.to_thread(started.wait, 10)
            task.cancel()
            await asyncio.wait([task])
        go.set()
        assert task.cancelled() and await state(113) is None, (what, await state(113))
    store = indexer.store

    async def slow_store(pool, r, source, result):
        if result[0] == "ok":
            started.set()
            await asyncio.sleep(10)
        return await store(pool, r, source, result)
    for _ in range(2):
        await stop("parse_isolated", slow)
        await stop("store", slow_store)
    assert await once() == 1 and await lines(113) == ["а | б"]
    # another file in the message while the old one was being read: what was in the old one goes, also when the new one is
    # nothing to parse; the same file stays, removed from the disk to keep the limits or not
    parse, col = indexer.parse_isolated, collect.Collector(pool, None)

    async def replace(mid, kind, size, status):
        media = SimpleNamespace(photo=None, document=SimpleNamespace(id=7))
        with patch.object(cfg, "media_dir", str(MEDIA)):
            await col.drop_replaced(WORK, SimpleNamespace(id=mid, edit_date=datetime.now(timezone.utc), media=media), kind, size, status)
        await pool.execute("UPDATE messages SET media_kind = $2, media_size = $3 WHERE msg_id = $1", mid, kind, size)   # as UPSERT

    async def removed(mid, status):
        await pool.execute("UPDATE messages SET media_path = NULL, media_status = $2 WHERE msg_id = $1", mid, status)
    for mid, change in ((140, replace(140, "photo", 70000, "pending")), (141, replace(141, "doc", 60 * 1024 ** 2, "too_big")),
                        (142, removed(142, "evicted")), (143, removed(143, "expired"))):
        await add(mid, "прайс.csv" if mid % 2 else "прайс.xlsx", "Товар;Закупівля\nКуля;999\n")
        await pool.execute("UPDATE messages SET media_size = 50, media_id = 5 WHERE msg_id = $1", mid)

        def meanwhile(path, name, *args, loop=asyncio.get_running_loop(), change=change):
            result = parse(path, "прайс.csv", *args)
            asyncio.run_coroutine_threadsafe(change, loop).result(10)
            result[1].kind = "excel" if name.endswith(".xlsx") else "csv"   # its source is written in another way
            return result
        with patch.object(indexer, "parse_isolated", meanwhile):
            assert await once() == 1
        for _ in range(2):
            assert await once() == 0
            assert await lines(mid) == ([] if mid < 142 else ["Товар | Закупівля", "Куля | 999"]), (mid, await lines(mid))
    # the database went away while a file was being read
    await add(112, "h.csv", "а;б\n")
    started.clear()
    go.clear()
    with patch.object(indexer, "parse_isolated", slow):
        task = asyncio.create_task(once())
        await asyncio.to_thread(started.wait, 10)
        await pool.execute("ALTER ROLE indexer_app NOLOGIN")
        await pool.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'indexer_app'")
        go.set()
        with unittest.TestCase().assertLogs("indexer", "ERROR"):
            await asyncio.wait([task])
    assert task.exception() is not None
    await pool.execute("ALTER ROLE indexer_app LOGIN")
    assert await once() == 1 and await lines(112) == ["а | б"]
    # and was away when the service was told to stop, as when the whole server goes down: it stops all the same
    await add(114, "k.csv", "а;б\n")
    started.clear()
    go.clear()
    with patch.object(indexer, "parse_isolated", slow):
        task = asyncio.create_task(once())
        await asyncio.to_thread(started.wait, 10)
        await pool.execute("ALTER ROLE indexer_app NOLOGIN")
        await pool.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = 'indexer_app'")
        with unittest.TestCase().assertLogs("indexer", "WARNING"):
            task.cancel()
            await asyncio.wait([task])
            go.set()
            assert task.cancelled(), task
    await pool.execute("ALTER ROLE indexer_app LOGIN")
    assert await once() == 1 and await lines(114) == ["а | б"]
    # or nobody answers there any more, neither a new connection nor the one that is open: docker waits 10 seconds
    silent, links = asyncio.Event(), []

    async def pipe(r, w) -> None:
        while (data := await r.read(65536)) and not silent.is_set():
            w.write(data)

    async def link(r, w) -> None:
        links.append(w)
        if not silent.is_set():
            r2, w2 = await asyncio.open_connection(urlsplit(IDX).hostname, urlsplit(IDX).port)
            links.append(w2)
            await asyncio.gather(pipe(r, w2), pipe(r2, w))
    between = await asyncio.start_server(link, "127.0.0.1", 0)
    far = accounts.Pools(IDX.replace(urlsplit(IDX).netloc.split("@")[1], "127.0.0.1:%d" % between.sockets[0].getsockname()[1]), 1)
    for mid, closed in ((121, True), (122, False)):
        far_pool = await far.get((await pools.all())[0])
        await add(mid, "m.csv", "а;б\n")
        started.clear()
        go.clear()
        with patch.object(indexer, "parse_isolated", slow), unittest.TestCase().assertLogs("indexer", "WARNING"):
            task = asyncio.create_task(indexer.index_once(far_pool, MEDIA))
            await asyncio.to_thread(started.wait, 10)
            silent.set()
            if closed:
                for w in links:
                    w.close()
                await asyncio.sleep(0.1)
            task.cancel()
            await asyncio.wait([task], timeout=8)
            go.set()
            assert task.done() and task.cancelled(), closed
        silent.clear()
        assert await once() == 1 and await lines(mid) == ["а | б"]
    for w in links:
        w.close()
    between.close()
    await far.close()

    # the connection goes at the very moment of the stop, in the middle of a transaction: asyncpg raises an error of its own
    # in place of the cancellation. The service stops all the same, whether the database is back at once or not
    async def cut(back: bool) -> None:
        con = await asyncpg.connect(OWNER)
        if not back:
            await con.execute("ALTER ROLE indexer_app NOLOGIN")
        await con.execute("SELECT pg_terminate_backend(pid, 5000) FROM pg_stat_activity WHERE usename = 'indexer_app'")
        await con.close()
    for mid, where, back in ((115, "SELECT 1 FROM messages FOR UPDATE", True), (116, "SELECT 1 FROM messages FOR UPDATE", False),
                             (117, "LOCK TABLE doc_rows IN SHARE MODE", True), (118, "LOCK TABLE doc_rows IN SHARE MODE", False)):
        await add(mid, "l.csv", "а;б\n")
        async with pool.acquire() as busy, busy.transaction():
            await busy.execute(where)   # the first keeps it at the mark of a try, the second at the rows
            task = asyncio.create_task(indexer.index_all(pools, set()))
            async with asyncio.timeout(20):
                while not await busy.fetchval("SELECT count(*) FROM pg_locks WHERE NOT granted"):
                    await asyncio.sleep(0.01)
            thread = threading.Thread(target=asyncio.run, args=[cut(back)])   # this loop must not see it before the stop
            thread.start()
            thread.join()
            task.cancel()
        await asyncio.wait([task])
        await pool.execute("ALTER ROLE indexer_app LOGIN")
        assert task.cancelled(), (where, back, task, await state(mid))
        assert not back or await state(mid) is None, (where, await state(mid))   # not one of the tries of the file
        assert await once() == 1 and await lines(mid) == ["а | б"]
    await pools.close()

    # docker stop: the service ends at once, however long the file takes, and the file waits for the next start
    (MEDIA / "120.f").unlink(missing_ok=True)
    os.mkfifo(MEDIA / "120.f")   # who reads it waits for ever
    await pool.execute("INSERT INTO messages (chat_id, msg_id, date, media_kind, media_status, media_path, media_name) "
                       "VALUES ($1, 120, now(), 'doc', 'stored', '120.f', 'j.csv')", WORK)
    p = await asyncio.create_subprocess_exec(sys.executable, "-m", "reader", "index", stdout=asyncio.subprocess.PIPE,
                                             stderr=asyncio.subprocess.STDOUT)
    try:
        async with asyncio.timeout(30):
            while await state(120) is None:
                await asyncio.sleep(0.05)
            p.send_signal(signal.SIGTERM)
        out = (await asyncio.wait_for(p.communicate(), 8))[0].decode()
    finally:
        if p.returncode is None:
            p.kill()
    assert p.returncode == 0 and "Traceback" not in out and await state(120) is None, (p.returncode, out, await state(120))
    await pool.execute("DELETE FROM messages WHERE msg_id = 120")


async def two_accounts(pool) -> None:
    """Every account has its own files and queues; the key and the month's limit are the user's."""
    async with pool.acquire() as con, con.transaction():
        assert await schema.create_account(con, 1, 222, "Valentyn") == 2
    await pool.execute("DELETE FROM recognition; DELETE FROM recognition_usage; DELETE FROM messages; "
                       "DELETE FROM secrets WHERE name <> 'elevenlabs'")
    await pool.execute("INSERT INTO acc_2.chats (id, title, enabled) VALUES ($1, 'x', true)", HOME)
    await pool.execute("INSERT INTO u_1.user_settings (key, value) VALUES ('stt_on', 'true'), ('stt_month_hours', '1')")

    async def add(acc, mid, seconds, write=True):
        folder = MEDIA_ROOT / acc / str(HOME)
        if write:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{mid}.bin").write_bytes(ogg(seconds))
        await pool.execute(f"INSERT INTO {acc}.messages (chat_id, msg_id, date, media_kind, media_status, media_path) "
                           "VALUES ($1, $2, now(), 'voice', 'stored', $3)", HOME, mid, f"{HOME}/{mid}.bin")

    async def words(acc, mid):
        return await pool.fetchval(f"SELECT recognized FROM {acc}.messages WHERE msg_id = $1", mid)

    keys, gate, entered = [], asyncio.Event(), asyncio.Event()
    gate.set()

    async def stt(req: httpx.Request) -> httpx.Response:
        keys.append(req.headers.get("xi-api-key"))
        entered.set()
        await gate.wait()
        return httpx.Response(200, json={"text": f"слова {len(keys)}"})
    http = httpx.AsyncClient(transport=httpx.MockTransport(stt))
    pools = accounts.Pools(REC, 2)
    pools.ttl = 0
    one, two = await pools.all()
    q1, q2 = [recognizer.Queue(await pools.get(a), http, "voice", accounts.media_dir(a)) for a in (one, two)]

    async def step(q):
        return await q.step(await settings.values(q.pool))

    # account 2 has no folder yet: its file waits, it is not recorded as missing
    await add("acc_2", 1, 1200, write=False)
    await step(q2)
    assert not keys and q2.waiting == 1 and "теки" in q2.note
    assert await pool.fetchval("SELECT count(*) FROM acc_2.recognition") == 0
    (MEDIA_ROOT / "acc_2" / str(HOME)).mkdir(parents=True)
    (MEDIA_ROOT / "acc_2" / str(HOME) / "1.bin").write_bytes(ogg(1200))
    # one key, one limit of an hour: 50 minutes of account 1 and 20 of account 2 use it up for both
    await add("acc_1", 1, 3000)
    await step(q1)
    await step(q2)
    assert keys == [KEY, KEY] and (await words("acc_1", 1), await words("acc_2", 1)) == ("слова 1", "слова 2")
    assert await pool.fetchval("SELECT sum(seconds) FROM u_1.recognition_usage") == 4200
    await add("acc_1", 2, 5)
    await add("acc_2", 2, 5)
    for q in (q1, q2):
        await step(q)
        assert len(keys) == 2 and "ліміт" in q.note
    # at the edge both queues may take a file at once: one file each, no more
    await pool.execute("UPDATE u_1.recognition_usage SET seconds = 3599")
    for acc in ("acc_1", "acc_2"):
        await add(acc, 3, 5)
    for _ in range(3):
        await asyncio.gather(step(q1), step(q2))
    assert 3 <= len(keys) <= 4, len(keys)

    # the queues share the key: whichever finds it working says so, not only the one that had stopped
    await pool.execute("UPDATE u_1.recognition_usage SET seconds = 0; DELETE FROM acc_1.messages; DELETE FROM acc_2.messages")

    async def key_status(value=None):
        if value is not None:
            await pool.execute("UPDATE u_1.secrets SET status = $1", value)
        return tuple(await pool.fetchrow("SELECT status, xmin::text FROM u_1.secrets"))
    await key_status("закінчились кошти")
    assert q2.stopped is None
    await add("acc_2", 20, 5)
    (MEDIA_ROOT / "acc_2" / str(HOME) / "20.bin").unlink()   # no file: the service was not even asked
    await step(q2)
    assert (await key_status())[0] == "закінчились кошти"
    await add("acc_2", 21, 5)
    await step(q2)
    ok = await key_status()
    assert ok[0] == "ok"
    await add("acc_2", 22, 5)
    await step(q2)
    assert await words("acc_2", 22) and await key_status() == ok, "no write when it is ok already"
    # the key was replaced while the file was with the service: nothing is known about the new one
    gate.clear()
    entered.clear()
    await add("acc_2", 23, 5)
    task = asyncio.create_task(step(q2))
    await asyncio.wait_for(entered.wait(), 5)
    await pool.execute("UPDATE u_1.secrets SET value = $1, status = ''", "n" * 40)
    gate.set()
    await task
    assert await words("acc_2", 23) and (await key_status())[0] == ""
    await pool.execute("UPDATE u_1.secrets SET value = $1, status = 'ok'", KEY)

    # run() takes the settings anew before every step
    q, seen = recognizer.Queue(q1.pool, http, "voice", q1.media_dir), []

    async def look_only(c):
        seen.append(c.stt_on)
        return 0.01
    q.step = look_only
    task = asyncio.create_task(q.run())

    async def last(value):
        return seen[-1:] == [value]
    await until(lambda: last(True), "stt_on is not read")
    await pool.execute("UPDATE u_1.user_settings SET value = 'false' WHERE key = 'stt_on'")
    await until(lambda: last(False), "a change is not read between steps")
    q.stop.set()
    await asyncio.wait_for(task, 5)

    # right after an update there are no rights to a new table yet: deploy.sh must not take that for a failure, but it must see one that stays
    async def denied(c):
        steps.append(c)
        if len(steps) == last_step:
            q.stop.set()   # after this step, without the pause
        if len(steps) == good_step:
            return 0.01
        raise asyncpg.InsufficientPrivilegeError("permission denied for table closed_chats")
    q.step, told = denied, {}
    with patch.object(recognizer, "EARLY_WAIT", 0.01):
        for good_step, last_step in ((0, 3), (1, 2)):   # never any rights; rights lost after a step that went well
            steps = []
            q.stop.clear()
            with unittest.TestCase().assertLogs("recognize", "WARNING") as logs:
                await asyncio.wait_for(q.run(), 5)
            told[good_step] = [(r.levelname, bool(r.exc_info)) for r in logs.records]
    assert told == {0: [("WARNING", False), ("WARNING", False), ("ERROR", True)], 1: [("ERROR", True)]}, told

    # the service: queues follow the list of accounts; one account with broken grants does not stop the other
    await pool.execute("UPDATE u_1.user_settings SET value = 'true' WHERE key = 'stt_on'; "
                       "UPDATE u_1.user_settings SET value = '100' WHERE key = 'stt_month_hours'; "
                       "UPDATE core.accounts SET enabled = false WHERE id = 2; "
                       "DELETE FROM acc_1.messages; DELETE FROM acc_2.messages; DELETE FROM u_1.recognition_usage; "
                       "REVOKE EXECUTE ON FUNCTION acc_1.recognizer_report(text) FROM recognizer_app; "
                       "REVOKE SELECT ON acc_1.settings FROM recognizer_app")
    with unittest.TestCase().assertLogs("recognize", "ERROR") as logs:   # expected: not in the output, where a real one would be lost
        await service(pool, pools, http, add, words, gate, entered)
    await pools.close()
    for r in logs.records:
        denied = r.exc_info and isinstance(r.exc_info[1], asyncpg.InsufficientPrivilegeError)
        assert denied or r.getMessage() == "account 1: the voice queue died, starting it again", (r.getMessage(), r.exc_info)


async def service(pool, pools, http, add, words, gate, entered) -> None:
    """Account 1 has lost its grants, account 2 comes and goes."""
    running, users = {}, set()
    await recognizer.tend(pools, http, running, users)
    assert set(running) == {(1, "voice"), (1, "photo")} and users == {1}
    await pool.execute("UPDATE core.accounts SET enabled = true WHERE id = 2")
    await add("acc_2", 4, 7)
    entered.clear()
    gate.clear()
    await recognizer.tend(pools, http, running, users)
    assert set(running) == {(a, k) for a in (1, 2) for k in recognizer.KINDS}
    assert "voice" in json.loads(await pool.fetchval("SELECT value FROM acc_2.state WHERE key = 'recognizer'"))
    # disabled while a file is with the service: it is finished and counted, then the queues are gone
    await asyncio.wait_for(entered.wait(), 5)
    await pool.execute("UPDATE core.accounts SET enabled = false WHERE id = 2")
    await recognizer.tend(pools, http, running, users)
    task = running[2, "voice"][1]
    assert not task.done()
    gate.set()
    await asyncio.wait_for(task, 5)
    assert (await words("acc_2", 4)).startswith("слова")
    assert await pool.fetchval("SELECT sum(seconds) FROM u_1.recognition_usage") == 7
    await asyncio.wait_for(running[2, "photo"][1], 5)
    # a queue that died is started again
    dead = running[1, "voice"][1]
    dead.cancel()
    await asyncio.wait([dead])
    await recognizer.tend(pools, http, running, users)
    assert set(running) == {(1, "voice"), (1, "photo")} and running[1, "voice"][1] is not dead
    tasks = [t for _, t in running.values()]
    for t in tasks:
        t.cancel()
    await asyncio.wait(tasks)


async def main() -> None:
    assert recognizer.duration(ogg(30)) == 30 and recognizer.duration(mp4(12)) == 12
    # the file says how long it is, its size how long it can be: a forged one must not use up the month's limit
    assert recognizer.duration(FORGED) < 1 and recognizer.duration(mp4(12).replace(struct.pack(">I", 12000), b"\xff" * 4)) < 60
    assert recognizer.duration(b"") == 0 and recognizer.duration(b"OggS") == 0 and recognizer.duration(b"xxxxmvhd") == 0
    for status, body, kind in ((401, b'{"detail":{"status":"quota_exceeded"}}', "Stop"), (401, b"{}", "Stop"), (429, b"{}", "Later"),
                               (429, b'{"error":{"code":"insufficient_quota"}}', "Stop"), (503, b"", "Later"), (400, b"", "Refused"),
                               (400, b"Your credit balance is too low", "Stop")):
        e = recognizer.refusal(status, body + b" sk-secret")
        assert type(e).__name__ == kind and "secret" not in str(e), (status, body, e)

    pool = await common.connect_db()
    now = datetime.now(timezone.utc)
    await pool.executemany("INSERT INTO chats (id, title, kind, enabled) VALUES ($1, 'таємна назва', 'user', true)", [(WORK,), (HOME,)])
    await pool.executemany("INSERT INTO dialogs (id, title, kind, folders) VALUES ($1, 'x', 'user', $2)", [(WORK, ["Work"]), (HOME, [])])

    async def add(chat, mid, kind, data, status="stored", days=0):
        path = f"{chat}/{mid}.bin"
        (MEDIA / str(chat)).mkdir(exist_ok=True)
        if data is not None:
            (MEDIA / path).write_bytes(data)
        await pool.execute("INSERT INTO messages (chat_id, msg_id, date, text, media, media_kind, media_status, media_path) VALUES "
                           "($1, $2, $3, 'таємний текст', 'голосове', $4, $5, $6)", chat, mid, now - timedelta(days=days, minutes=mid),
                           kind, status, path if status == "stored" else None)
    await add(WORK, 1, "voice", ogg(30))
    await add(HOME, 2, "round", mp4(60))
    await add(HOME, 3, "voice", ogg(3600))
    await add(HOME, 4, "voice", None, "expired", 200)

    pools = accounts.Pools(REC, 2)
    rp = await pools.get((await pools.all())[0])
    for q in ("SELECT text FROM messages", "SELECT sender_name FROM messages", "SELECT title FROM chats", "SELECT title FROM dialogs",
              "UPDATE messages SET text = ''", "UPDATE secrets SET value = 'x'", "SELECT * FROM state", "DELETE FROM messages"):
        try:
            await rp.execute(q)
        except asyncpg.InsufficientPrivilegeError:
            continue
        raise AssertionError("allowed: " + q)

    async def put(**kw):
        for k, v in kw.items():
            await pool.execute(f"INSERT INTO {settings.table_for(k)} (key, value) VALUES ($1, $2) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                               k, json.dumps(v))

    seen, meanwhile, answer = [], [], [httpx.Response(200, json={"text": "Привіт\x00, завтра нарада"})]

    async def stt(req: httpx.Request) -> httpx.Response:
        seen.append((str(req.url), req.headers, req.read()))
        if meanwhile:
            await pool.execute(meanwhile.pop())
        return answer[0]
    http = httpx.AsyncClient(transport=httpx.MockTransport(stt))
    q = recognizer.Queue(rp, http, "voice", MEDIA)

    async def step(queue):   # cfg stays as .env set it: the queue works by the settings it is given
        return await queue.step(await settings.values(rp))

    async def words(mid):
        return await pool.fetchval("SELECT recognized FROM messages WHERE msg_id = $1", mid)

    # off, then without a key: nothing leaves the server
    await step(q)
    assert q.waiting == 3 and not seen
    await put(stt_on=True)
    await step(q)
    assert "немає ключа" in q.note and not seen
    # WORK_FOLDERS of .env is empty and no work folder is chosen: a folder renamed in Telegram and chosen again to be
    # saved is still work, not the old name from READ_FOLDERS
    await pool.execute("UPDATE dialogs SET folders = '{Shop}' WHERE id = $1", WORK)
    await put(stt_scope="work", folders=["Shop"])
    await step(q)
    assert q.waiting == 1 and not seen
    await pool.execute("UPDATE dialogs SET folders = '{Work}' WHERE id = $1", WORK)
    await pool.execute("DELETE FROM settings WHERE key = 'folders'")
    await put(stt_scope="all")
    await pool.execute("INSERT INTO secrets (name, value, hint) VALUES ('elevenlabs', $1, 'kkkk')", KEY)
    # the switch and the choice of chats hold when there is a key too: this is the only way out of the server
    await put(stt_on=False)
    await step(q)
    assert q.waiting == 3 and not seen
    await put(stt_on=True)
    await pool.execute("UPDATE chats SET enabled = false")
    await step(q)
    assert q.waiting == 0 and not seen
    await pool.execute("UPDATE chats SET enabled = true")
    # closed to the agent a moment ago: the collector has not stopped saving them yet
    await pool.execute("INSERT INTO closed_chats (chat_id) SELECT id FROM chats")
    await step(q)
    assert q.waiting == 0 and not seen
    await pool.execute("DELETE FROM closed_chats")
    # only work folders: a folder that is saved but was not chosen as work stays on the server
    await put(stt_scope="work", folders=["Work", "Family"], work_folders=["Family"])
    await step(q)
    assert q.waiting == 0 and not seen
    # none chosen: every saved folder counts as work
    await put(work_folders=[])
    await step(q)
    url, head, body = seen[-1]
    assert url.startswith("https://api.elevenlabs.io/") and head["xi-api-key"] == KEY and b"scribe_v3" in body and b"voice.ogg" in body
    assert await words(1) == "Привіт, завтра нарада"
    await step(q)
    assert len(seen) == 1 and q.waiting == 0
    # every chat; the other services take other fields
    await put(stt_scope="all", stt_model="openai/gpt-transcribe", stt_lang="uk")
    await pool.execute("INSERT INTO secrets (name, value, hint) VALUES ('openai', $1, 'kkkk')", KEY)
    await step(q)
    url, head, body = seen[-1]
    assert "api.openai.com" in url and head["authorization"] == f"Bearer {KEY}" and b'languages[]' in body and b"video.mp4" in body
    assert await words(2)
    u = await pool.fetchrow("SELECT sum(seconds) AS s, sum(usd) AS usd, sum(n) AS n FROM recognition_usage")
    assert u["s"] == 90 and u["n"] == 2 and abs(u["usd"] - (30 / 3600 * .2 + 60 / 3600 * .27)) < 1e-9
    # no money: the queue stops, the file is not marked, the reason is kept; a new key starts it at once
    answer[0] = httpx.Response(401, json={"detail": {"status": "quota_exceeded"}})
    await step(q)
    n = len(seen)
    await step(q)
    assert len(seen) == n and "кошти" in q.note and await pool.fetchval("SELECT count(*) FROM recognition") == 2
    assert "кошти" in await pool.fetchval("SELECT status FROM secrets WHERE name = 'openai'")
    await pool.execute("UPDATE secrets SET value = $1 WHERE name = 'openai'", "n" * 40)
    # a busy service: five times in a row, then this file lets the others go first
    answer[0] = httpx.Response(503)
    for _ in range(5):
        assert await step(q) == 60
    assert await pool.fetchval("SELECT status FROM recognition WHERE msg_id = 3") == "error"
    await pool.execute("DELETE FROM recognition WHERE msg_id = 3")
    answer[0] = httpx.Response(200, json={"text": "довге"})
    await step(q)
    assert await words(3) == "довге" and q.stopped is None
    # words the database does not take are cleaned, the file is not paid for again and again
    answer[0] = httpx.Response(200, content=b'{"text": "ok \\ud83d"}')
    await add(WORK, 7, "voice", ogg(5))
    n = len(seen)
    await step(q)
    await step(q)
    assert len(seen) == n + 1 and await words(7) == "ok ?"
    # a forged length: counted by the size of the file, the limit is not touched
    used = await pool.fetchval("SELECT sum(seconds) FROM recognition_usage")
    await add(WORK, 8, "voice", FORGED)
    await step(q)
    assert await words(8) == "ok ?" and 0 < await pool.fetchval("SELECT sum(seconds) FROM recognition_usage") - used < 1
    # the limit holds, also after the messages are gone
    await put(stt_month_hours=1)
    await add(WORK, 5, "voice", ogg(5))
    n = len(seen)
    await step(q)
    assert len(seen) == n and "ліміт" in q.note
    await put(stt_month_hours=10)
    # a deleted message gets no words back
    await pool.execute("UPDATE messages SET deleted = true WHERE msg_id = 5")
    await step(q)
    assert len(seen) == n
    await add(WORK, 6, "voice", ogg(5))
    meanwhile.append("UPDATE messages SET deleted = true WHERE msg_id = 6")   # while the service was listening
    await step(q)
    assert len(seen) == n + 1 and await words(6) == ""
    # old ones: only when asked, downloaded by the collector through the usual queue
    assert await pool.fetchval("SELECT media_status FROM messages WHERE msg_id = 4") == "expired"
    await put(stt_old=True)
    await step(q)
    assert await pool.fetchval("SELECT media_status FROM messages WHERE msg_id = 4") == "pending"
    # files refused one after another: the request is wrong, stop instead of burning through all of them
    answer[0] = httpx.Response(400, text="bad model")
    for i in range(10, 20):
        await add(WORK, i, "voice", ogg(1))
    n = len(seen)
    for _ in range(8):
        await step(q)
    assert len(seen) == n + 5 and "відхиляє" in q.note

    # photos: through the SDK, against a stand-in
    got, reason = [], ["end_turn"]

    async def claude(request: web.Request):
        if request.path == "/v1/models":
            return web.json_response({"data": [], "has_more": False, "first_id": None, "last_id": None})
        got.append(await request.json())
        return web.json_response({"id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "stop_reason": reason[0],
                                  "stop_sequence": None, "content": [{"type": "text", "text": "Прайс LEGO 42100"}],
                                  "usage": {"input_tokens": 2000, "output_tokens": 400}})
    app = web.Application()
    app.add_routes([web.post("/v1/messages", claude), web.get("/v1/models", claude)])
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 8098).start()
    buf = io.BytesIO()
    Image.new("RGB", (2000, 1000), "red").save(buf, "PNG")
    await add(WORK, 30, "photo", buf.getvalue())
    await add(WORK, 31, "photo", b"not an image")
    await put(img_on=True)
    await pool.execute("INSERT INTO secrets (name, value, hint) VALUES ('anthropic', $1, 'kkkk')", KEY)
    p = recognizer.Queue(rp, http, "photo", MEDIA)
    await step(p)
    await step(p)
    assert await words(30) == "Прайс LEGO 42100" and len(got) == 1 and got[0]["model"] == "claude-haiku-5-5"
    assert got[0]["messages"][0]["content"][0]["source"]["media_type"] == "image/jpeg"
    assert await pool.fetchval("SELECT status FROM recognition WHERE msg_id = 31") == "error"
    assert abs(await pool.fetchval("SELECT usd FROM recognition_usage WHERE kind = 'photo'") - 0.0004) < 1e-9
    # a refusal in the middle of an answer is paid for and final: asked again, the model refuses again
    reason[0] = "refusal"
    await add(WORK, 32, "photo", buf.getvalue())
    await step(p)
    await pool.execute("UPDATE recognition SET at = now() - interval '2 hours' WHERE msg_id = 32")
    await step(p)
    assert len(got) == 2 and await words(32) == "" and await pool.fetchval("SELECT status FROM recognition WHERE msg_id = 32") == "empty"
    assert abs(await pool.fetchval("SELECT usd FROM recognition_usage WHERE kind = 'photo'") - 0.0008) < 1e-9
    # a key for recognition only may not list models: a good one
    for status in (401, 403):
        answer[0] = httpx.Response(status, json={"error": {"message": "You have insufficient permissions for this operation. "
                                                                      "Missing scopes: api.model.read."}})
        assert await recognizer.check_key(http, "openai", KEY) == "ok"
    answer[0] = httpx.Response(403, json={"error": {"message": "You have insufficient permissions for this operation."}})
    assert "прав" in await recognizer.check_key(http, "openai", KEY)
    answer[0] = httpx.Response(200, json=[])
    await pool.execute("UPDATE secrets SET status = 'закінчились кошти'")
    await recognizer.recheck_keys(rp)
    await recognizer.check_keys(rp, http)
    assert {r["status"] for r in await pool.fetch("SELECT status FROM secrets")} == {"ok"}
    await rp.execute("SELECT recognizer_report('{}')")
    await settings.load(pool)
    await pool.execute("DELETE FROM settings")
    await pool.execute("DELETE FROM user_settings")
    await settings.load(pool)
    assert cfg.stt_on is False and cfg.stt_month_hours == 4
    await runner.cleanup()
    with unittest.TestCase().assertLogs("recognize", "WARNING") as logs:
        await service_away(pool, rp)
    assert all(r.getMessage().startswith("voice: stopped, ") for r in logs.records), logs.output
    await files(pool)
    await two_accounts(pool)
    print("recognize checks passed")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
