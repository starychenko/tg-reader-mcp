"""The light edition as a person runs it: python tests/lite_app.py [check ...]

The program runs in processes of its own, as an AI client starts it: tests/lite_program.py."""
import asyncio
import contextlib
import io
import json
import os
import re
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parent), str(HERE.parent.parent)]
os.environ["TG_READER_HOME"] = tempfile.mkdtemp(prefix="tgr-app-")

from reader.lite import home  # noqa: E402

home.make()
home.load()
os.environ.setdefault("DATABASE_URL", "")

import collector as C  # noqa: E402
from lite_program import FOLDER, telegram  # noqa: E402
from telethon import errors, utils  # noqa: E402

T, TEAM, OLENA, ME, SAFE, GROUP, Telegram = C.T, C.TEAM, C.OLENA, C.ME, C.OTHER, C.GROUP, telegram()

import asyncpg  # noqa: E402
import httpx  # noqa: E402
from reader import collect, confirm, journal, mcp_server as M, outgoing, permits, recognizer, scope, settings  # noqa: E402
from reader.config import cfg  # noqa: E402
from reader.lite import cli, clients, db, login, owner, reading, store  # noqa: E402

NOW = datetime.now(timezone.utc)
OGG = b"OggS" + b"\0\0" + struct.pack("<q", 48000 * 12) + bytes(6000)   # a voice message of 12 seconds


# ---------- a program in a process of its own ----------
class Program:
    """A copy started by an AI client: JSON-RPC over stdin and stdout."""

    def __init__(self, *args: str):
        self.p = subprocess.Popen([sys.executable, str(HERE.with_name("lite_program.py")), *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, env={**os.environ, "PYTHONUTF8": "1"})
        self.n, self.log = 0, []
        self.owner: list[dict] = []   # how the owner answers in the client's own window
        self.asked: list[dict] = []   # what was shown to him there
        self._reading = asyncio.create_task(asyncio.to_thread(lambda: self.log.extend(iter(self.p.stderr.readline, b""))))

    async def ask(self, method: str, seconds: float = 30, **params):
        self.n += 1
        self._send(id=self.n, method=method, params=params)
        async with asyncio.timeout(seconds):
            while True:
                line = await asyncio.to_thread(self.p.stdout.readline)
                assert line, self.said()
                answer = json.loads(line)   # nothing but the protocol may come here
                if answer.get("method") == "elicitation/create":
                    self.asked.append(answer["params"])
                    if said := self.owner.pop(0):   # None: the window stays open
                        self._send(id=answer["id"], result=said)
                if answer.get("id") == self.n:
                    return answer["result"]

    def _send(self, **what) -> None:
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", **what}).encode() + b"\n")
        self.p.stdin.flush()

    async def hello(self, **capabilities) -> dict:
        r = await self.ask("initialize", protocolVersion="2025-06-18", capabilities=capabilities, clientInfo={"name": "check", "version": "1"})
        self._send(method="notifications/initialized")
        return r

    async def tool(self, name: str, **arguments) -> str:
        r = await self.ask("tools/call", name=name, arguments=arguments)
        return ("ERROR " if r.get("isError") else "") + r["content"][0]["text"]

    async def until(self, word: str, name: str, **arguments) -> str:
        for _ in range(100):
            if word in (r := await self.tool(name, **arguments)):
                return r
            await asyncio.sleep(0.2)
        raise AssertionError(f"no {word!r} in: {r}\n{self.said()}")

    def said(self) -> str:
        return b"".join(self.log).decode("utf-8", "replace")[-3000:]

    async def close(self, seconds: float = 5) -> float:
        """As a client does: stdin is closed. How long it took."""
        t = time.monotonic()
        self.p.stdin.close()
        await asyncio.to_thread(self.p.wait, seconds)
        await self._reading
        return time.monotonic() - t

    async def kill(self) -> None:
        self.p.kill()
        await asyncio.to_thread(self.p.wait)
        await self._reading


@contextlib.asynccontextmanager
async def programs():
    """start(): one more copy; those still running at the end are ended."""
    started: list[Program] = []

    def start(*args: str) -> Program:
        started.append(Program(*args))
        return started[-1]
    try:
        yield start
    finally:
        for p in started:
            if p.p.poll() is None:
                await p.kill()


async def fresh(session: str = "good", folders=(FOLDER,)):
    """An empty folder of the program, signed in."""
    for path in home.HOME.iterdir():
        if path.is_file():
            path.unlink()
    pool = await store.open_db(home.DATABASE)
    await login.save_folders(pool, list(folders))
    if session:
        home.write(home.SESSION, session)
    return pool


def connections() -> list[str]:
    path = home.HOME / "connections.txt"
    return path.read_text(encoding="utf-8").split("\n")[:-1] if path.exists() else []


async def failure(call) -> str:
    try:
        return "no error: " + str(await call)
    except Exception as e:  # noqa: BLE001
        return str(e)


# ---------- checks ----------
async def one_owner() -> None:
    lock = home.HOME / "x.lock"
    first = owner.take(lock)
    assert first is not None and owner.take(lock) is None
    os.close(first)
    second = owner.take(lock)
    assert second is not None
    os.close(second)


async def from_start_to_end() -> None:
    """What an AI client does: starts it, asks at once, closes stdin."""
    await (await fresh()).close()
    async with programs() as start:
        p = start()
        t = time.monotonic()
        info = (await p.hello())["serverInfo"]
        assert info["title"] == "Unofficial Telegram MCP" and time.monotonic() - t < 15
        assert info["version"] == tomllib.loads((HERE.parent.parent / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"], info
        tools = (await p.ask("tools/list"))["tools"]
        assert len(tools) == 29, [x["name"] for x in tools]
        assert next(x for x in tools if x["name"] == "search_saved")["annotations"]["title"] == "Search the archive", tools
        told = json.dumps(tools)
        assert "panel" not in told and "{" + "closing}" not in told and not re.search("[\u0400-\u04ff]", told), \
            re.findall(r".{60}panel.{40}|.{40}[\u0400-\u04ff].{40}", told)
        assert "plan number 3" in await p.until("plan number 3", "search_saved", query="plan")
        r = await p.until("plan number 5", "read_saved", chat=str(TEAM))
        assert "private question" not in r
        assert "private question" in await p.tool("read_live", chat=str(OLENA))
        assert "private question" in await p.tool("search_live", query="question")
        r = await p.tool("read_unread")
        assert "chats 1, shown 1" in r and "private question" in r and "ERROR" not in r, r
        r = await p.tool("search_telegram", query="garden")
        assert "Garden news" in r and "@garden_news" in r and "tomatoes in june" in r, r
        assert "not a forum" in await p.tool("read_live", chat=str(TEAM), topic="prices")
        r = await p.tool("sql", query="SELECT count(*) AS n FROM v_messages")
        assert "6" in r and "ERROR" not in r, r
        assert await p.close() < 3
        assert p.p.returncode == 0, p.said()
    assert [c.split()[0] for c in connections()] == ["connect", "disconnect"], connections()
    assert not home.OWNER.exists()


async def several_copies() -> None:
    """Every window of a client starts its own: one is connected, all of them answer, and the next one takes over."""
    await (await fresh()).close()
    async with programs() as start:
        first = start()
        await first.hello()
        await first.until("plan number 1", "search_saved", query="plan")
        second = start()
        await second.hello()
        for p in (first, second):
            assert "private question" in await p.tool("read_live", chat=str(OLENA))
        assert len(connections()) == 1, connections()
        await first.close()
        # asked at once: it waits for the next owner instead of an error
        assert "private question" in await second.tool("read_live", chat=str(OLENA)), second.said()
        third = start()
        await third.hello()
        await second.kill()   # the end of a process that says nothing to anybody
        assert "private question" in await third.tool("read_live", chat=str(OLENA)), third.said()
        await third.close()
    log = connections()
    assert [c.split()[0] for c in log] == ["connect", "disconnect", "connect", "connect", "disconnect"], log
    assert len({c.split()[1] for c in log}) == 3, log


async def not_signed_in() -> None:
    """It says what to do, works with what it has, and goes on by itself once the owner has signed in."""
    for session in ("", "dead"):
        pool = await fresh(session)
        home.write(home.OWNER, '{"pid": 1, "port": 9, "token": "of a copy that was killed"}')
        async with programs() as start:
            p = start()
            await p.hello()
            r = await p.until("tg-reader-mcp setup", "search_saved", query="plan")
            assert "ERROR" not in r and "panel" not in r, r
            t = time.monotonic()
            r = await p.tool("read_live", chat=str(OLENA))
            assert "ERROR" in r and "tg-reader-mcp setup" in r and time.monotonic() - t < 3, r
            assert not home.OWNER.exists()   # another program may have that port by now
            home.write(home.SESSION, "good")
            assert "login" not in await p.until("plan number 1", "search_saved", query="plan")
            assert "private question" in await p.tool("read_live", chat=str(OLENA))
            await p.close()
        assert await pool.fetchval("SELECT value FROM state WHERE key = 'session'") == "ok"
        await pool.close()


async def over_http() -> None:
    await (await fresh()).close()
    home.write(home.SETTINGS, "")
    async with programs() as start, httpx.AsyncClient(trust_env=False, timeout=20) as http:
        port = 18766
        p = start("serve", "--port", str(port))
        url = f"http://127.0.0.1:{port}"
        for _ in range(150):
            with contextlib.suppress(httpx.ConnectError):
                if (await http.get(url + "/healthz")).status_code == 200:
                    break
            await asyncio.sleep(0.1)
        token = home.settings()["MCP_TOKEN"]
        assert len(token) >= 32

        async def post(authorization: str, **more):
            return await http.post(url + "/mcp", headers={"Accept": "application/json, text/event-stream", "Authorization": authorization, **more},
                                   json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        r = await post(f"Bearer {token}")
        assert r.status_code == 200 and len(r.json()["result"]["tools"]) == 29, r.text[:300]
        for wrong in ("", "Bearer", f"Bearer {token[:-1]}", token):
            assert (await post(wrong)).status_code == 401, wrong
        # a page in a browser that has made its own name point to 127.0.0.1
        assert (await post(f"Bearer {token}", Host=f"evil.example:{port}")).status_code in (403, 421)
        assert (await post(f"Bearer {token}", Origin="https://evil.example")).status_code == 403
        assert (await http.post(url + "/upload", content=b"x", headers={"Authorization": f"Bearer {token}"})).status_code == 404, "there is a folder for that"
        assert token not in p.said(), "the token is in the log"
        # a second one on the same port ends and says why, the first one works on
        q = start("serve", "--port", str(port))
        assert await asyncio.to_thread(q.p.wait, 20) != 0
        await q._reading
        assert (await post(f"Bearer {token}")).status_code == 200


async def whose_port() -> None:
    """The file of the last owner may be left, and its port may be another program's by now."""
    await (await fresh()).close()
    asked = []

    async def stranger(reader, writer):
        asked.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()
    server = await asyncio.start_server(stranger, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    home.write(home.OWNER, json.dumps({"pid": 1, "port": port, "token": "old", "db": store.VERSION}))
    with patch.object(owner, "WAIT", 1.0):
        try:
            await owner.ask("/read", {}, {})
            raise AssertionError("answered")
        except httpx.ConnectError:
            pass
    assert asked and b"x-internal-token: old" in asked[0].lower()
    server.close()
    home.OWNER.unlink()
    with patch.object(owner, "WAIT", 0.5):
        try:
            await owner.ask("/read", {}, {})
            raise AssertionError("answered")
        except httpx.ConnectError:
            pass


async def closed_to_the_agent() -> None:
    """A chat the owner closed is nowhere for the agent: not in the archive, not live, not in sql."""
    pool = await fresh()
    scope.pools = store.Pools(pool)
    await pool.execute("INSERT INTO state (key, value) VALUES ('me', $1), ('heartbeat', ''), ('session', 'ok'), ('caught_up', 'yes')",
                       '{"id": 111, "name": "Me"}')
    for chat, title, name in ((SAFE, "Safe", "safe"), (TEAM, "Store", "store"), (93372553, "BotFather", "BotFather")):
        await pool.execute("INSERT INTO chats (id, title, kind, enabled, backfill_done) VALUES ($1, $2, 'supergroup', true, true)", chat, title)
        await pool.execute("INSERT INTO dialogs (id, title, kind, username, last_date, folders) VALUES ($1, $2, 'supergroup', $3, now(), $4)",
                           chat, title, name, [FOLDER])
        await pool.execute("INSERT INTO messages (chat_id, msg_id, date, text, mentioned, sender_id, sender_name, media, media_kind, "
                           "media_status, media_path, media_name) VALUES ($1, 1, now(), $2, true, 11, 'Olena', 'файл: x.csv', 'doc', "
                           "'stored', 'x', $3)", chat, f"secretcode {title}", f"{title}.csv")
        await pool.execute("INSERT INTO doc_files (chat_id, msg_id, source, name, kind, sheets, rows) VALUES ($1, 1, 's', $2, 'csv', $3, 1)",
                           chat, title + ".csv", '[{"name": "a", "rows": 1}]')
        await pool.execute("INSERT INTO doc_rows (chat_id, msg_id, sheet, row_num, cells, line) VALUES ($1, 1, 0, 1, $2, $3)",
                           chat, [f"secretcode {title}"], f"secretcode {title}")
        await pool.execute("INSERT INTO chat_rules (chat_id, mode, note) VALUES ($1, 'include', $2)", chat, "note " + title)
        await pool.execute("INSERT INTO decisions (decided_on, topic, text, chat_id, msg_id, account_id) VALUES ($3, 'codes', $2, $1, 1, 1)",
                           chat, f"decision {title}", NOW.date())
    everywhere = {
        "search_saved": lambda: M.search_saved("secretcode"), "latest": lambda: M.search_saved(), "waiting": lambda: M.waiting_for_me(),
        "search_files": lambda: M.search_files("secretcode"), "files": lambda: M.search_files(), "list_chats": lambda: M.list_chats(),
        "chat_rules": lambda: M.chat_rules(), "decisions": lambda: M.find_decisions("decision"),
        **{v: (lambda v=v: M.sql(f"SELECT * FROM {v}")) for v in
           ("v_messages", "v_chats", "v_dialogs", "v_files", "v_doc_rows", "v_decisions")}}
    for name, call in everywhere.items():
        r = await call()
        assert "Safe" in r and "Store" in r and "BotFather" not in r and "93372553" not in r, (name, r)
    await cli.cmd_close(SimpleNamespace(chat="Safe", delete=False))
    for name, call in everywhere.items():
        r = await call()
        assert not re.search(rf"Safe|{SAFE}|BotFather|93372553", r) and "Store" in r, (name, r)
    r = await M.chat_rules()
    assert "Closed to the agent: 1" in r and "tg-reader-mcp close" in r, r
    # what an error of SQLite quotes is not kept in the journal: the chat may be closed later
    assert "secretcode Store" in await failure(M.sql("SELECT json_extract('{}', text) FROM v_messages"))
    await asyncio.gather(*list(M._LOG_TASKS))
    assert await pool.fetchval("SELECT error FROM tool_calls ORDER BY id DESC LIMIT 1") == "SQLiteError"

    async def nothing(*_, **__):
        raise AssertionError("asked Telegram")
    with patch.object(M, "internal", nothing):
        for chat in (SAFE, str(SAFE), "@safe", "@SAFE"):
            for call in (M.read_saved(chat), M.search_saved("secretcode", chat=chat), M.get_message(chat, 1), M.get_attachment(chat, 1),
                         M.search_files("secretcode", chat=chat), M.waiting_for_me(chat=chat), M.read_live(chat), M.read_live(chat, topic=1),
                         M.read_unread(chat),
                         M.search_live("secretcode", chat=chat), M.save_chat(chat), M.exclude_chat(chat), M.reset_chat(chat),
                         M.remember_decision("x", topic="t", chat=chat, msg_id=1)):
                err = await failure(call)
                assert "closed this chat" in err and "tg-reader-mcp open" in err and "Safe" not in err, (chat, err)
        for call in (M.search_saved(older_than=f"{SAFE}/1"), M.search_files(older_than=f"{SAFE}/1")):
            assert "closed this chat" in await failure(call)
        err = await failure(M.read_live("Safe"))   # by its title it does not exist: a guess must not confirm it
        assert "closed" not in err and "no error" not in err, err
        for service in (777000, 489000, 93372553):
            assert "Telegram's own" in await failure(M.read_live(service))
    hidden = await pool.fetchval("SELECT id FROM decisions WHERE text = 'decision Safe'")
    await failure(M.update_decision(hidden, "cancelled", "no"))
    assert await pool.fetchval("SELECT status FROM decisions WHERE id = $1", hidden) == "active"
    # the live side refuses by itself as well: search_live over all chats
    col = collect_with(pool)
    assert SAFE in await col.closed()
    with patch.object(login, "person", lambda: True), patch.object(login, "typed", lambda *_a, **_k: asyncio.sleep(0, "y")):
        await cli.cmd_open(SimpleNamespace(chat=str(SAFE)))
    assert "secretcode Safe" in await M.read_saved(SAFE)
    await pool.close()


def collect_with(pool, tg=None):
    return reading.Reader(pool, tg or Telegram(), ME)


async def commands() -> None:
    """close, open, folders and status in words, on the same database a running copy has."""
    pool = await fresh()
    said = []
    # signed in, but not connected yet: nothing is known of the chats and folders, and nothing chosen is lost
    await pool.execute("INSERT INTO state (key, value) VALUES ('folders', '[]')")
    await pool.execute("DELETE FROM state WHERE key = 'folders'")
    for call, word in ((lambda: cli.cmd_folders(None), "tg-reader-mcp serve"),
                       (lambda: cli.cmd_close(SimpleNamespace(chat="Family", delete=False)), "tg-reader-mcp serve")):
        try:
            await call()
            raise AssertionError("knows what it cannot know")
        except login.Stop as e:
            assert word in str(e), e
    assert json.loads(await pool.fetchval("SELECT value FROM settings WHERE key = 'folders'")) == [FOLDER]
    printed = patch("builtins.print", lambda *a, **_: said.append(" ".join(map(str, a))))
    sure = lambda: patch.multiple(login, person=lambda: True, typed=lambda *_a, **_k: asyncio.sleep(0, "y"))   # noqa: E731 - the owner, at his keyboard
    with printed, sure():
        await cli.cmd_close(SimpleNamespace(chat="-1000000000099", delete=False))   # a number is enough
        assert "-1000000000099" in said[-1] and "not in the list" in said[-1], said
        assert [r["chat_id"] for r in await pool.fetch("SELECT chat_id FROM closed_chats")] == [-1000000000099]
        await pool.execute("INSERT INTO dialogs (id, title, kind) VALUES (-1000000000099, 'Now known', 'supergroup')")
        said.clear()
        await cli.cmd_close(SimpleNamespace(chat=None, delete=False))
        assert "Now known" in said[0]
        await cli.cmd_open(SimpleNamespace(chat="Now known"))
        assert not await pool.fetchval("SELECT count(*) FROM closed_chats")
        try:
            await cli.cmd_open(SimpleNamespace(chat="12345"))   # nothing to open
            raise AssertionError("opened nobody")
        except login.Stop:
            pass
    await pool.execute("INSERT INTO dialogs (id, title, kind, username) VALUES (-5, 'Family', 'group', NULL), (-6, 'Family trip', 'group', 'trip'), "
                       "(-7, 'Old group', 'group', NULL), (-1000000000007, 'Old group now', 'supergroup', NULL)")
    await pool.execute("INSERT INTO state (key, value) VALUES ('migrated:-7', '-1000000000007'), ('me', $1), ('folders', $2)",
                       '{"id": 111, "name": "Me"}', '["Work", "Home"]')
    with printed, sure():
        await cli.cmd_close(SimpleNamespace(chat="family", delete=False))     # an exact title wins over a part of one
        assert [r["chat_id"] for r in await pool.fetch("SELECT chat_id FROM closed_chats")] == [-5]
        assert "Such" not in said[-1] and "Family" in said[-1]
        await cli.cmd_close(SimpleNamespace(chat="Old group now", delete=True))   # with the group it was
        assert await pool.fetchval("SELECT count(*) FROM closed_chats") == 3 and await pool.fetchval("SELECT count(*) FROM purge_requests") == 2
        assert await pool.fetchval("SELECT value FROM state WHERE key = 'rules_changed'") == "1"
        said.clear()
        await cli.cmd_close(SimpleNamespace(chat=None, delete=False))
        assert "Family" in said[0] and "-5" in said[0]
        try:
            await cli.cmd_close(SimpleNamespace(chat="famil", delete=False))
            raise AssertionError("one of two")
        except login.Stop as e:
            assert "several" in str(e) and any("-6" in line for line in said)
        try:
            await cli.cmd_close(SimpleNamespace(chat="@nobody", delete=False))
            raise AssertionError("closed nobody")
        except login.Stop as e:
            assert "no such chat" in str(e)
        await cli.cmd_open(SimpleNamespace(chat="-5"))
        assert await pool.fetchval("SELECT count(*) FROM closed_chats") == 2

        async def typed(prompt, hidden=False):
            return answers.pop(0)
        answers = ["7", "x", "2, 1"]
        with patch.object(login, "typed", typed):
            await cli.cmd_folders(None)
        assert json.loads(await pool.fetchval("SELECT value FROM settings WHERE key = 'folders'")) == ["Work", "Home"] and not answers
        assert not any("is saved then" in x for x in said), said
        for by_hand, words in ((False, "Nothing is saved then"), (True, "No folder is saved then. Chats added one by one still are: 1")):
            if by_hand:
                await pool.execute("INSERT INTO chat_rules (chat_id, mode) VALUES (-6, 'include'), (-5, 'exclude')")
            answers = [""]
            with patch.object(login, "typed", typed):
                await cli.cmd_folders(None)
            assert words in said[-1], said[-1]
        await login.save_folders(pool, ["Work", "Home"])
        said.clear()
        await cli.cmd_status(None)
        assert "Work, Home" in said[0] and "Closed to the agent: 2" in said[0] and str(home.HOME) in said[0], said
    await pool.close()


async def owners_yes() -> None:
    """What others see is asked of the owner in the client's own window, if it has one; the agent's words are no answer."""
    pool = await fresh()
    async with programs() as start:
        p = start()
        await p.hello(elicitation={})
        await p.until("plan number 5", "read_saved", chat=str(TEAM))
        assert "tg-reader-mcp writes" in await p.tool("note_to_self", text="milk")
        await permits.set_level(pool, "send")   # of a client that has started already: read again at every act
        names = {t["name"] for t in (await p.ask("tools/list"))["tools"]}
        assert M.WRITING.keys() <= names and len(names) == 38
        r = await p.tool("note_to_self", text="milk")
        change = int(re.search(r"#(\d+)", r)[1])
        assert "milk" in await p.tool("read_live", chat=str(ME)) and "Undone" in await p.tool("undo_change", change_id=change)
        assert "milk" not in await p.tool("read_live", chat=str(ME)) and not p.asked
        p.owner += [{"action": "accept", "content": {"allow": True}}, {"action": "accept", "content": {"allow": False}}, {"action": "decline"}, {"action": "cancel"}]
        r = await p.tool("send_message", chat=str(TEAM), text="the price is 5")
        assert ": done" in r and "the price is 5" in p.asked[0]["message"] and p.asked[0]["requestedSchema"]["required"] == ["allow"], (r, p.asked)
        assert "the price is 5" in await p.tool("read_live", chat=str(TEAM))
        for text in ("not this", "nor this"):
            assert "declined" in await p.tool("send_message", chat=str(TEAM), text=text)
        waiting = asyncio.create_task(p.tool("send_message", chat=str(TEAM), text="later"))   # the window is closed: a command in a terminal
        while not (n := await pool.fetchval("SELECT id FROM requests WHERE status = 'waiting'")) or p.owner:
            await asyncio.sleep(0.1)
        await asyncio.sleep(0.5)
        async with pool.acquire() as con, con.transaction():
            await confirm.decide(con, n, True, "terminal")
        assert ": done" in await waiting
        # the window is still open when he answers in the terminal: nobody waits for it
        p.owner.append(None)
        waiting = asyncio.create_task(p.tool("send_message", chat=str(TEAM), text="from there"))
        while not (n := await pool.fetchval("SELECT id FROM requests WHERE status = 'waiting'")) or p.owner:
            await asyncio.sleep(0.1)
        async with pool.acquire() as con, con.transaction():
            await confirm.decide(con, n, True, "terminal")
        t = time.monotonic()
        assert ": done" in await waiting and time.monotonic() - t < 10
        r = await p.tool("read_live", chat=str(TEAM))
        assert "from there" in r
        assert "later" in r and "not this" not in r and "nor this" not in r, r
        # where the owner lets agents write at once no window opens
        n = len(p.asked)
        await permits.allow(pool, TEAM, "Team", True)
        r = await p.tool("send_message", chat=str(TEAM), text="right away")
        assert "right away" in await p.tool("read_live", chat=str(TEAM)) and len(p.asked) == n and "undo_change" in r, r
        change = int(re.search(r"#(\d+)", r)[1])
        assert "Undone" in await p.tool("undo_change", change_id=change) and "right away" not in (r := await p.tool("read_live", chat=str(TEAM)))
        assert "tg-reader-mcp" not in r and "messages.SendMessage" not in p.said()
    await pool.close()


async def for_later() -> None:
    """Scheduled, shown, changed and cancelled; and what waits in a chat that the owner closes with a command is cancelled there."""
    pool = await fresh()
    day = f"{datetime.now(timezone.utc) + timedelta(days=2):%Y-%m-%d} 12:00"
    async with programs() as start:
        p = start()
        await p.hello(elicitation={})
        await p.until("plan number 5", "read_saved", chat=str(TEAM))
        await permits.set_level(pool, "send")
        p.owner += [{"action": "accept", "content": {"allow": True}}] * 2
        r = await p.tool("send_message", chat=str(TEAM), text="the price is 5", at=day)
        assert "done: scheduled [s5]" in r and f"on {day} ({cfg.tz})" in p.asked[0]["message"] and "the price is 5" not in await p.tool("read_live", chat=str(TEAM)), (r, p.asked)
        r = await p.tool("scheduled_messages", chat=str(TEAM))
        assert r.startswith('"Команда": scheduled\n[s5] ') and r.endswith("| Me: the price is 5"), r
        # he has confirmed it, so he is asked of a change too, whatever he allows there since
        await permits.allow(pool, TEAM, "Team", True)
        assert ": done" in await p.tool("change_scheduled", chat=str(TEAM), scheduled_id="s5", action="edit", text="the price is 6") and 'message s5, ' in p.asked[1]["message"], p.asked
        r = await p.tool("send_message", chat=str(TEAM), text="and the second", at=day)
        assert "[s6]" in r and "undo_change" in r and "ERROR" in await p.tool("change_scheduled", chat=str(TEAM), scheduled_id="6", action="cancel"), r
        r = await p.tool("change_scheduled", chat=str(TEAM), scheduled_id="s6", action="edit", at=day.replace("12:00", "13:00"))
        assert f"13:00 ({cfg.tz})" in r and len(p.asked) == 2, r
        r = await p.tool("scheduled_messages", chat=str(TEAM))
        assert re.search(r"12:00 .*the price is 6\n.*13:00 .*and the second$", r), r
        third = await p.tool("send_message", chat=str(TEAM), text="and the third", at=day)
        assert "cancelled" in await p.tool("change_scheduled", chat=str(TEAM), scheduled_id="s7", action="cancel") and "[s7]" in third
        said = []
        with patch("builtins.print", lambda *a, **_: said.append(" ".join(map(str, a)))), patch.object(login, "person", lambda: False):
            await cli.cmd_close(SimpleNamespace(chat="Команда", delete=False))
        assert "Scheduled messages being cancelled: 2." in said, said
        while await pool.fetchval("SELECT count(*) FROM requests WHERE kind = 'undo' AND status = 'done'") < 2:
            await asyncio.sleep(0.1)
        await pool.execute("DELETE FROM closed_chats")
        await p.until("nothing is scheduled", "scheduled_messages", chat=str(TEAM))
        assert "the price" not in await p.tool("read_live", chat=str(TEAM))
    await pool.close()


async def files_from_the_folder() -> None:
    """A file goes from the folder for that and from nowhere else; the owner reads the whole path of it, and the agent a short one."""
    pool = await fresh()
    await permits.set_level(pool, "send")
    box, secret = home.OUTBOX, home.HOME / "secret.txt"
    secret.write_text("the session")
    (box / "price.csv").write_text("name;price\nA;1\n", encoding="utf-8", newline="\n")
    (box / "folder").mkdir()
    (box / "big.bin").write_bytes(b"x" * (outgoing.MOST + 1))
    (box / ".hidden").write_text("x")
    links = []
    with contextlib.suppress(OSError):   # Windows lets not everybody make one
        (box / "link.txt").symlink_to(secret)
        (box / "way").symlink_to(home.HOME)
        links = ["link.txt", "way/secret.txt"]
    async with programs() as start:
        p = start()
        await p.hello(elicitation={})
        await p.until("plan number 5", "read_saved", chat=str(TEAM))
        for name in ("../secret.txt", "..\\secret.txt", str(secret), "folder", "folder/x", ".hidden", "..", "none.txt", "C:price.csv", *links):
            r = await p.tool("send_message", chat=str(TEAM), file={"name": name})
            assert r.startswith("ERROR") and "the session" not in r, (name, r)
        assert home.shown(box) in await p.tool("send_message", chat=str(TEAM), file={"name": "none.txt"})
        assert "10 MB" in await p.tool("send_message", chat=str(TEAM), file={"name": "big.bin"})
        assert "ERROR" in await p.tool("send_message", chat=str(TEAM), file={"name": "price.csv", "upload": "0" * 64}) and not p.asked
        p.owner += [{"action": "accept", "content": {"allow": True}}, {"action": "decline"}]
        r = await p.tool("send_message", chat=str(TEAM), text="the **prices**", markdown=True, file={"name": "price.csv"})
        said = p.asked[0]["message"]
        assert ": done" in r and f"From: {box / 'price.csv'}\n" in said and 'File: "price.csv", 15 bytes, text/csv' in said and 'It begins: "name;price A;1"' in said, (r, said)
        assert "price.csv" in (r := await p.tool("read_live", chat=str(TEAM))) and "the prices" in r, r
        assert "declined" in await p.tool("send_message", chat=str(TEAM), file={"name": "note.txt", "text": "made by the agent"}) and "From: " not in p.asked[1]["message"]
        assert not await pool.fetchval("SELECT count(*) FROM outgoing") and "made by the agent" not in await p.tool("read_live", chat=str(TEAM))
    # he looks at the file where it lies: when he says yes it is the one that goes, or none is there
    csv, title = box / "price.csv", await pool.fetchval("SELECT title FROM dialogs WHERE id = $1", TEAM)
    was = csv.read_bytes()
    innocent = box / "innocent.csv"
    innocent.write_bytes(b"name;price\n")
    changed = ("failed", confirm.CHANGED)
    for now, want in ((b"name;price\nA;2\n", changed), (was, ("approved", "")), (None, ("approved", "")), (csv.mkdir, changed),
                      *((lambda to=to: csv.symlink_to(to), changed) for to in (innocent, box / "none") if links)):
        csv.write_bytes(was)
        data, path = home.outgoing(csv.name, outgoing.MOST)
        async with pool.acquire() as con, con.transaction():
            n = await confirm.ask(con, "send", {"chat_id": TEAM, "title": title, "account": "", "text": str(now), **outgoing.about(csv.name, await outgoing.keep(con, data), False), "path": path},
                                  account_id=1, chat_id=TEAM)
            csv.unlink()
            now() if callable(now) else csv.write_bytes(now) if now else None
            await confirm.decide(con, n, True, "terminal")
        assert tuple(await pool.fetchrow("SELECT status, result FROM requests WHERE id = $1", n)) == want, now
        csv.rmdir() if csv.is_dir() else csv.unlink(missing_ok=True)
    # a link that takes the place of a file after the look at it
    if links:
        def swapped(path, *mode):
            path.unlink()
            path.symlink_to(secret)
            return open(path, *mode)
        csv.write_bytes(was)
        with patch.object(home, "open", swapped, create=True):
            try:
                raise AssertionError(home.outgoing(csv.name, outgoing.MOST))
            except ValueError as e:
                assert "no such file" in str(e), e
    await pool.close()


async def owners_yes_by_the_new_protocol() -> None:
    """A client of 2026-07-28 is not asked in the middle of a call: it gets the question for an answer, and calls once more with what the
    owner said. The client is that of the library, as others will be."""
    from mcp import Client, StdioServerParameters
    from mcp_types import ElicitResult
    pool, asked, says = await fresh(), [], []

    async def owner_says(_context, params):
        asked.append(params.message)
        return ElicitResult(action=says[0][0], content=says.pop(0)[1])

    async def no_in_a_terminal(ready) -> str:
        while not (n := await pool.fetchval("SELECT id FROM requests WHERE status = 'waiting'")) or not ready():
            await asyncio.sleep(0.1)
        await asyncio.sleep(0.5)
        async with pool.acquire() as con, con.transaction():
            assert await confirm.decide(con, n, False, "terminal") == "declined", "it was still waiting"
        return "declined"
    program = StdioServerParameters(command=sys.executable, args=[str(HERE.with_name("lite_program.py"))], env={**os.environ, "PYTHONUTF8": "1"})
    async with Client(program, elicitation_callback=owner_says) as client:
        async def tool(name: str, **arguments) -> str:
            r = await client.call_tool(name, arguments)
            return ("ERROR " if r.is_error else "") + r.content[0].text
        assert client.protocol_version >= "2026-07-28", client.protocol_version
        for _ in range(100):
            if "plan number 5" in await tool("read_saved", chat=str(TEAM)):
                break
            await asyncio.sleep(0.2)
        await permits.set_level(pool, "send")
        assert "milk" not in await tool("note_to_self", text="milk") and not asked, "what only he sees needs no question"
        for action, content, words in (("accept", {"allow": True}, "Done"), ("accept", {"allow": False}, "declined"), ("decline", None, "declined"),
                                       ("accept", {"something": 1}, "terminal"), ("cancel", None, "terminal")):
            says.append((action, content))
            await pool.execute("DELETE FROM requests")
            answer = asyncio.create_task(tool("send_message", chat=str(TEAM), text=f"the price of {action} {content}"))
            if words == "terminal":   # that was neither yes nor no
                words = await no_in_a_terminal(lambda: not says)
            r = await answer
            assert words in r and f"the price of {action} {content}" in asked[-1], (action, content, r)
            assert await pool.fetchval("SELECT count(*) FROM requests") == 1, "asked for once"
        r = await tool("read_live", chat=str(TEAM))
        assert r.count("the price of") == 1 and "{'allow': True}" in r, r
        # what of the call was done without a question is told too, once
        await pool.execute("DELETE FROM requests")
        says.append(("accept", {"allow": True}))
        r = await tool("change_settings", values={"poll_sec": 300, "text_retention_days": 200})
        assert r.count("poll_sec: ") == 1 and "Done" in r and "365 -> 200" in asked[-1], r
        assert await pool.fetchval("SELECT count(*) FROM audit WHERE text LIKE '%300%'") == 1
    # one that cannot ask leaves it to the terminal
    await pool.execute("DELETE FROM requests")
    async with Client(program) as client:
        answer = asyncio.create_task(client.call_tool("change_settings", {"values": {"text_retention_days": 100}}))
        words = await no_in_a_terminal(lambda: True)
        assert words in (r := (await answer).content[0].text), r
    await pool.close()


async def answers_in_a_terminal() -> None:
    """writes, allow and approve: only where a person types. A pipe is an agent's."""
    pool = await fresh()
    await pool.execute("INSERT INTO dialogs (id, title, kind) VALUES (-5, 'Family', 'group'), (-6, 'Work', 'group')")
    said, words = [], []

    async def typed(prompt, hidden=False):
        said.append(prompt)
        return words.pop(0)

    async def refused(call) -> str:
        try:
            await call
        except login.Stop as e:
            return str(e)
        raise AssertionError("done")

    async def new(text: str) -> int:
        return await pool.fetchval("INSERT INTO requests (account_id, kind, payload) VALUES (1, 'send', $1) RETURNING id",
                                   json.dumps({"chat_id": -5, "title": "Family", "which": "", "account": "", "text": text}))
    level = lambda to=None: cli.cmd_writes(SimpleNamespace(level=to))   # noqa: E731
    allow = lambda chat=None, no=False: cli.cmd_allow(SimpleNamespace(chat=chat, no=no))   # noqa: E731
    approve = lambda: cli.cmd_approve(None)   # noqa: E731
    close = lambda chat, delete=False: cli.cmd_close(SimpleNamespace(chat=chat, delete=delete))   # noqa: E731
    reopen = lambda chat: cli.cmd_open(SimpleNamespace(chat=chat))   # noqa: E731
    count = lambda table: pool.fetchval(f"SELECT count(*) FROM {table}")   # noqa: E731
    terminal = patch.object(login, "person", lambda: True)
    first = await new("hello")
    with patch("builtins.print", lambda *a, **_: said.append(" ".join(map(str, a)))), patch.object(login, "typed", typed), patch.object(confirm, "WAIT_SEC", 0.0):
        # a pipe, and what says of itself that it is a terminal, as NUL does on Windows
        for stdin in (SimpleNamespace(isatty=lambda: False), None, *([open(os.devnull)] if os.name == "nt" else [])):
            with patch.object(cli.sys, "stdin", stdin):
                for call in (level("send"), allow("Family"), approve(), close("Family", True), reopen("Family")):
                    assert "terminal" in await refused(call)
        with patch.object(cli.sys, "stdin", SimpleNamespace(isatty=lambda: False)):
            await level()   # to look is no harm
            assert "off" in said[-1] and await permits.level(pool) == "off"
            await close("Family")   # nor to close
            assert await count("closed_chats") == 1 and "terminal" in await refused(reopen("Family")) and await count("closed_chats") == 1
        with terminal:
            for word in ("", "n"):   # a chat he has closed is opened by nobody else, and what is saved is deleted by nobody else
                words += [word, word]
                assert "Nothing" in await refused(reopen("Family")) and "Nothing" in await refused(close("Work", True))
                assert await count("closed_chats") == 1 and await count("purge_requests") == 0
            words.append("y")
            await reopen("Family")
            assert await count("closed_chats") == 0 and "open to the agent" in said[-1]
            await reopen("Family")
            assert "was not closed" in said[-1]
            for word in ("", "n", "sure"):   # typed, not only run
                words.append(word)
                assert "Nothing" in await refused(level("send")) and await permits.level(pool) == "off"
            words.append("y")
            await level("send")
            assert await permits.level(pool) == "send" and "allow" in said[-1]
            await allow()
            assert "allow" in said[-1]
            words.append("n")
            assert "Nothing" in await refused(allow("Family")) and not await permits.direct(pool, -5)
            words.append("y")
            await allow("Family")
            assert await permits.direct(pool, -5) and not await permits.direct(pool, -6) and "Family" in said[-1]
            said.clear()
            await allow()
            assert "Family" in said[0]
            await allow("Family", no=True)
            assert not await permits.direct(pool, -5) and "any more" in said[-1]
            await allow("Family", no=True)
            assert "was not allowed" in said[-1]
            await permits.set_level(pool, "self")   # it does nothing alone, and the agent would be refused
            words.append("y")
            await allow("Family")
            assert "at once" not in said[-1] and "writes send" in said[-1] and await permits.direct(pool, -5)
            await permits.set_level(pool, "send")
            await permits.allow(pool, -5, "Family", False)
            # the owner has left the chat since, or it has another number: what was allowed is taken back all the same
            await permits.allow(pool, -77, "Old one", True)
            await allow("Old one", no=True)
            assert not await permits.direct(pool, -77) and "any more" in said[-1]
            # closed and opened again, a chat is opened to be read: to write there at once is asked anew
            await permits.allow(pool, -5, "Family", True)
            words += ["y", "y"]
            await close("Family")
            await reopen("Family")
            assert "open" in said[-1] and not await count("closed_chats") + await count("direct_chats"), said
            words.clear()
            # what is saved of it is still being deleted: it stays closed, and he is told before he is asked
            await pool.execute("INSERT INTO closed_chats (chat_id, title) VALUES (-5, 'Family')")
            await pool.execute("INSERT INTO purge_requests (chat_id) VALUES (-5)")
            await pool.execute("INSERT INTO chats (id, title, kind) VALUES (-5, 'Family', 'group')")
            await pool.execute("INSERT INTO messages (chat_id, msg_id, date, text) VALUES (-5, 1, now(), 'x')")
            assert "being deleted" in await refused(reopen("Family")) and await count("closed_chats") == 1
            for table in ("closed_chats", "purge_requests", "messages", "chats"):
                await pool.execute(f"DELETE FROM {table}")
            second, third = await new("goodbye"), await new("maybe")
            said.clear()
            words += ["y", "", "n"]   # an empty line answers nothing
            await approve()
            assert [r["status"] for r in await pool.fetch("SELECT status FROM requests ORDER BY id")] == ["approved", "waiting", "declined"], said
            assert any("serve" in s for s in said), "nobody is connected to Telegram to do it"
            assert any(f"\nr{first}\n" in s and "hello" in s for s in said) and await pool.fetchval("SELECT decided_by FROM requests WHERE id = $1", first) == "terminal"
            # with a copy of the program at work he is told how it ended
            fourth, lock = await new("again"), owner.take(home.LOCK)
            words += ["", "y"]
            said.clear()
            await approve()
            os.close(lock)
            assert any("Being done" in s for s in said) and not any("serve" in s for s in said) and "confirmed" in said[-1], (fourth, said)
            said.clear()
            await journal.told(pool, "by the agent \x1b[2J\x1b[1;1H\x9b2J\x07\u202e")   # what an agent writes does not command the terminal
            await pool.execute("INSERT INTO dialogs (id, title, kind) VALUES (-8, 'Odd \x1b[2J', 'group')")
            await close("Odd")
            await close(None)
            assert any("Odd" in s for s in said)
            await cli.cmd_status(None)
            assert not [s for s in said if any(c in s for c in "\x1b\x9b\x07\u202e")], said
            assert any("send" in s for s in said) and any("approve" in s for s in said), said
            assert any("by the agent" in s for s in said) and not any("may write there" in s for s in said), said
            await pool.execute("DELETE FROM requests")
            await approve()
            assert "Nothing" in said[-1], (second, third)
    # each of them is told in the journal as his own: writes, allow, allow --no; close, open, close
    assert await pool.fetchval("SELECT count(*) FROM audit WHERE made_by = 'owner'") == 10
    await pool.close()


async def left_to_be_sent() -> None:
    """Each command that takes something from agents asks of what they have scheduled there; who does not type is not asked, and it is cancelled."""
    pool = await fresh()
    await pool.execute("INSERT INTO dialogs (id, title, kind, folders, last_date) VALUES (-5, 'Family', 'group', '[\"Home\"]', now()), (-6, 'Work', 'group', '[\"Team\"]', now())")
    for chat, n in ((-5, 5), (-5, 6), (-6, 5)):
        await journal.write(pool, f"s{n}", "telegram", json.dumps({"chat": chat, "msg": n, "what": "scheduled"}), None,
                            {"said": "", "at": (datetime.now(timezone.utc) + timedelta(days=100)).isoformat()}, account_id=1, chat_id=chat, by_collector=True)
    said, words = [], []

    async def typed(prompt, hidden=False):
        said.append(prompt)
        return words.pop(0)
    run = lambda what, *args: getattr(cli, f"cmd_{what}")(cli.parser().parse_args([what, *args]))   # noqa: E731
    tables = ("closed_chats", "direct_chats", "chosen_only", "chosen_chats", "chosen_folders", "requests")

    async def before() -> None:
        for t in tables:
            await pool.execute(f"DELETE FROM {t}")
        await permits.set_level(pool, "send")
        await permits.allow(pool, -5, "Family", True)
        await pool.execute("INSERT INTO chosen_chats (chat_id, title) VALUES (-5, 'Family')")
        await pool.execute("INSERT INTO chosen_folders (name) VALUES ('Team')")

    async def only() -> None:
        await pool.execute("INSERT INTO chosen_only (one) VALUES (true)")

    async def but_one() -> None:
        await pool.execute("DELETE FROM chosen_folders")
    changed = lambda: pool.fetchval("SELECT count(*) FROM audit WHERE made_by = 'owner'")   # noqa: E731
    ways = ((3, ("writes", "off"), None), (3, ("writes", "self"), None), (2, ("close", "Family"), None), (2, ("allow", "Family", "--no"), None),
            (2, ("choose", "Family", "--no"), only), (1, ("choose", "--folder", "Team", "--no"), only), (1, ("sees", "chosen"), but_one))
    # a new command has to be put here: among the ways above, if it takes something from agents
    commands = next(a.choices for a in cli.parser()._actions if a.dest == "cmd")
    assert set(commands) - {"login", "connect", "folders", "open", "approve", "voice", "status", "serve"} == {args[0] for _, args, _ in ways} | {"setup"}, list(commands)
    with patch("builtins.print", lambda *a, **_: said.append(" ".join(map(str, a)))), patch.object(login, "typed", typed):
        for n, args, made in ways:
            typed_only = args[1] == "self"   # it is agreed to first, and nobody else gives this command
            for word, person in (("n", True), ("", True), (None, False))[:2 if typed_only else 3]:
                await before()
                if made:
                    await made()
                words += ["y"] * typed_only + [word] * person
                said.clear()
                had = await changed()
                with patch.object(login, "person", lambda person=person: person):
                    await run(*args)
                asked = [s for s in said if "still to be sent" in s]
                assert not words and len(asked) == person and (not person or asked[0].endswith(f": {n}.")), (args, word, said)
                assert await changed() == had + 1, (args, "what he has asked for is done once, whatever he says of them")
                left = [(json.loads(r["payload"])["scheduled"], r["status"], r["decided_by"]) for r in await pool.fetch("SELECT * FROM requests WHERE kind = 'undo'")]
                assert left == ([] if word == "n" else [(True, "approved", "terminal")] * n), (args, word, left)
                assert any(f"cancelled: {n}." in s and "tg-reader-mcp serve" in s for s in said) == (word != "n"), (args, said)
                assert sum("write at once any more: 1." in s for s in said) == (args[1:] == ("Family", "--no") and args[0] == "choose"), (args, word, said)
        # setup: what is hidden by the answer to its question is asked of too
        await before()
        await pool.execute("DELETE FROM chosen_chats")
        await pool.execute("DELETE FROM chosen_folders")
        await pool.execute("INSERT INTO state (key, value) VALUES ('folders', '[\"Home\", \"Team\"]')")
        words += ["2", "y", ""]
        said.clear()
        with patch.object(login, "person", lambda: True), patch.object(cli, "_me", AsyncMock(return_value="Somebody")), patch.object(cli, "_connect", AsyncMock()), \
                patch.object(cli, "_apart", lambda: False):   # wherever these checks are run
            await run("setup")
        assert not words and [s for s in said if "still to be sent" in s][0].endswith(": 2.") and any("write at once any more: 1." in s for s in said), said
        assert await pool.fetchval("SELECT count(*) FROM requests WHERE kind = 'undo' AND status = 'approved'") == 2 and await pool.fetchval("SELECT count(*) FROM chosen_only") == 1
        # nothing is hidden by these, so there is nothing to ask of; and what was not allowed there is not taken away
        await before()
        await only()
        await pool.execute("INSERT INTO chosen_folders (name) VALUES ('Home')")
        await pool.execute("DELETE FROM direct_chats")
        with patch.object(login, "person", lambda: True):
            for args in (("choose", "Family", "--no"), ("allow", "Family", "--no")):
                await run(*args)
        assert not await pool.fetchval("SELECT count(*) FROM requests")
        # left once, they are cancelled by closing the chat once more
        words.append("n")
        with patch.object(login, "person", lambda: True):
            await run("close", "Family")
        with patch.object(login, "person", lambda: False):
            await run("close", "Family")
        assert await pool.fetchval("SELECT count(*) FROM requests WHERE kind = 'undo'") == 2 and not words
    await pool.close()


async def what_agents_see() -> None:
    """sees and choose: to show agents more takes the owner at his keyboard, to show less takes nobody."""
    pool = await fresh()
    await pool.execute("INSERT INTO dialogs (id, title, kind, folders, last_date) VALUES (-5, 'Family', 'group', '[\"Home\"]', now()), "
                       "(-6, 'Work', 'group', '[\"Team\"]', now() - interval '1 hour'), (-7, 'Safe', 'group', '[\"Team\", \"Home\"]', now() - interval '2 hours'), "
                       "(-8, 'Neighbours', 'group', '[]', now() - interval '3 hours')")
    await pool.execute("INSERT INTO closed_chats (chat_id, title) VALUES (-7, 'Safe')")
    said, words = [], []

    async def typed(prompt, hidden=False):
        said.append(prompt)
        return words.pop(0)

    async def refused(call) -> str:
        try:
            await call
        except login.Stop as e:
            return str(e)
        raise AssertionError("done")

    async def told(call) -> str:
        said.clear()
        await call
        assert not words, words
        return "\n".join(said)

    async def seen() -> set[str]:
        return {r["title"] for r in await pool.fetch("SELECT d.title FROM dialogs d WHERE d.id NOT IN (SELECT chat_id FROM closed_chats) AND "
                                                     "(NOT EXISTS (SELECT 1 FROM chosen_only) OR d.id IN (SELECT id FROM chosen_now))")}
    sees = lambda what=None: cli.cmd_sees(cli.parser().parse_args(["sees", *([what] if what else [])]))   # noqa: E731
    choose = lambda *args: cli.cmd_choose(cli.parser().parse_args(["choose", *args]))   # noqa: E731
    owners = lambda: pool.fetchval("SELECT count(*) FROM audit WHERE made_by = 'owner'")   # noqa: E731
    pipe, terminal = (patch.object(login, "person", lambda is_one=is_one: is_one) for is_one in (False, True))
    everything = {"Family", "Work", "Neighbours"}
    with patch("builtins.print", lambda *a, **_: said.append(" ".join(map(str, a)))), patch.object(login, "typed", typed), contextlib.redirect_stderr(io.StringIO()):
        for wrong in (["choose", "Family", "--folder", "Home"], ["sees", "some"]):
            try:
                cli.parser().parse_args(wrong)
                raise AssertionError(wrong)
            except SystemExit:
                pass
        with terminal:
            assert "not known yet" in await refused(choose("--folder", "Home"))
        await pool.execute("INSERT INTO state (key, value) VALUES ('folders', $1)", '["Home", "Team"]')
        with pipe:   # an agent that runs commands: it may look, and show itself less
            r = await told(sees())
            assert "all the chats but the closed ones" in r and "Nothing is chosen" in r and "sees chosen" in r and r.splitlines() == (await told(choose())).splitlines(), r
            for call in (choose("Family"), choose("--folder", "Home"), choose("-5")):
                assert "terminal" in await refused(call)
            r = await told(sees("chosen"))
            assert "chats: 0." in r and "Nothing is chosen" in r and not await seen()
            for call in (choose("Family"), choose("--folder", "Home"), sees("all")):
                assert "terminal" in await refused(call)
            assert not await seen() and await owners() == 1 and "chats: 0." in await told(sees("chosen")) and await owners() == 1
        with terminal:
            for word in ("", "n", "sure"):   # typed, not only run
                for call in (sees("all"), choose("family"), choose("--folder", "home")):
                    words.append(word)
                    assert "Nothing is changed" in await refused(call) and not await seen(), word
            assert "is closed" in await refused(choose("Safe")) and "no such chat" in await refused(choose("Nobody"))
            assert "do not see" in await refused(cli.cmd_allow(SimpleNamespace(chat="Family", no=False))) and not await pool.fetchval("SELECT count(*) FROM direct_chats")
            assert "Home, Team" in await refused(choose("--folder", "Nowhere"))
            words.append("y")
            r = await told(choose("family"))
            assert '"Family" is chosen' in r and "chats: 1." in r and await seen() == {"Family"}
            # what the folder shows is named first, without what is closed or chosen already; what an agent has moved is marked
            await pool.execute("INSERT INTO audit (text, kind, ref, account_id, chat_id, was, became, by_collector) VALUES ('x', 'telegram', $1, 1, -6, $2, $3, true)",
                               json.dumps({"what": "folder", "folder": "Team", "chat": -6}), '{"in": false}', '{"in": true}')
            await pool.execute("INSERT INTO dialogs (id, title, kind, folders, last_date) SELECT 100 + value, 'Many', 'user', '[\"Team\"]', now() FROM json_each($1)", json.dumps(list(range(25))))
            words.append("n")
            await refused(choose("--folder", "TEAM"))
            r = "\n".join(said)   # the one an agent has moved comes first, though the others are later
            assert re.search(r"Folder Team:\n +-6  Work \(an agent", r) and r.count("  Many") == 19 and "and 6 more\nMoved by an agent: 1," in r, r
            await pool.execute("DELETE FROM dialogs WHERE title = 'Many'")
            words.append("y")
            r = await told(choose("--folder", "TEAM"))
            assert re.search(r"-6  Work \(an agent", r) and r.index("Work") < r.index("Agents will see") and "Safe" not in r and '"Team" is chosen' in r, r
            assert await seen() == {"Family", "Work"}
            r = await told(sees())
            assert "chats: 2." in r and "Chosen folders: Team" in r and "-5  Family" in r and "Neighbours" not in r and "sees chosen" not in r, r
            words.append("y")
            assert "-5" not in await told(choose("--folder", "Home"))   # chosen already
            assert "Agents see only what you have chosen, chats: 2." in await told(cli.cmd_status(None)), said
        with pipe:
            r = await told(choose("Family", "--no"))
            assert "not chosen any more" in r and "all the same" in r and await seen() == {"Family", "Work"}, r
            assert "not chosen any more" in await told(choose("--folder", "home", "--no")) and await seen() == {"Work"}
            assert "was not chosen" in await told(choose("--folder", "home", "--no")) and "was not chosen" in await told(choose("Family", "--no"))
            # a folder that is gone from Telegram, and a chat the owner has left
            await pool.execute("UPDATE state SET value = '[\"Home\"]' WHERE key = 'folders'")
            await pool.execute("INSERT INTO chosen_chats (chat_id, title) VALUES (-77, 'Old one')")
            r = await told(choose())
            assert "Team (not in Telegram)" in r and "-77  Old one" in r, r
            await told(choose("--folder", "Team", "--no"))
            await told(choose("Old one", "--no"))
            assert not await pool.fetchval("SELECT count(*) FROM chosen_folders") + await pool.fetchval("SELECT count(*) FROM chosen_chats")
        with terminal:   # nothing is chosen: he is asked for the folders at once
            await pool.execute("UPDATE state SET value = '[\"Home\", \"Team\"]' WHERE key = 'folders'")
            words += ["3", "2, 1", "y"]
            r = await told(sees("chosen"))
            assert "from 1 to 2" in r and "-5  Family" in r and "chats: 2." in said[-1] and await seen() == {"Family", "Work"}, r
            assert re.search(r"-6  Work \(an agent.*\n +-5  Family\n", await told(sees("chosen"))), said
            words.append("y")
            assert "all the chats but" in await told(sees("all")) and await seen() == everything
            assert "sees chosen" in await told(choose()) and "all the chats but" in await told(sees("all"))   # it is so: no question
            # the first question of a setup: all the chats, or some folders
            words += ["", "2"]
            assert await login.ask_sight(pool) is None and await login.ask_sight(pool) == ["Team"] and "for all the chats" in said[-1]
            words.append("")
            assert await login.ask_sight(pool, every=False) == []
        # a copy of an older version would show its agent every chat: he is told what to close, and that it is not so yet
        lock = owner.take(home.LOCK)
        home.write(home.OWNER, json.dumps({"pid": 4321, "port": 9, "token": "x", "db": store.VERSION - 1}))
        with patch.object(owner, "WAIT", 0.5):
            err = await refused(sees("chosen"))
        assert "4321" in err and "not so yet" in err and "Close all AI clients" in err and await seen() == {"Family", "Work"}, err
        os.close(lock)   # it has ended, and only its file is left
        assert "chats: 2." in await told(sees("chosen"))
        # one that is just starting has the lock and has not said yet who it is: nobody knows what it shows
        owner.forget()
        lock = owner.take(home.LOCK)
        with patch.object(owner, "WAIT", 0.5):
            err = await refused(sees("chosen"))
        assert "not known" in err and "older version is running" not in err and "Close all AI clients" in err, err

        async def meanwhile(what) -> tuple[dict | None, float]:
            t, waiting = time.monotonic(), asyncio.ensure_future(owner.older(pool))
            await asyncio.sleep(0.7)
            assert not waiting.done()
            what()
            return await waiting, time.monotonic() - t
        say = lambda db: lambda: home.write(home.OWNER, json.dumps({"pid": 4321, "port": 9, "token": "x", "db": db}))   # noqa: E731
        with patch.object(owner, "WAIT", 2.0):
            at, took = await meanwhile(say(store.VERSION - 1))
            assert at["pid"] == 4321 and took > 2, (at, took)
            owner.forget()
            at, took = await meanwhile(say(store.VERSION))
            assert at is None and took < 2, (at, took)
            owner.forget()
            at, took = await meanwhile(lambda: os.close(lock))
            assert at is None and took < 2, (at, took)
        # the others of it have the database without a lock: they need a moment after the upgrade
        await pool.execute("INSERT INTO state (key, value) VALUES ('upgraded', '4')")
        t = time.monotonic()
        with patch.object(owner, "SETTLED", 1.5):
            assert "chats: 2." in await told(sees("chosen"))
        assert time.monotonic() - t > 1, "said too early"
        owner.forget()
    texts = [r["text"] for r in await pool.fetch("SELECT text FROM audit WHERE made_by = 'owner' ORDER BY id")]
    assert texts[:3] == ["agents see only the chosen chats", 'chat "Family": chosen for agents to see', 'folder "Team": chosen for agents to see'], texts
    await pool.close()


async def hidden_and_shown() -> None:
    """To write at once is for as long as the owner lets agents see the chat: hidden by him and shown again, it is only to be read."""
    pool, said = await fresh(), []
    await pool.execute("INSERT INTO dialogs (id, title, kind, folders) VALUES (-5, 'Old team', 'group', '[]'), (-1007, 'Team', 'supergroup', '[]'), "
                       "(6, 'Ann', 'user', '[\"Home\"]'), (7, 'Bob', 'user', '[]')")
    await pool.execute("INSERT INTO state (key, value) VALUES ('folders', '[\"Home\"]'), ('migrated:-5', '-1007')")

    async def run(*args) -> str:
        said.clear()
        await getattr(cli, "cmd_" + args[0])(cli.parser().parse_args(args))
        return "\n".join(said)

    async def direct(*chats: int) -> bool:
        return {i for i in (-5, -1007, 6, 7) if await permits.direct(pool, i)} == set(chats) == {r[0] for r in await pool.fetch("SELECT chat_id FROM direct_chats")}
    with patch("builtins.print", lambda *a, **_: said.append(" ".join(map(str, a)))), \
            patch.multiple(login, person=lambda: True, typed=lambda *_a, **_k: asyncio.sleep(0, "y")):
        for chat in ("-1007", "Ann", "Bob"):
            await run("allow", chat)
        await pool.execute("INSERT INTO direct_chats (chat_id) VALUES (-5)")   # from before it grew
        assert "at once" not in await run("choose", "Bob") and await direct(-5, -1007, 6, 7)
        r = await run("sees", "chosen")
        assert "write at once any more: 2." in r and "tg-reader-mcp allow" in r and await direct(7), r   # the group is one chat
        assert "at once" not in await run("sees", "chosen") + await run("sees", "all") and await direct(7)
        await run("sees", "chosen")
        assert "write at once any more: 1." in await run("choose", "Bob", "--no") and await direct()
        assert "at once" not in await run("choose", "Bob") + await run("choose", "--folder", "Home") + await run("choose", "Team") and await direct()
        for chat in ("Bob", "Ann", "-1007"):
            await run("allow", chat)
        assert await direct(6, 7, -1007)
        assert "write at once any more: 1." in await run("choose", "--folder", "home", "--no")
        assert "write at once any more: 1." in await run("choose", "-5", "--no")
        await run("choose", "--folder", "Home")
        await run("choose", "Team")
        assert await direct(7)
        # out of the folder in Telegram and back again: the owner has moved it, and it is as it was. Shown by another word of his, it is not
        await run("allow", "Ann")
        await pool.execute("UPDATE dialogs SET folders = '[]' WHERE id = 6")
        assert not await permits.direct(pool, 6)
        await pool.execute("UPDATE dialogs SET folders = '[\"Home\"]' WHERE id = 6")
        assert await direct(6, 7)
        await pool.execute("UPDATE dialogs SET folders = '[]' WHERE id = 6")
        assert "write at once any more: 1." in await run("sees", "all") and await direct(7)
    await pool.close()


async def only_the_chosen() -> None:
    """A copy that runs takes it from the next question on, live and saved."""
    pool = await fresh()
    async with programs() as start:
        p = start()
        await p.hello()
        await p.until("plan number 5", "search_saved", query="plan")
        assert "private question" in await p.tool("read_live", chat=str(OLENA)) and "code of" in await p.tool("read_saved", chat=str(SAFE))
        with patch("builtins.print", lambda *a, **_: None), patch.object(login, "person", lambda: False):
            await cli.cmd_sees(SimpleNamespace(what="chosen"))
        for tool, chat in (("read_live", OLENA), ("read_live", TEAM), ("read_saved", SAFE), ("read_unread", OLENA)):
            r = await p.tool(tool, chat=str(chat))
            assert "chosen" in r and "tg-reader-mcp choose" in r and "private question" not in r and "code of" not in r, r
        with patch("builtins.print", lambda *a, **_: None), patch.multiple(login, person=lambda: True, typed=lambda *_a, **_k: asyncio.sleep(0, "y")):
            await cli.cmd_choose(SimpleNamespace(chat=str(TEAM), folder=None, no=False))
            assert "plan number 5" in await p.tool("read_live", chat=str(TEAM)) and "chosen" in await p.tool("read_saved", chat=str(SAFE))
            await cli.cmd_choose(SimpleNamespace(chat=None, folder=FOLDER, no=False))
        assert "code of" in await p.tool("read_saved", chat=str(SAFE)) and "chosen" in await p.tool("read_live", chat=str(OLENA))
        assert "private question" not in await p.tool("search_live", query="question")
    await pool.close()


async def answered_before_the_question() -> None:
    """What was typed before a question is shown is no answer to it."""
    keys = list("y\r")
    if os.name == "nt":
        import msvcrt
        dropped = patch.multiple(msvcrt, kbhit=lambda: bool(keys), getwch=lambda: keys.pop(0))
    else:
        import termios
        dropped = patch.object(termios, "tcflush", lambda *_: keys.clear())

    async def typed(prompt, hidden=False):
        return keys.pop(0) if keys else ""
    with dropped, patch.object(login, "typed", typed):
        assert await login.yes("Do it?") is None and not keys
        for word, means in (("Y ", True), ("yes", True), ("no", False), ("maybe", None)):
            with patch.object(login, "typed", lambda *_a, word=word, **_k: asyncio.sleep(0, word)):
                assert await login.yes("Do it?") is means, word


async def broken_in_the_middle() -> None:
    """The copy that holds the connection ends while it does what another one has asked: a note is not written twice, what only reads is asked again."""
    calls = []

    class Http:
        def __init__(self, *_a, **_k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            pass

        async def post(self, url, **_k):
            calls.append(str(url))
            raise error
    at = {"db": owner.VERSION, "port": 1, "token": "t"}
    for path, error, times in (("/act", httpx.ReadError("x"), 1), ("/act", httpx.RemoteProtocolError("x"), 1), ("/act", httpx.ConnectError("x"), 2),
                               ("/message", httpx.ReadError("x"), 2)):
        calls.clear()
        with patch.object(owner.httpx, "AsyncClient", Http), patch.object(owner, "address", lambda: at), patch.object(owner, "WAIT", 0.5):
            try:
                await owner.ask(path, {}, {})
                raise AssertionError("answered")
            except (httpx.ReadError, httpx.RemoteProtocolError):   # said in words by mcp_server.internal(): tests/mcp_tools.py, broken_off
                assert times == 1, (path, error)
            except httpx.ConnectError:
                assert times > 1, (path, error)
        assert (len(calls) == 1) == (times == 1), (path, error, calls)


async def signing_in() -> None:
    """The phone, the code, the password; what is left on the disk after it, and after one that failed."""
    from connector import FakeClient
    pool = await fresh(session="")
    # a client was connected to it before the sign-in, or Telegram has ended the last one
    await pool.execute("INSERT INTO state (key, value) VALUES ('session', 'none'), ('alert:collector', 'sign in'), ('peers', '{}')")
    await pool.close()

    class Client(FakeClient):
        def __init__(self):
            super().__init__(tg_id=ME)
            self.session = SimpleNamespace(save=lambda: "the new session")
            self.allowed_names = login.SignIn.allowed

        async def __call__(self, request):
            if type(request).__name__ == "GetDialogFiltersRequest":
                return T.messages.DialogFilters(filters=Telegram().filters)
            return await super().__call__(request)

    said, prompts = [], []

    async def typed(prompt, hidden=False):
        prompts.append((prompt, hidden))
        return answers.pop(0)

    async def run(client, *given, phone=True):
        answers[:] = given
        said.clear()
        prompts.clear()
        with patch.object(login, "make_client", lambda *_: client), patch.object(login, "typed", typed), \
                patch.object(login, "person", lambda: True), \
                patch("builtins.print", lambda *a, **_: said.append(" ".join(map(str, a)))):
            await login.login(phone)
    answers: list[str] = []
    app = ["12345", "0123456789abcdef0123456789abcdef"]
    # stopped at the code, by the phone or the QR code: what Telegram has taken is not asked for again, what it has refused is
    for phone, error, kept in ((True, errors.ApiIdInvalidError(None), False), (True, None, True), (False, None, True)):
        client = Client()
        client.code_errors = [errors.PhoneCodeInvalidError(None)] * 5
        client.qr_login = AsyncMock(return_value=SimpleNamespace(_resp=None))   # "The sign-in failed" right after the code is there
        if error:
            client.send_code_request = AsyncMock(side_effect=error)
        try:
            await run(client, *app, *(["+380501234567"] + ["0"] * 5 * (not error)) * phone, phone=phone)
            raise AssertionError("signed in")
        except (login.Stop, errors.ApiIdInvalidError):
            assert ("TG_API_ID" in home.settings()) is kept and not home.session_made(), (phone, error)
            home.SETTINGS.unlink(missing_ok=True)
    client = Client()
    client.code_errors = [errors.PhoneCodeInvalidError(None), errors.SessionPasswordNeededError(None), errors.PasswordHashInvalidError(None)]
    await run(client, *app, "+380 50 123-45-67", "11111", "22222", "wrong", "right", "1")
    assert not answers and home.read(home.SESSION) == "the new session"
    assert home.settings()["TG_API_ID"] == "12345" and home.settings()["TG_API_HASH"] == app[1]
    assert client.events[-1] == "disconnect" and client.events.count("connect") == 1
    assert not any("Reader (read-only)" in x for x in said), said
    # what must not be seen on the screen was asked for as such, and is nowhere in the files
    assert [hidden for _, hidden in prompts] == [False, True, False, True, True, True, True, False], prompts
    left = "".join(p.read_text(encoding="utf-8", errors="replace") for p in home.HOME.iterdir() if p.is_file())
    assert "22222" not in left and "501234567" not in left and "right" not in left
    pool = await store.open_db(home.DATABASE)
    assert json.loads(await pool.fetchval("SELECT value FROM settings WHERE key = 'folders'")) == [FOLDER]
    assert json.loads(await pool.fetchval("SELECT value FROM state WHERE key = 'me'"))["id"] == ME
    assert json.loads(await pool.fetchval("SELECT value FROM state WHERE key = 'folders'")) == [FOLDER]   # for the command "folders"
    assert await pool.fetchval("SELECT count(*) FROM state WHERE key = 'peers'") == 0   # what one sign-in knew is not for another
    said.clear()
    with patch("builtins.print", lambda *a, **_: said.append(" ".join(map(str, a)))):
        await cli.cmd_status(None)
    scope.pools = store.Pools(pool)
    assert "not signed in" not in said[0] and "signed out" not in await M.search_saved("plan"), said
    # again, by the QR code: the application is not asked for any more
    client = Client()
    client.scanned.set()
    assert "38;2;" not in login.drawn("tg://login?token=x")   # the Terminal of macOS knows no such colours before macOS 26
    home.write(home.SESSION, "old")
    await run(client, "", phone=False)
    assert home.read(home.SESSION) == "the new session" and any("\u2580" in x for x in said)
    assert any("Nothing is saved" in x and "tg-reader-mcp folders" in x for x in said), said   # Enter: no folder
    assert any("Devices" in x and "\"Reader\"" in x for x in said), said   # the last one goes on in Telegram
    # a folder has the same number in both questions, which come one after another, whatever its place in Telegram is
    client = Client()
    client.scanned.set()
    with patch.object(login, "titles", lambda _client: asyncio.sleep(0, ["Work", "Family", "Odd"])):
        await run(client, "1", phone=False)
    assert json.loads(await pool.fetchval("SELECT value FROM settings WHERE key = 'folders'")) == ["Family"] and "  1. Family" in said, said
    answers[:] = ["1"]
    with patch.object(login, "typed", typed), patch("builtins.print", lambda *a, **_: None):
        assert await login.ask_sight(pool) == ["Family"]
    # another person: the archive is of the first one, the session just made is ended
    client = Client()
    client.tg_id = 999
    home.write(home.SESSION, "old")
    try:
        await run(client, "+380501234567", "1")
        raise AssertionError("two people in one archive")
    except login.Stop as e:
        assert "another Telegram" in str(e)
    assert home.read(home.SESSION) == "old" and "log_out" in client.events, client.events
    for given, word in ((("",) * 5, "number"), (("+380501234567", *["0"] * 5), "code")):
        client = Client()
        client.code_errors = [errors.PhoneCodeInvalidError(None)] * 9
        try:
            await run(client, *given)
            raise AssertionError("signed in")
        except login.Stop as e:
            assert word in str(e).lower() and home.read(home.SESSION) == "old", e
    await pool.close()


async def mistakes() -> None:
    """What a person may get wrong is told in a line that says where; no traceback."""
    await (await fresh()).close()

    async def told(*args: str) -> str:
        async with programs() as start:
            p = start(*args)
            p.p.stdin.close()
            code = await asyncio.to_thread(p.p.wait, 20)
            await p._reading
            assert code not in (0, 3) and "Traceback" not in p.said(), (code, p.said())
            return p.said()
    for line, word in (("BACKFILL_DAYS=a month", "BACKFILL_DAYS"), ("AGENT_LANG=ua", "AGENT_LANG"), ("TZ_NAME=Kyiv", "TZ_NAME"), ("TG_API_ID=x", "TG_API_ID")):
        name, _, value = line.partition("=")
        with patch.dict(os.environ):
            for k in ("BACKFILL_DAYS", "AGENT_LANG", "TZ_NAME", "TG_API_ID"):
                os.environ.pop(k, None)
            home.write(home.SETTINGS, line)
            for r in await asyncio.gather(told("status"), told()):
                assert word in r and str(home.SETTINGS) in r and "a month" not in r, r
    home.write(home.SETTINGS, "")
    with patch.dict(os.environ, {"TG_READER_HOME": str(home.SETTINGS)}):   # a file, for one
        r = await told("status")
        assert "TG_READER_HOME" in r and str(home.SETTINGS) in r, r
    # the bare name, typed: it waits for a client, and says so
    said = []
    with patch("reader.lite.run.main", AsyncMock()) as ran, patch("builtins.print", lambda *a, file=None: said.append((file, *a))):
        for typed in (False, True):
            with patch.object(login, "person", lambda typed=typed: typed):
                await cli.cmd_stdio(None)
            assert bool(said) is typed and ran.await_count == 1 + typed, said   # a client hears nothing but the protocol
    assert said[0][0] is sys.stderr and "tg-reader-mcp setup" in said[0][1] and "--help" in said[0][1], said
    with patch.dict(os.environ, {"MCP_ORIGIN": "http://localhost:3000"}):   # of another program: the word means nothing here
        async with programs() as start:
            p = start("status")
            assert await asyncio.to_thread(p.p.wait, 20) in (0, 3), p.said()
    with contextlib.closing(__import__("socket").create_server(("127.0.0.1", 0))) as taken:
        r = await told("serve", "--port", str(taken.getsockname()[1]))
        assert "--port" in r, r
    pool = await store.open_db(home.DATABASE)
    await pool.script("PRAGMA user_version = 999")
    await pool.close()
    try:
        for r in await asyncio.gather(told("status"), told("close", "x")):
            assert "newer" in r and "sign-in" not in r, r
    finally:
        home.DATABASE.unlink()


async def interrupted() -> None:
    """Ctrl+C where something is typed: the program ends, and the terminal shows again what is typed in it."""
    if os.name == "nt":
        return   # there are no such terminals here; a console was tried by hand
    import pty
    import select
    import termios
    await (await fresh(session="")).close()
    home.write(home.SETTINGS, "")

    def run(*answers: str) -> tuple[int, float, bool]:
        ours, theirs = pty.openpty()
        # from a shell, as people do: macOS takes the terminal away together with the program that it was given to
        shell = 'trap : INT; "$@"; echo "code $?"; stty -a; echo end'
        p = subprocess.Popen(["sh", "-c", shell, "sh", sys.executable, str(HERE.with_name("lite_program.py")), "login"], stdin=theirs, stdout=theirs, stderr=theirs,
                             start_new_session=True, preexec_fn=lambda: __import__("fcntl").ioctl(0, termios.TIOCSCTTY, 0))
        try:
            seen = b""

            def read_until(done) -> None:
                """A terminal always reads: on macOS a program does not even end while what it has written is not read."""
                nonlocal seen
                end = time.monotonic() + 10
                while not done():
                    assert time.monotonic() < end, seen
                    if select.select([ours], [], [], 0.05)[0]:
                        seen += os.read(ours, 1000)
            for prompt, answer in zip(("api_id: ", "api_hash (not shown): "), (*answers, "\x03")):
                read_until(lambda: prompt.encode() in seen)
                time.sleep(0.3)
                t = time.monotonic()
                os.write(ours, answer.encode())
            read_until(lambda: b"code " in seen)
            took = time.monotonic() - t
            read_until(lambda: seen.endswith(b"end\r\n"))
            code, *state = seen.split(b"code ")[1].split()   # one flag a line on some systems
            return int(code), took, b"echo" in state
        finally:
            p.kill()
            os.close(ours)   # before the wait: nothing is left to be read
            os.close(theirs)
            p.wait()
    for answers in ((), ("12345\n",)):
        code, took, echo = await asyncio.to_thread(run, *answers)
        assert code == 130 and took < 3 and echo, (answers, code, took, echo)


async def held_read() -> None:
    """A live read that waits, for Telegram or for the list of chats, does not keep the next connection waiting."""
    pool = await fresh()
    tg, asked = Telegram(), asyncio.Event()

    async def held(*_, **__):
        asked.set()
        await asyncio.sleep(300)
    tg.get_input_entity = held
    for listed in (True, False):
        port, col = asyncio.get_running_loop().create_future(), collect_with(pool, tg)
        if listed:
            col.listed.set()
        with patch.object(cfg, "internal_token", "t" * 32):
            served = asyncio.create_task(reading.serve_internal(col, ME, 1, 1, port))
            with owner.announced(await port, "t" * 32):
                read = asyncio.create_task(failure(owner.ask("/message", {"chat": OLENA, "msg_id": 7}, {"X-User-Id": "1", "X-Account-Id": "1"})))
                await (asyncio.wait_for(asked.wait(), 10) if listed else asyncio.sleep(0.5))
                assert not read.done(), read
                t = time.monotonic()
                served.cancel()
                await asyncio.gather(served, return_exceptions=True)
                assert time.monotonic() - t < 1.4, time.monotonic() - t   # run.py waits no longer, and "disconnect" comes after it
                read.cancel()
    await pool.close()


class Hearing(Telegram):
    """It turns voice into text. Of each message it says the next of self.said: the updates that come before the answer, the
    text of the answer ("": not yet), the updates after it."""

    def __init__(self, *said: tuple):
        super().__init__()
        self.said = list(said)

    async def update(self, tid: int, text: str, pending: bool = False) -> None:
        await self.raw(T.UpdateTranscribedAudio(peer=T.PeerChannel(500), msg_id=1, transcription_id=tid, text=text, pending=pending))

    async def __call__(self, request, *args, **kwargs):
        if collect.request_name(request) == collect.HEAR and self.said:
            for what in self.said[0][0]:
                await self.update(*what)
        return await super().__call__(request, *args, **kwargs)

    def messages_TranscribeAudioRequest(self, r):
        _, text, after = self.said.pop(0)

        async def later():
            for what in after:
                await self.update(*what)
        asyncio.ensure_future(later())
        return T.messages.TranscribedAudio(1000 + r.msg_id, text, pending=not text)


async def voices(pool, *ids: int) -> None:
    """Voice messages of a saved chat, their files on the disk already."""
    await pool.execute("INSERT INTO chats (id, title, kind, enabled, backfill_done) VALUES ($1, 'Team', 'supergroup', true, true) "
                       "ON CONFLICT (id) DO UPDATE SET enabled = true", TEAM)
    for i in ids:
        home.MEDIA.joinpath("acc_1", f"{i}.ogg").write_bytes(OGG)
        await pool.execute("INSERT INTO messages (chat_id, msg_id, date, media, media_kind, media_status, media_path) VALUES "
                           "($1, $2, $3, 'voice message', 'voice', 'stored', $4)", TEAM, i, NOW, f"{i}.ogg")


async def heard_by(pool, model: str, hours: int = 4) -> None:
    for key, value in (("stt_on", True), ("stt_model", model), ("stt_month_hours", hours)):
        await pool.execute("INSERT INTO user_settings (key, value) VALUES ($1, $2) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", key, json.dumps(value))


async def voice_by_telegram() -> None:
    """The words come from Telegram itself: at once, or in an update after the answer to the request, or before it."""
    pool = await fresh()
    tg = Hearing(([], " the price is 5 \n", []), ([], "", [(7, "of another one"), (1002, "delivery", True), (1002, "delivery on friday")]), ([(1003, "tomorrow")], "", []))
    col = collect_with(pool, tg)
    col.register()
    await tg.update(1001, "the owner reads it on the phone")   # nobody waits for it here
    await col.sync_dialogs()
    # what a service is paid for has a limit, and it is not this one's
    await pool.execute("INSERT INTO recognition_usage (month, kind, model, n, seconds, usd) VALUES ($1, 'voice', 'groq/whisper-large-v3', 9, 9000, 1)", recognizer.month())

    def queue(col) -> recognizer.Queue:
        return recognizer.Queue(pool, None, "voice", home.MEDIA / "acc_1", col.transcribe)

    async def step(q) -> float:
        return await q.step(await settings.values(pool))

    async def words(mid: int) -> str:
        return await pool.fetchval("SELECT recognized FROM messages WHERE msg_id = $1", mid)
    await voices(pool, 1)
    q = queue(col)
    assert await step(q) == 30 and q.waiting == 1 and not q.note and collect.HEAR not in tg.asked   # off until the owner turns it on
    await heard_by(pool, "telegram/premium", 1)
    for mid, text in ((1, "the price is 5"), (2, "delivery on friday"), (3, "tomorrow")):
        if mid > 1:
            await voices(pool, mid)
        if mid == 3:   # a chat that agents do not see is saved all the same, and its voice messages are the owner's order too
            await pool.execute("INSERT INTO chosen_only DEFAULT VALUES")
        assert await step(q) == 3 and await words(mid) == text, (q.note, await words(mid))
    await pool.execute("DELETE FROM chosen_only")
    assert tuple(await pool.fetchrow("SELECT n, seconds, usd FROM recognition_usage WHERE model = 'telegram/premium'")) == (3, 0, 0)
    scope.pools = store.Pools(pool)
    assert "recognized: delivery on friday" in await M.search_saved("friday")
    # what is no fault of the message: nothing is written about it, and it is asked for again
    await voices(pool, 4)
    for error, wait, note in ((errors.PremiumAccountRequiredError(None), 30, "Telegram Premium"), (errors.RpcCallFailError(None), 30, "does not answer"),
                              (ConnectionError("disconnected"), 30, "does not answer")):
        tg.fail, q = lambda name, _: error if name == collect.HEAR else None, queue(col)   # noqa: B023 - used at once
        assert await step(q) == wait and note in q.note, (error, q.note)
    tg.fail, q = lambda *_: None, queue(col)
    tg.said.append(([], "", [(1004, "half of it", True)]))
    with patch.object(reading, "HEARS", 0.1):
        assert await step(q) == 30 and "does not answer" in q.note
    assert not await pool.fetchval("SELECT count(*) FROM recognition WHERE msg_id = 4")
    tg.fail = lambda name, _: errors.BadRequestError(None, "MSG_VOICE_TOO_LONG") if name == collect.HEAR else None
    assert await step(queue(col)) == 3
    r = await pool.fetchrow("SELECT status, error, tries FROM recognition WHERE msg_id = 4")
    assert (r["status"], r["tries"]) == ("error", 1) and "MSG_VOICE_TOO_LONG" in r["error"], dict(r)
    # a program started again does not ask before the time either: neither after a short wait
    await voices(pool, 5)
    tg.asked.clear()
    tg.fail = lambda name, _: errors.FloodWaitError(None, 300) if name == collect.HEAR else None
    for _ in range(2):
        q = queue(col)
        assert 290 < await step(q) <= 301 and "does not answer" in q.note and tg.asked.count(collect.HEAR) == 1, (q.note, tg.asked)
    await pool.execute("DELETE FROM state WHERE key = 'hear:until'")
    # nor when the free ones of the week are used up. With no room on the disk to write that down the queue remembers it
    tg.fail, q = lambda name, _: errors.FloodWaitError(None, 86400) if name == collect.HEAR else None, queue(col)

    async def full(*_) -> None:
        raise asyncpg.CannotConnectNowError("database or disk is full")
    with patch.object(reading, "set_state", full):
        for _ in range(2):
            assert await step(q) == 30 and "wait until" in q.note and tg.asked.count(collect.HEAR) == 2, (q.note, tg.asked)
    assert await step(queue(col)) == 30 and await pool.fetchval("SELECT count(*) FROM state WHERE key = 'hear:until'")
    tg = Hearing(([], "at last", []))
    col = collect_with(pool, tg)
    await col.sync_dialogs()
    q = queue(col)
    assert await step(q) == 30 and "wait until" in q.note and collect.HEAR not in tg.asked, (q.note, tg.asked)
    # the owner has asked anew: neither the archive nor Telethon keeps it back
    await pool.execute("DELETE FROM state WHERE key = 'hear:until'")
    tg._flood_waited_requests[C.functions.messages.TranscribeAudioRequest.CONSTRUCTOR_ID] = time.time() + 80000
    assert await step(queue(col)) == 3 and await words(5) == "at last" and not tg._flood_waited_requests
    # closed to the agent a moment ago, and still a saved chat
    await voices(pool, 6)
    await pool.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", TEAM)
    tg.asked.clear()
    q = queue(col)
    assert await step(q) == 30 and q.waiting == 0

    async def raises(kind, call) -> None:
        try:
            await call
        except kind:
            return
        raise AssertionError(kind.__name__)
    await raises(recognizer.Later, col.transcribe(TEAM, 6))   # closed between the choice of the file and the request
    await raises(recognizer.Bad, col.transcribe(-1000000009999, 1))
    with patch.object(reading, "LIST", 0.05):   # where the chat is, is not known yet
        await raises(recognizer.Later, collect_with(pool, tg).transcribe(OLENA, 7))
    assert collect.HEAR not in tg.asked, tg.asked
    await pool.close()


async def voice_while_connected() -> None:
    """The copy of the program that is connected to Telegram does it."""
    pool = await fresh()
    tg = Hearing(([], "see you on monday", []))
    document = T.Document(id=9, access_hash=1, file_reference=b"", date=NOW, dc_id=2, size=2000, mime_type="audio/ogg", attributes=[T.DocumentAttributeAudio(12, voice=True)])
    tg.chats[TEAM].append(C.message(TEAM, 9, media=T.MessageMediaDocument(document=document, voice=True)))
    await voices(pool, 9)
    await pool.execute("UPDATE messages SET media_id = 9")
    await heard_by(pool, "telegram/premium")
    with patch.object(reading, "make_client", lambda session: tg), patch.object(reading, "SETTLE", 0):
        task = asyncio.create_task(reading.own(pool, lambda: True))
        async with asyncio.timeout(20):
            while not (text := await pool.fetchval("SELECT recognized FROM messages WHERE msg_id = 9")):
                await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert text == "see you on monday" and len(tg.wrote) == 1 and json.loads(await pool.fetchval("SELECT value FROM state WHERE key = 'recognizer'"))["voice"]
    await pool.close()


async def voice_by_key() -> None:
    """A service the owner pays: its key is tried, the sound goes there, what it costs is counted; a busy database ends nothing."""
    pool, got, real, everybody = await fresh(), [], httpx.AsyncClient, store.Pools.all
    busy = [1, 2]

    def answer(request: httpx.Request) -> httpx.Response:
        got.append((request.method, request.url.host, request.headers["Authorization"]))
        return httpx.Response(200, json={"text": "the price is 7"} if request.method == "POST" else {})

    async def all_of(self):
        if busy:
            busy.pop()
            raise asyncpg.CannotConnectNowError("database is locked")
        return await everybody(self)
    key = "gsk_" + "k" * 30
    await heard_by(pool, "groq/whisper-large-v3", 1)
    await pool.execute("INSERT INTO secrets (name, value, hint) VALUES ('groq', $1, 'kkkk')", key)
    await voices(pool, 1)
    with patch.object(recognizer.httpx, "AsyncClient", lambda **_: real(transport=httpx.MockTransport(answer))), patch.object(store.Pools, "all", all_of):
        task = asyncio.create_task(recognizer.run_recognizer(store.Pools(pool), 0.1))
        async with asyncio.timeout(10):
            while not await pool.fetchval("SELECT count(*) FROM recognition_usage") or await pool.fetchval("SELECT status FROM secrets") != "ok":
                await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert not busy and {("GET", "api.groq.com", f"Bearer {key}"), ("POST", "api.groq.com", f"Bearer {key}")} == set(got), got
    assert await pool.fetchval("SELECT recognized FROM messages") == "the price is 7"
    r = await pool.fetchrow("SELECT month, kind, n, seconds, usd FROM recognition_usage")
    assert tuple(r)[:4] == (str(recognizer.month()), "voice", 1, 12) and 0.0003 < r["usd"] < 0.0004, dict(r)
    await pool.execute("UPDATE recognition_usage SET seconds = 3600")
    await voices(pool, 2)
    q, n = recognizer.Queue(pool, None, "voice", home.MEDIA / "acc_1"), len(got)
    assert await q.step(await settings.values(pool)) == 60 and "monthly limit" in q.note and len(got) == n, q.note
    # another program holds the archive when the answer comes: what is paid for waits, and is not sent anew
    await pool.execute("UPDATE recognition_usage SET seconds = 0")
    await pool.change(lambda con: con.execute("PRAGMA busy_timeout = 50"))
    other = sqlite3.connect(home.DATABASE, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    async with real(transport=httpx.MockTransport(answer)) as http:
        q.http = http
        with patch.object(recognizer, "PAUSE_DB", 0.05):
            task = asyncio.create_task(q.step(await settings.values(pool)))
            async with asyncio.timeout(10):
                while "does not take" not in q.note:
                    await asyncio.sleep(0.05)
            await asyncio.sleep(0.5)
            other.execute("ROLLBACK")
            assert await asyncio.wait_for(task, 10) == 0.2 and len(got) == n + 1, got
    other.close()
    assert await pool.fetchval("SELECT recognized FROM messages WHERE msg_id = 2") == "the price is 7" and await pool.fetchval("SELECT n FROM recognition_usage") == 2
    await pool.close()


async def voice_command() -> None:
    """voice: the owner agrees to where the sound goes and types the key, which is shown nowhere and is gone when it is not needed."""
    pool, said, words = await fresh(), [], []
    good, bad, last = "gsk_" + "g" * 40, "gsk_" + "b" * 40, "sk_" + "0" * 48
    network, real = [True], httpx.AsyncClient

    def answer(request: httpx.Request) -> httpx.Response:
        if not network[0]:
            raise httpx.ConnectError("away")
        return httpx.Response(401 if bad in request.headers.get("Authorization", "") else 200, json={})

    async def typed(prompt, hidden=False):
        assert hidden == (" key (not shown" in prompt), prompt
        said.append(prompt)
        return words.pop(0)

    async def refused(source, hours=None) -> str:
        try:
            await voice(source, hours)
        except login.Stop as e:
            assert not words, words
            return str(e)
        raise AssertionError("done")

    async def now() -> tuple:
        c, keys = await settings.values(pool), await pool.fetch("SELECT name, value, hint, status FROM secrets")
        return c.stt_on, c.stt_model.split("/")[0], c.stt_month_hours, [tuple(r) for r in keys]

    def kept(key: str) -> list[str]:
        return [p.name for p in home.HOME.glob("reader.db*") if key.encode() in p.read_bytes()]
    voice = lambda source=None, hours=None: cli.cmd_voice(SimpleNamespace(source=source, hours=hours))   # noqa: E731
    untouched = await now()
    with patch("builtins.print", lambda *a, **_: said.append(" ".join(map(str, a)))), patch.object(login, "typed", typed), \
            patch.object(recognizer.httpx, "AsyncClient", lambda **_: real(transport=httpx.MockTransport(answer))):
        with patch.object(cli.sys, "stdin", SimpleNamespace(isatty=lambda: False)):
            for source in ("telegram", "groq"):
                assert "terminal" in await refused(source)
            await voice()   # to look is no harm, nor to turn it off
            assert "voice: off" in said[-1] and "tg-reader-mcp voice" in said[-1], said
            await voice("off")
        assert await now() == untouched and not await pool.fetchval("SELECT count(*) FROM audit")
        with patch.object(login, "person", lambda: True):
            assert "--hours" in await refused("telegram", 5) and "--hours" in await refused("off", 5) and "from 1 to 200" in await refused("groq", 500)
            for answers, why in ((["n"], "Nothing"), (["y", ""], "look like a key"), (["y", "gsk_"], "look like a key"),
                                 (["y", bad], "Groq: the key is not accepted")):
                words += answers
                assert why in await refused("groq") and await now() == untouched, (why, said)
            said.clear()
            await voices(pool, 1, 2)
            await pool.execute("INSERT INTO recognition (chat_id, msg_id, status, model, tries) VALUES ($1, 1, 'error', 'telegram/premium', 3), "
                               "($1, 2, 'done', 'telegram/premium', 1)", TEAM)
            words += ["y", good]
            await voice("groq", 2)
            # what the last source could not do is for this one to do
            assert [r["status"] for r in await pool.fetch("SELECT status FROM recognition")] == ["done"]
            assert await now() == (True, "groq", 2, [("groq", good, "gggg", "ok")]) and not words
            asked = next(s for s in said if "will leave this computer for Groq" in s)
            assert "0.11 $ an hour, up to 2 h a month, about 0.22 $" in asked and str(home.DATABASE) in asked, asked
            assert "on, Groq Whisper large v3; this month 0, 0 h of 2" in said[-2] and "serve" in said[-1], said
            words += ["y", ""]   # another limit needs no key anew
            await voice("groq", 3)
            assert (await now())[2:] == (3, [("groq", good, "gggg", "ok")])
            network[0] = False
            words += ["y", last]
            await voice("elevenlabs")
            assert await now() == (True, "elevenlabs", 3, [("elevenlabs", last, "0000", "")]) and any("no connection" in s for s in said), said
            assert not kept(good) and kept(last)
            await pool.execute("INSERT INTO state (key, value) VALUES ('hear:until', '9999999999'), "
                               "('recognizer', '{\"voice\": {\"waiting\": 0, \"note\": \"old\"}}')")
            said.clear()
            words.append("y")
            await voice("telegram")
            assert await now() == (True, "telegram", 3, []) and not kept(last) and not await pool.fetchval("SELECT count(*) FROM state WHERE key = 'hear:until'")
            assert "Google" in said[0] and said[-2] == "Recognition, voice: on, Telegram; this month 0", said
            said.clear()
            await cli.cmd_status(None)
            assert any("voice: on, Telegram" in s for s in said), said
            # somebody reads the archive just then: the old key goes when he is done
            network[0] = True
            words += ["y", good]
            await voice("openai")
            reader = sqlite3.connect(home.DATABASE, isolation_level=None)
            reader.execute("BEGIN")
            reader.execute("SELECT count(*) FROM secrets").fetchone()
            with patch.object(db, "BUSY_SEC", 0.1):
                await voice("off")
            assert await now() == (False, "openai", 3, []) and any("old key" in s for s in said) and kept(good), said
            reader.close()
    assert not any(key in s for key in (good, bad, last) for s in said), said
    told = [r["text"] for r in await pool.fetch("SELECT text FROM audit WHERE made_by = 'owner' ORDER BY id")]
    assert [t.split(": ", 1)[1] for t in told] == ["Groq Whisper large v3, up to 2 h a month", "Groq Whisper large v3, up to 3 h a month",
                                                   "ElevenLabs Scribe v3, up to 3 h a month", "Telegram", "OpenAI gpt-transcribe, up to 3 h a month", "off"], told
    await pool.close()
    assert not kept(good)


async def voice_needs_no_more() -> None:
    """Neither the library for photos, which this edition does not install, nor a proxy and certificates that httpx can use."""
    code = "import sys; sys.modules['anthropic'] = None; from reader.lite import home; home.load(); import reader.lite.reading, reader.recognizer as r; print(r.KINDS)"
    done = await asyncio.to_thread(subprocess.run, [sys.executable, "-c", code], cwd=HERE.parent.parent, capture_output=True, text=True)
    assert done.returncode == 0 and "('voice',)" in done.stdout, done.stderr
    for name, value in (("ALL_PROXY", "socks5://127.0.0.1:1"), ("ALL_PROXY", "foo://127.0.0.1:1"), ("ALL_PROXY", "http://[::1"),
                        ("SSL_CERT_FILE", "/gone.pem"), ("SSL_CERT_FILE", str(HERE))):
        with patch.dict(os.environ, {name: value}):
            await recognizer.web().aclose()


async def state_told() -> None:
    """What an answer says of the archive: just started, still reading the past, well, in trouble and well again."""
    pool = await fresh()
    scope.pools = store.Pools(pool)
    await pool.execute("INSERT INTO chats (id, title, kind, enabled) VALUES (5, 'Shop', 'group', true)")
    ask = lambda: M.search_saved("nothing")   # noqa: E731
    r = await M.list_chats()   # the first question of anybody
    assert "not been read yet" in r and "Nothing found" not in r, r
    await pool.execute("INSERT INTO dialogs (id, title, kind) VALUES (5, 'Shop', 'group')")
    assert "Shop" in await M.list_chats() and "Nothing found" in await M.list_chats("another")
    r = await ask()   # the program was started a second ago: "not heard from for over 10 min" would be of a server
    assert "no connection to Telegram yet" in r and "10 min" not in r, r
    await pool.execute("INSERT INTO state (key, value) VALUES ('heartbeat', ''), ('session', 'ok')")
    r = await ask()
    assert "closed or the computer asleep" in r and "history of 1 of 1" in r and "no connection" not in r, r
    await pool.execute("INSERT INTO state (key, value) VALUES ('caught_up', 'yes')")
    r = await ask()
    assert "closed or the computer asleep" not in r and "history of 1 of 1" in r, r
    await pool.execute("UPDATE chats SET backfill_done = true")
    assert "ATTENTION" not in await ask()
    # unknown is not nothing: no chat is saved, so nobody has looked who waits for an answer
    await pool.execute("UPDATE chats SET enabled = false")
    for chosen in ('["Work"]', "[]"):   # just now, in a folder or one by one: the program looks through the list first
        await pool.execute("UPDATE settings SET value = $1 WHERE key = 'folders'", chosen)
        if chosen == "[]":
            await pool.execute("INSERT INTO chat_rules (chat_id, mode) VALUES (5, 'include')")
        r = await ask()
        assert "none of the chosen chats is saved yet" in r and "tg-reader-mcp folders" not in r and "read_live" in r, r
    await pool.execute("DELETE FROM chat_rules")
    for r in (await ask(), await M.waiting_for_me(), await M.chat_rules()):
        assert "no chat is saved" in r and "tg-reader-mcp folders" in r and "read_live" in r, r
    await pool.execute("UPDATE state SET value = '' WHERE key = 'caught_up'")
    assert "no chat is saved" not in await ask()   # the folders chosen are not looked at yet
    await pool.execute("UPDATE state SET value = 'yes' WHERE key = 'caught_up'")
    await pool.execute("UPDATE chats SET enabled = true")
    # a chat that cannot be read, twice in a row: nobody but the program itself can take the alert of the server back
    col = collect_with(pool)
    col.peers, col.failing, col.failing_again = {5: None}, {5: "ChannelPrivateError"}, {5}
    await col.tell_unreadable(True)
    assert not await pool.fetchval("SELECT count(*) FROM state WHERE key LIKE 'alert:%' AND value <> ''")
    # the times of the answers are those of this computer
    assert home._zone() == cfg.tz and home._zone() != "" and __import__("tzlocal").get_localzone_name() == cfg.tz
    await pool.close()


async def history() -> None:
    """The last messages of every chat first, then the past of each without waiting for the next pass."""
    pool = await fresh()
    tg = Telegram()
    tg.chats[TEAM] = [C.message(TEAM, i, f"plan {i}", days=(2000 - i) / 100) for i in range(1, 2001)]
    tg.chats[SAFE] = [C.message(SAFE, i, f"code {i}", days=(1000 - i) / 100) for i in range(1, 1001)]
    col = collect_with(pool, tg)
    await reading.settings.load(pool)
    await col.beat()
    await pool.execute("UPDATE state SET value = '' WHERE key = 'rules_changed'")   # as poll_loop() does
    await col.sync_dialogs()
    await col.resolve_saved()
    assert await col.poll_chats() and col.caught_up
    n = {r["chat_id"]: r["n"] for r in await pool.fetch("SELECT chat_id, count(*) AS n FROM messages GROUP BY chat_id")}
    assert set(n) == {TEAM, SAFE} and n[TEAM] < 2000, n
    task = asyncio.create_task(col.pause(3600))
    async with asyncio.timeout(60):
        while await pool.fetchval("SELECT count(*) FROM chats WHERE NOT backfill_done AND enabled"):
            await asyncio.sleep(0.05)
    assert await pool.fetchval("SELECT count(*) FROM messages") == 3000
    # what an agent or a command has changed does not wait for the end of the pause
    await pool.execute("SELECT request_rules_refresh()")
    async with asyncio.timeout(10):
        await task
    await pool.close()


async def interruptions() -> None:
    """What the agent is told when the reading was not there for a while, and the program was."""
    pool = await fresh()
    tg = Telegram()
    col = collect_with(pool, tg)
    await reading.settings.load(pool)
    # Telegram does not give the list of chats: no chat is read, and that is not "all is read"
    assert await col.poll_chats() and not await pool.fetchval("SELECT value FROM state WHERE key = 'caught_up'")
    await col.beat()
    await col.sync_dialogs()
    await col.resolve_saved()
    assert await col.poll_chats() and await pool.fetchval("SELECT value FROM state WHERE key = 'caught_up'") == "yes"
    await pool.execute("UPDATE state SET value = '' WHERE key = 'rules_changed'")
    # the computer was asleep: the next pass begins at once, and until its end the agent knows
    pause = asyncio.create_task(col.pause(3600))
    await asyncio.sleep(1)
    assert not pause.done()
    await pool.execute("UPDATE state SET updated_at = updated_at - interval '8 hours' WHERE key = 'heartbeat'")
    await asyncio.wait_for(pause, reading.LOOK + 2)
    assert not await pool.fetchval("SELECT value FROM state WHERE key = 'caught_up'")
    assert col.to_reread, await pool.fetch("SELECT id, enabled, synced_msg_id FROM chats")
    assert await col.poll_chats(), (col.problems, col.failing)
    assert await pool.fetchval("SELECT value FROM state WHERE key = 'caught_up'") == "yes"
    await pool.close()


async def not_before_the_list() -> None:
    """The list of chats takes Telegram seconds, more of them at every start. A chat known since the last time is read without
    it; the rest waits, for a chat may have come there that is closed to the agent under its old number."""
    pool = await fresh()
    tg, given, refused = Telegram(), asyncio.Event(), []
    tg.chats[GROUP], tg.dialogs = [C.message(GROUP, 3, "the code of before")], [TEAM, SAFE, OLENA, GROUP, ME]
    tg.chats[ME] = [C.message(ME, 9, "a note to myself")]
    tg.entities[GROUP].migrated_to = T.InputChannel(utils.resolve_id(SAFE)[0], 1)
    await pool.execute("INSERT INTO closed_chats (chat_id, title) VALUES ($1, 'Group')", GROUP)

    async def slowly(col, was=reading.Collector.sync_dialogs):
        await given.wait()
        if refused:
            raise errors.RpcCallFailError(None)
        await was(col)

    async def by_name(peer, was=tg.get_input_entity):
        return C.peer(TEAM) if isinstance(peer, str) else await was(peer)

    def ask(path, **what):
        return asyncio.create_task(owner.ask(path, what, {"X-User-Id": "1", "X-Account-Id": "1"}))

    @contextlib.asynccontextmanager
    async def started():
        given.clear()
        with patch.object(reading, "make_client", lambda *_: tg), patch.object(reading, "SETTLE", 0), patch.object(cfg, "internal_token", "t" * 32), \
                patch.object(reading.Collector, "sync_dialogs", slowly), patch.object(tg, "get_input_entity", by_name):
            task = asyncio.create_task(reading.own(pool, lambda: True))
            try:
                async with asyncio.timeout(10):   # the others need not wait to be told where to ask
                    while not home.OWNER.exists():
                        await asyncio.sleep(0.05)
                yield
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async with started():   # nothing is known yet
        waiting = [ask("/history", chat=TEAM), ask("/history", chat="@team"), ask("/search", query="code"), ask("/public", what="chats", query="safe")]
        assert not (await asyncio.wait(waiting, timeout=2.5, return_when=asyncio.FIRST_COMPLETED))[0], waiting
        given.set()
        await asyncio.wait(waiting, timeout=10)
        # closed meanwhile together with the group it grew out of: 409, ask again
        assert {t.result().status_code for t in waiting} <= {200, 409}, [t.result().text for t in waiting]
        assert "the code of" not in "".join(t.result().text for t in waiting)
        r = await ask("/search", query="code")
        assert r.status_code == 200 and "the code of" not in r.text, r.text
        assert "plan number" in (await ask("/history", chat=TEAM)).text
    await pool.execute("DELETE FROM closed_chats WHERE chat_id = $1", GROUP)
    async with started():   # no closed chat can have got another number: there is nothing to wait for
        for path, what, text in (("/search", {"query": "plan"}, "plan number"), ("/history", {"chat": "@team"}, "plan number"),
                                 ("/history", {"chat": GROUP}, "the code of before"), ("/search", {"query": "code"}, "the code of before")):
            r = await asyncio.wait_for(ask(path, **what), 3)
            assert r.status_code == 200 and text in r.text and "of the safe" not in r.text, r.text
        # closed by its number, and nobody here knows what it was before
        await pool.execute("INSERT INTO closed_chats (chat_id, title) VALUES (-1000000000998, '')")
        waiting = [ask("/history", chat=GROUP), ask("/search", query="code")]
        assert not (await asyncio.wait(waiting, timeout=2.5, return_when=asyncio.FIRST_COMPLETED))[0], waiting
        for t in waiting:
            t.cancel()
    await pool.execute("DELETE FROM closed_chats WHERE chat_id = -1000000000998")
    await pool.execute("INSERT INTO closed_chats (chat_id, title) VALUES ($1, 'Group')", GROUP)
    async with started():
        for chat, text in ((TEAM, "plan number"), (OLENA, "private question"), (ME, "a note to myself")):
            r = await asyncio.wait_for(ask("/history", chat=chat), 3)
            assert text in r.text, r.text
        assert (await asyncio.wait_for(ask("/history", chat=SAFE), 3)).status_code == 403
        # a basic group too: it may have grown into a chat that the owner has closed by its number
        waiting = [ask("/history", chat=-1000000000999), ask("/history", chat="@team"), ask("/search", query="code"), ask("/history", chat=GROUP)]
        assert not (await asyncio.wait(waiting, timeout=2.5, return_when=asyncio.FIRST_COMPLETED))[0], waiting
        with patch.object(reading, "LIST", 0.2):   # Telegram does not give it at all
            r = await asyncio.wait_for(ask("/search", query="code"), 3)
            assert r.status_code == 400 and "list of chats" in r.text, r.text
        for t in waiting:
            t.cancel()
    refused.append(True)   # Telegram answers with an error: what is closed is not known for sure, and nobody waits in vain
    async with started():
        given.set()
        for what in ({"chat": "@team"}, {"chat": GROUP}, {"chat": -1000000000999}):
            r = await asyncio.wait_for(ask("/history", **what), 3)
            assert r.status_code == 400 and "list of chats" in r.text, r.text
        assert (await asyncio.wait_for(ask("/search", query="code"), 3)).status_code == 400
        assert "plan number" in (await asyncio.wait_for(ask("/history", chat=TEAM), 3)).text
        await pool.execute("DELETE FROM closed_chats")   # there is nothing to keep back
        assert "the code of" in (await asyncio.wait_for(ask("/search", query="code"), 3)).text
    await pool.close()


async def settings_changed() -> None:
    """A copy started before the first sign-in, or before settings.env was changed, goes on with what the file says now: an
    old one that takes the connection over would delete what the new settings keep."""
    pool = await fresh(session="")
    home.write(home.SETTINGS, "")
    seen, tg, before = [], Telegram(), (cfg.text_retention_days, cfg.backfill_days, cfg.tg_api_id, cfg.tg_api_hash)
    given = {k: v for k, v in os.environ.items() if k not in ("TG_API_ID", "TG_API_HASH", "BACKFILL_DAYS", "TEXT_RETENTION_DAYS", "MEDIA_MAX_MB")}
    with patch.object(reading, "make_client", lambda *_: seen.append((cfg.tg_api_id, cfg.tg_api_hash)) or tg), patch.object(reading, "SETTLE", 0), \
            patch.dict(os.environ, given | {"MEDIA_MAX_MB": "7"}, clear=True):
        home._from_here.discard("MEDIA_MAX_MB")
        home.load()
        task = asyncio.create_task(reading.own(pool, lambda: True))
        await asyncio.sleep(0.5)
        assert not seen
        home.remember(TG_API_ID="77", TG_API_HASH="f" * 32, TEXT_RETENTION_DAYS="900", BACKFILL_DAYS="500", MEDIA_MAX_MB="9")
        home.write(home.SESSION, "good")
        async with asyncio.timeout(10):
            while not await pool.fetchval("SELECT value FROM state WHERE key = 'caught_up'"):
                await asyncio.sleep(0.05)
        assert seen == [(77, "f" * 32)] and (cfg.text_retention_days, cfg.backfill_days) == (900, 500), (seen, cfg)
        assert cfg.media_max_mb == 7   # what a client gives in "env" is still first
        # a mistake in the file: with the last ones it goes on
        home.remember(BACKFILL_DAYS="many")
        home.write(home.SESSION, "good ")
        async with asyncio.timeout(10):
            while len(seen) < 2:
                await asyncio.sleep(0.05)
        assert cfg.backfill_days == 500
        # back to what they were
        home.write(home.SETTINGS, "")
        home.write(home.SESSION, "good")
        async with asyncio.timeout(10):
            while len(seen) < 3 or (cfg.text_retention_days, cfg.backfill_days) != before[:2]:   # taken once Telegram has answered
                await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    cfg.tg_api_id, cfg.tg_api_hash = before[2:]
    reading.settings.DEFAULTS["media_max_mb"] = cfg.media_max_mb = 20
    await pool.close()


async def begun_anew() -> None:
    """The folder is deleted while the program runs (Windows does not allow it) and somebody signs in again: the old copy
    holds a lock that nobody else sees, and must not connect beside the new one."""
    if os.name == "nt":
        return
    import shutil
    await (await fresh()).close()
    async with programs() as start:
        old = start()
        await old.hello()
        await old.until("plan number 5", "search_saved", query="plan")
        shutil.rmtree(home.HOME)
        home.make()
        await (await fresh()).close()
        new = start()
        await new.hello()
        await new.until("plan number 5", "search_saved", query="plan")
        assert await asyncio.to_thread(old.p.wait, 10) != 0
        await old._reading
        assert "deleted" in old.said(), old.said()
        assert connections() == [f"disconnect {old.p.pid}", f"connect {new.p.pid}"], connections()
        # only the lock was deleted, as something left behind: two owners again
        home.LOCK.unlink()
        second = start()
        await second.hello()
        await asyncio.sleep(8)
        assert "private question" in await second.tool("read_live", chat=str(OLENA)), second.said()
        log, n, m = connections(), new.p.pid, second.p.pid
        # the first of them lets go, and whichever of the two comes to the lock next is the only owner
        assert log[1:3] == [f"connect {n}", f"disconnect {n}"] and log[3:] in ([f"connect {m}"], [f"connect {n}"]), log


async def of_another_version() -> None:
    """The program was updated while windows of the client were open: the old copies end, and nobody waits for what they cannot do."""
    pool = await fresh()
    home.write(home.OWNER, json.dumps({"pid": 1, "port": 9, "token": "x"}))   # as the first version wrote it, and it runs on
    t = time.monotonic()
    try:
        await owner.ask("/read", {}, {})
        raise AssertionError("answered")
    except ValueError as e:
        assert "another version" in str(e) and "serve" in str(e) and time.monotonic() - t < 10, e
    owner.forget()
    async with programs() as start:
        first = start()
        await first.hello()
        await first.until("plan number 1", "search_saved", query="plan")
        second = start()
        await second.hello()
        await pool.script("PRAGMA user_version = 999")
        for p in (first, second):
            assert await asyncio.to_thread(p.p.wait, 20) == 1, p.said()
            await p._reading
            assert "newer version" in p.said(), p.said()
    await pool.close()
    home.DATABASE.unlink()


async def missed_while_closed() -> None:
    """Edited and deleted while the program was closed, for however short a time: found when it is started again."""
    await (await fresh()).close()
    async with programs() as start:
        p = start()
        await p.hello()
        await p.until("plan number 5", "search_saved", query="plan")
        await p.close()
    pool = await store.open_db(home.DATABASE)
    tg = Telegram()
    tg.chats[TEAM] = [C.message(TEAM, 1, "plan changed", days=0.01, edited=NOW), *tg.chats[TEAM][2:]]
    task = None
    with patch.object(reading, "make_client", lambda session: tg), patch.object(reading, "SETTLE", 0):
        task = asyncio.create_task(reading.own(pool, lambda: True))
        async with asyncio.timeout(20):
            while (await pool.fetchrow("SELECT text FROM messages WHERE chat_id = $1 AND msg_id = 1", TEAM))["text"] != "plan changed" \
                    or not await pool.fetchval("SELECT deleted FROM messages WHERE chat_id = $1 AND msg_id = 2", TEAM):
                await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert not home.OWNER.exists()
    await pool.close()


async def files_swept() -> None:
    """A file that was open when its message was deleted goes later; one just being downloaded stays."""
    folder = home.MEDIA / "acc_1" / "5"
    folder.mkdir(parents=True, exist_ok=True)
    for name, age in (("kept.csv", 9000), ("left.csv", 9000), ("new.part", 10)):
        (folder / name).write_text("x")
        os.utime(folder / name, (time.time() - age,) * 2)
    reading.sweep(home.MEDIA / "acc_1", {"5/kept.csv"})
    assert sorted(p.name for p in folder.iterdir()) == ["kept.csv", "new.part"]
    if os.name == "nt":
        from reader.collect import remove
        with (folder / "kept.csv").open("rb"):
            remove(folder / "kept.csv")   # no error
        assert (folder / "kept.csv").exists()
        remove(folder / "kept.csv")
        assert not (folder / "kept.csv").exists()


async def files_of_the_program() -> None:
    home.write(home.SETTINGS, "# mine\nREAD_FOLDERS=\nTG_API_ID = 5\n\nBAD LINE\n")
    home.remember(TG_API_ID="6", MCP_TOKEN="t=1")
    assert home.settings() == {"READ_FOLDERS": "", "TG_API_ID": "6", "MCP_TOKEN": "t=1"}
    assert home.read(home.SETTINGS).startswith("# mine\n") and "BAD LINE" in home.read(home.SETTINGS)
    try:
        home.remember(X="1\nTG_READER=2")
        raise AssertionError("two settings in one value")
    except ValueError:
        pass
    assert not [p for p in home.HOME.iterdir() if p.name.startswith("settings.env.")]
    if os.name != "nt":   # also in a folder that the person has made, or brought from a copy
        old = os.umask(0o022)
        (home.HOME / "reader.db-wal").write_text("")
        home.SETTINGS.chmod(0o644)
        home.MEDIA.chmod(0o755)
        home.OUTBOX.chmod(0o755)
        home.make()
        (home.HOME / "new").write_text("")
        assert not {p.name: oct(p.stat().st_mode) for p in home.HOME.iterdir() if p.stat().st_mode & 0o077}
        os.umask(old)
    home.write(home.SETTINGS, 'BACKFILL_DAYS=30   # a month\nTZ_NAME="Europe/Kyiv" # home\nAGENT_LANG=\'uk\'\nREAD_FOLDERS="Work #1"\nX=a#b\nY="\nZ= # nothing\n')
    assert home.settings() == {"BACKFILL_DAYS": "30", "TZ_NAME": "Europe/Kyiv", "AGENT_LANG": "uk", "READ_FOLDERS": "Work #1", "X": "a#b", "Y": '"', "Z": ""}
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            cli.parser().parse_args(["--version"])
        except SystemExit as e:
            assert not e.code, e.code
    said = out.getvalue().splitlines()
    assert said[0].startswith("tg-reader-mcp ") and said[1].startswith("Copyright (c) 2026 Yevhenii Starychenko"), said
    assert "AGPL-3.0" in said[2] and said[3].startswith("https://github.com/starychenko/"), said   # NOTICE: a fork keeps them
    text = cli.snippets(r"C:\Program Files\x\tg-reader-mcp.exe")
    assert re.search(r"""-- ["']C:\\Program Files""", text) and r'"C:\\Program Files\\x\\tg-reader-mcp.exe"' in text
    assert '"args": [\n        "-m"' in cli.snippets("py", "-m", "x") and 'args = ["-m", "x"]' in cli.snippets("py", "-m", "x")
    assert "copilot" in text and '"tools": [\n        "*"' in text
    assert "TG_READER_HOME" in text   # started by a client, it would look in the usual folder
    # Git Bash takes the backslashes out of a path without quotes, and a shell of Windows may take "--" away: then -e would eat the command
    line = next(x for x in cli.snippets(r"C:\x\tg-reader-mcp.exe").splitlines() if x.startswith("claude mcp add"))
    assert os.name != "nt" or line.endswith(r' -- "C:\x\tg-reader-mcp.exe"'), line
    assert re.search(r" -e TG_READER_HOME=\S+ --scope user telegram-[a-z0-9-]+ -- ", line), line
    # a second account beside the first one, in the same settings of a client
    names = set()
    for folder in (None, "/home/me/work", "/home/me/Моя тека", "/home/me/друга"):
        with patch.dict(os.environ, {"TG_READER_HOME": folder} if folder else {}), patch.object(home, "HOME", Path(folder or "/home/me/.tg-reader")):
            if not folder:
                del os.environ["TG_READER_HOME"]
            text = cli.snippets("/x/tg-reader-mcp")
            name = re.search(r"--scope user (\S+) --", text)[1]
            assert f'"{name}": {{' in text and f"[mcp_servers.{name}]" in text and re.fullmatch("[a-z0-9-]+", name), text
            names.add(name)
    assert len(names) == 4 and {"telegram", "telegram-work"} < names, names


def client(folder: str, kind: str, before: str | None, extra: dict | None = None):
    """A client with these settings, alone in a folder of its own."""
    # resolved: the temporary folder is behind a link on a Mac and has a short name on GitHub's Windows
    path = Path(tempfile.mkdtemp(dir=home.HOME, prefix=folder)).resolve() / ("config.toml" if kind == "toml" else "config.json")
    if before is not None:
        path.write_bytes(before.encode())
    return clients.Client("Some client", path, kind, extra or {})


async def clients_changed() -> None:
    """Their files hold other servers, with keys, and what the owner wrote by hand: only our entry changes, and a file where that is not
    certain stays byte for byte."""
    name, server = clients.entry("/new/tg-reader-mcp", "x")
    here = {"TG_READER_HOME": str(home.HOME)}
    assert name.startswith("telegram-") and server == {"command": "/new/tg-reader-mcp", "args": ["x"], "env": here}
    # a folder of the same name is given to another server; one of ours keeps the archive of another account
    others = {"theme": "тема", "mcpServers": {"files": {"command": "npx", "args": ["files", "/git/tg-reader-mcp", "C:\\git\\tg-reader-mcp"], "env": {"KEY": "k"}},
                                              "work": {"command": "/old/tg-reader-mcp", "env": {"TG_READER_HOME": "/another"}}}, "last": 1.5}
    toml = '# mine\nmodel = "gpt"  # keep\n\n[mcp_servers.files]\ncommand = "x"\n\n[mcp_servers.files.env]\nA = "тема"\n\n# about a\n[profiles.a]\nb = 1\n'
    pretty = json.dumps(others, indent="\t", ensure_ascii=False)
    extra = {"type": "stdio"}
    for kind, before in (("json", None), ("json", ""), ("json", "{}"), ("json", pretty), ("json", pretty + "\n"), ("json", "\ufeff" + pretty.replace("\n", "\r\n")),
                         ("json", json.dumps(others)), ("toml", None), ("toml", ""), ("toml", toml), ("toml", "\ufeff" + toml.replace("\n", "\r\n")), ("toml", 'a = 1')):
        c = client("put", kind, before, extra)
        key, parse = clients._KEY[kind], tomllib.loads if kind == "toml" else json.loads
        old = parse((before or "").removeprefix("\ufeff") or ("{}" if kind == "json" else ""))
        assert clients.put(c, name, extra | server) and not clients.put(c, name, extra | server), before
        text = c.path.read_bytes().decode()
        assert parse(text.removeprefix("\ufeff")) == {**old, key: {**old.get(key, {}), name: extra | server}}, text
        assert not before or (text[0] == "\ufeff", "\r\n" in text, "тема" in text) == (before[0] == "\ufeff", "\r\n" in before, bool(old.get(key))), text
        assert "\r\n" not in text or "\n" not in text.replace("\r\n", ""), text
        assert before not in (pretty, pretty + "\n") or text.startswith('{\n\t"theme"') and text.endswith("\n") == before.endswith("\n"), text
        assert kind != "toml" or text.removeprefix("\ufeff").startswith((before or "").removeprefix("\ufeff")), text
        assert [p.name for p in c.path.parent.iterdir()] == [c.path.name], "the old one has keys in it and does not stay"
        clients.put(c, name, None)
        text = c.path.read_bytes().decode().removeprefix("\ufeff")
        assert {k: v for k, v in parse(text).items() if v or k != key} == old and not clients.names(text, kind), text
        assert not before or kind != "toml" or text.rstrip() == before.removeprefix("\ufeff").rstrip(), text
    # our name in the arguments: what runs it here, and what only has to do with it, on another computer or in a folder of that name
    for cmd in ("uvx", "C:\\uv\\UVX.exe", "/usr/bin/uv", "pipx", "py", "/usr/bin/python3.13", "pythonw.exe"):
        assert clients.ours({"command": cmd, "args": ["--from", "x", "tg-reader-mcp"], "env": here}), cmd
    for cmd, *args in (("ssh", "nas"), ("wsl.exe", "-e"), ("docker", "run", "-i"), ("npx", "files"), ("env", "TG_READER_HOME=/another"), ("/x/pytest", "-m"), (5, "x"), (None, "x")):
        assert not clients.ours({"command": cmd, "args": [*args, "tg-reader-mcp"], "env": here}), cmd
    # ours, made by hand long ago under another name: the program changes, what the owner has set beside it does not
    mine = {"type": "stdio", "command": "C:\\old\\TG-reader-mcp.EXE", "env": here | {"MEDIA_MAX_MB": "5"}, "timeout": 5, "disabled": True}
    for was in (mine, mine | {"command": "uvx", "args": ["--from", "git+https://example.com/x", "tg-reader-mcp"]}, mine | {"command": "py", "args": ["-m", "reader.lite"]}):
        c = client("ours", "json", json.dumps({"mcpServers": {"tg": was, "work": others["mcpServers"]["work"]}}))
        assert clients.put(c, name, extra | server)
        assert json.loads(c.path.read_bytes())["mcpServers"] == {"tg": was | {"command": server["command"], "args": ["x"]}, "work": others["mcpServers"]["work"]}
    old = toml.replace("# about a\n", f'[mcp_servers.tg]  # by hand\nargs = ["y"]\ncommand = "/old/tg-reader-mcp"\nenv = {{ TG_READER_HOME = {json.dumps(str(home.HOME))} }}\n'
                       'enabled = false\n\n[mcp_servers.tg.tools.sql]\napproval_mode = "ask"\n\n# about a\n')
    c = client("ours", "toml", old)
    assert clients.put(c, name, server)
    text = c.path.read_text(encoding="utf-8")
    want = tomllib.loads(old)
    want["mcp_servers"]["tg"] |= {"command": server["command"], "args": ["x"]}
    assert tomllib.loads(text) == want and "[mcp_servers.tg]  # by hand" in text and "# about a\n[profiles.a]" in text, text
    assert clients.put(c, name, None) and c.path.read_text(encoding="utf-8") == toml
    # not for us to change
    taken = {"mcpServers": {name: {"type": "http", "url": "https://example.com/mcp"}}}
    for kind, before in (("json", '{\n  // mine\n  "a": 1\n}'), ("json", '{"mcpServers": {}'), ("json", "[]"), ("json", '{"mcpServers": []}'), ("json", '{"a": 1, "a": 2}'),
                         ("json", '{"a": "\\ud83d"}'), ("json", '{"a": 1e999}'), ("json", json.dumps(taken)), ("toml", 'mcp_servers = { x = { command = "y" } }'), ("toml", "a = "),
                         ("toml", f'[mcp_servers.{name}]\ncommand = "x"\n'), ("toml", old.replace('args = ["y"]', 'args = [\n  "y",\n]'))):
        c = client("left", kind, before)
        try:
            clients.put(c, name, server)
            raise AssertionError(before)
        except clients.Unfit as e:
            assert (name in str(e)) == (before == json.dumps(taken) or f"[mcp_servers.{name}]" in before), e
        assert c.path.read_bytes() == before.encode() and len(list(c.path.parent.iterdir())) == 1, before
    c = client("left", "json", "")
    c.path.write_bytes("{}".encode("utf-16"))
    assert "UTF-8" in await failure(asyncio.to_thread(clients.put, c, name, server)) and c.path.read_bytes() == "{}".encode("utf-16")
    c = client("left", "json", "{}")
    c.path.chmod(0o400)   # by its owner, or by a program that makes the settings: os.replace() would not ask, but for Windows
    assert "read-only" in await failure(asyncio.to_thread(clients.put, c, name, server)) and c.path.read_text() == "{}" and len(list(c.path.parent.iterdir())) == 1
    c.path.chmod(0o600)
    # the client writes the file while we do: its change is not lost
    write, c = home.write, client("busy", "json", '{"a": 1}')

    def meanwhile(path, text) -> None:
        write(path, text)
        if path == clients.backup(c.path) and '"a": 1' in text:
            c.path.write_text('{"a": 2}')
    with patch.object(home, "write", meanwhile):
        assert clients.put(c, name, server) and json.loads(c.path.read_bytes()) == {"a": 2, "mcpServers": {name: server}}

    # and holds it, so nothing can be written: it is as it was, and no copy of the keys in it is left
    before, replace = c.path.read_bytes(), os.replace

    def held(old, new) -> None:
        if Path(new) == c.path:
            raise PermissionError(13, "held")
        replace(old, new)
    with patch.object(home.os, "replace", held), patch.object(home.time, "sleep", lambda _: None):
        assert "held" in await failure(asyncio.to_thread(clients.put, c, name, None))
    assert c.path.read_bytes() == before and [p.name for p in c.path.parent.iterdir()] == [c.path.name], list(c.path.parent.iterdir())

    def full(old, new) -> None:   # any other refusal leaves nothing behind as well
        raise OSError(28, "no space")
    with patch.object(home.os, "replace", full):
        assert "no space" in await failure(asyncio.to_thread(clients.put, c, name, None)) and len(list(c.path.parent.iterdir())) == 1

    def spoiled(path, text) -> None:   # by another program at the same moment: now the old one is needed
        write(path, "{" if path == c.path else text)
    with patch.object(home, "write", spoiled):
        assert "another program" in await failure(asyncio.to_thread(clients.put, c, name, None))
    assert clients.backup(c.path).read_bytes() == before and (os.name == "nt" or clients.backup(c.path).stat().st_mode & 0o777 == 0o600)
    if os.name != "nt":   # a link into a folder of settings that is kept in Git, for one
        c = client("link", "json", '{"a": 1}')
        link = c.path.with_name("link.json")
        link.symlink_to(c.path)
        assert clients.put(clients.Client("x", link, "json"), name, server) and link.is_symlink() and name in c.path.read_text()


async def claude_code_changed() -> None:
    """Its file is changed only by its own command; what has come of it is read from the file."""
    name, server = clients.entry("/new/tg-reader-mcp", "x")
    here, calls, works = server["env"], [], True

    def run(call, **_):
        calls.append(call)
        (_, _, what, *rest), data = call, json.loads(c.path.read_text() or "{}")
        there = data.setdefault("mcpServers", {})
        if what == "remove":
            assert there.pop(rest[-1])
        elif works:
            at = rest.index("--")
            assert rest[at - 3:at - 1] == ["--scope", "user"] and rest[at - 1] not in there, call
            there[rest[at - 1]] = {"type": "stdio", "command": rest[at + 1], "args": rest[at + 2:], "env": dict(x.split("=", 1) for x in rest[1:at - 3:2])}
        c.path.write_text(json.dumps(data))
    with patch.object(clients.subprocess, "run", run), patch.object(home, "program", lambda name: f"/bin/{name}"):
        c = client("claude", "claude", '{"projects": {}}')
        assert clients.put(c, name, server) and not clients.put(c, name, server)
        assert calls == [["/bin/claude", "mcp", "add", "-e", f"TG_READER_HOME={home.HOME}", "--scope", "user", name, "--", "/new/tg-reader-mcp", "x"]], calls
        assert clients.put(c, name, None) and len(calls) == 2 and json.loads(c.path.read_text()) == {"projects": {}, "mcpServers": {}}
        # "add" refuses a name that is there: the old entry goes first, and what the owner has set in it for the program stays
        c = client("claude", "claude", json.dumps({"mcpServers": {"tg": {"command": "/old/tg-reader-mcp", "env": here | {"MEDIA_MAX_MB": "5"}}}}))
        assert clients.put(c, name, server)
        assert json.loads(c.path.read_text())["mcpServers"] == {"tg": {"type": "stdio", "command": "/new/tg-reader-mcp", "args": ["x"], "env": here | {"MEDIA_MAX_MB": "5"}}}
        calls.clear()
        c = client("claude", "claude", '{"last": "cut in the middle of an emoji \\ud83d"}')   # it is not written by us, so that is no trouble
        assert clients.put(c, name, server) and clients.names(clients.read(c.path), "claude") == [name]
        calls.clear()
        c = client("claude", "claude", json.dumps({"mcpServers": {name: {"command": "another"}}}))
        assert name in await failure(asyncio.to_thread(clients.put, c, name, server)) and not calls
        works, c = False, client("claude", "claude", None)
        c.path.write_text("")
        assert "has not done it" in await failure(asyncio.to_thread(clients.put, c, name, server))
        # installed by npm on Windows it is a file for cmd.exe, which ends a command at & if that is not in quotes
        calls.clear()
        with patch.object(clients.subprocess, "run", lambda call, **_: calls.append(call)), patch.object(home, "program", lambda name: f"C:\\npm\\{name}.CMD"):
            await failure(asyncio.to_thread(clients.put, c, "tg", {"command": "C:\\R&D\\tg-reader-mcp.exe", "args": []}))
        assert calls == ['"C:\\npm\\claude.CMD" "mcp" "add" "--scope" "user" "tg" "--" "C:\\R&D\\tg-reader-mcp.exe"'], calls


@contextlib.contextmanager
def computer(*folders: str):
    """Another home folder, with these in it, and a PATH of its own."""
    at = Path(tempfile.mkdtemp(dir=home.HOME, prefix="pc"))
    for folder in ("bin", *folders):
        (at / folder).mkdir(parents=True)
    given = {"HOME": str(at), "USERPROFILE": str(at), "LOCALAPPDATA": str(at / "Local"), "APPDATA": str(at / "Roaming"), "PATH": str(at / "bin")}
    with patch.dict(os.environ, given):
        for k in ("XDG_CONFIG_HOME", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
            os.environ.pop(k, None)
        yield at


def make_program(folder: Path, name: str) -> Path:
    path = folder / (name + ".cmd" * (os.name == "nt"))
    path.write_text("exit 1")
    path.chmod(0o755)
    return path


async def clients_found() -> None:
    desktop = {"nt": "Roaming/Claude", "posix": "Library/Application Support/Claude" if sys.platform == "darwin" else ".config/Claude"}[os.name]
    with computer():
        assert clients.found() == []
    with computer(".cursor", ".codex", desktop) as pc:
        claude = make_program(pc / "bin", "claude")
        assert [(c.title, c.path, c.kind) for c in clients.found()] == [
            ("Claude Code", pc / ".claude.json", "claude"), ("Claude Desktop", pc / desktop / "claude_desktop_config.json", "json"),
            ("Cursor", pc / ".cursor/mcp.json", "json"), ("Codex", pc / ".codex/config.toml", "toml")], clients.found()
        with patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(pc / "a"), "CODEX_HOME": str(pc / "bin")}):
            assert [c.path for c in clients.found() if c.title in ("Claude Code", "Codex")] == [pc / "a" / ".claude.json", pc / "bin" / "config.toml"]
        # a program of that name in the folder where setup is run is somebody else's, however PATH leads there
        foreign = pc / "cloned"
        foreign.mkdir()
        make_program(foreign, "claude")
        make_program(foreign, "uv")
        was = os.getcwd()
        os.chdir(foreign)
        try:
            for first in ("", ".", "../cloned"):
                with patch.dict(os.environ, {"PATH": os.pathsep.join([first, str(pc / "bin"), first])}):
                    assert Path(home.program("claude")).samefile(claude) and home.program("uv") is None, first
        finally:
            os.chdir(was)
    if os.name == "nt":   # the folder has moved twice, and the old ones stay with a note in them
        new, store_, old = "Local/Claude-Data/claude_x", "Local/Packages/Claude_x/LocalCache/Roaming/Claude", "Roaming/Claude"
        with computer(new, store_, old) as pc:
            assert clients._desktop().parent == pc / new
            (pc / new / ".user-data-left.x").write_text("")
            assert clients._desktop().parent == pc / store_
            (pc / old / "claude_desktop_config.json").write_text("{}")
            assert clients._desktop().parent == pc / old


async def setup_command() -> None:
    """All of it with one command: installed if uvx runs it, signed in, and every client asked about."""
    said, asked, ran, answers, apart = [], [], [], [], False

    async def typed(prompt, hidden=False):
        asked.append(prompt)
        return answers.pop(0)

    async def run(*given: str, **args) -> str:
        said.clear()
        asked.clear()
        ran.clear()
        answers[:] = given
        with patch("builtins.print", lambda *a, **_: said.append(" ".join(map(str, a)))), patch.object(login, "typed", typed), \
                patch.object(login, "person", lambda: True), patch.object(login, "drop_typed", lambda: None), patch.object(cli, "_apart", lambda: apart), \
                patch.object(cli, "command", lambda: ["/new/tg-reader-mcp"]):
            await cli.cmd_setup(SimpleNamespace(phone=False, remove=False, **args) if "remove" not in args else SimpleNamespace(phone=False, **args))
        assert not answers, (answers, said)
        return "\n".join(said)

    async def stopped(*given: str, **args) -> str:
        try:
            await run(*given, **args)
        except login.Stop as e:
            return str(e)
        raise AssertionError(said)
    pool = await fresh(session="")
    # an agent that runs it has no terminal, and a terminal inside an application of the Store sees other files
    try:
        await cli.cmd_setup(SimpleNamespace(phone=False, remove=False))
        raise AssertionError("without a person")
    except login.Stop as e:
        assert "tg-reader-mcp setup yourself" in str(e), e
    apart = True
    assert "ordinary terminal" in await stopped()
    apart = False
    # what is written into AppData is somewhere else in fact: the only sign of it
    with computer("Roaming", "Packages/x") as pc:
        real, at = os.path.realpath, str(pc / "Roaming")
        assert not cli._apart()
        with patch.object(cli.os.path, "realpath", lambda p: str(pc / "Packages/x" / Path(p).name) if Path(p).parent == Path(at) else real(p)):
            assert cli._apart()
        assert not list((pc / "Roaming").iterdir())
    # by uvx: the very source it runs from is installed, and the installed one goes on with the same arguments
    source, code = "git+https://example.com/x@0123abc", 0

    def subprocess_run(call, **_):
        ran.append(call)
        return SimpleNamespace(returncode=code, stdout=str(Path("/tools")).encode() + b"\n")

    def handed(call):
        ran.append(call)
        return 7
    with patch.object(home, "UVX", True), patch.object(home, "source", lambda: source), patch.object(cli.subprocess, "run", subprocess_run), \
            patch.object(cli.subprocess, "call", handed), patch.object(sys, "argv", ["x", "setup", "--phone", "--lang", "en"]), \
            patch.dict(os.environ, {"UV": "/bin/uv"}):
        assert "Nothing is changed" in await stopped("n") and not ran and f"uv tool install {source}" in said[0], said
        try:
            await run("y")
            raise AssertionError("went on")
        except SystemExit as e:
            assert e.code == 7
        assert ran == [["/bin/uv", "tool", "install", source], ["/bin/uv", "tool", "dir", "--bin"],
                       [str(Path("/tools") / ("tg-reader-mcp" + ".exe" * (os.name == "nt"))), "setup", "--phone", "--lang", "en"]], ran
        code = 2
        assert f"uv tool install {source}" in await stopped("y") and len(ran) == 1, ran   # and nothing is handed over
    # the sign-in fails: said in words, and no client is touched
    with computer(".cursor") as pc:
        async def failed(phone):
            raise RuntimeError("0123456789abcdef")
        with patch.object(login, "login", failed):
            r = await stopped()
            assert "RuntimeError" in r and "0123" not in r and not (pc / ".cursor/mcp.json").exists(), r
        # it goes well: then the clients, one by one
        phones = []

        async def signs_in(phone):
            phones.append(phone)
            await pool.execute("INSERT INTO state (key, value) VALUES ('me', $1)", '{"id": 111, "name": "Olena"}')
            home.write(home.SESSION, "good")
        (pc / ".codex").mkdir()
        with patch.object(login, "login", signs_in), patch.object(cli, "_uv_command", lambda: pc / "bin" / "tg-reader-mcp"), patch.dict(os.environ, {"PATH": "/x"}):
            # which chats agents see is asked before any client can start the server, until it is answered
            await pool.execute("""INSERT INTO state (key, value) VALUES ('folders', '["Friends", "Work"]')""")
            assert "2. Work" in await failure(run()) + "\n".join(said) and "Which chats" in "\n".join(said) and len(asked) == 1, (said, asked)
            await pool.execute("DELETE FROM state WHERE key = 'me'")
            phones.clear()
            r = await run("", "n", "")
            assert phones == [False] and asked.pop(0).startswith("Numbers") and "Agents see" not in r, (r, asked)
            assert not await pool.fetchval("SELECT 1 FROM chosen_only"), "Enter: all the chats"
            assert len(asked) == 2 and r.count("left as it was") == 2, r
            assert not (pc / ".cursor/mcp.json").exists() and not (pc / ".codex/config.toml").exists() and "Restart" not in r
            assert "uv tool update-shell" in r, r
            os.environ["PATH"] += os.pathsep + str(pc / "bin")
            r = await run("y", "n")
            assert phones == [False] and "Signed in to Telegram as Olena" in r and "Cursor: connected." in r and "Restart" in r and "update-shell" not in r, r
        name, server = clients.entry("/new/tg-reader-mcp")
        assert json.loads((pc / ".cursor/mcp.json").read_text()) == {"mcpServers": {name: {"type": "stdio", **server}}} and not (pc / ".codex/config.toml").exists()
        assert str(pc / ".cursor/mcp.json") in r and "/new/tg-reader-mcp" in r   # he sees where and what before he answers
        r = await run("y")
        assert "Cursor: connected already" in r and tomllib.loads((pc / ".codex/config.toml").read_text())["mcp_servers"] == {name: server | clients.WAITS}, r
        assert "connected already" in await run() and not asked
        # what may not be changed is given as text
        (pc / ".cursor/mcp.json").write_text("{ // mine\n}")
        r = await run()
        assert "comment" in r and "claude mcp add" in r and str(pc / ".cursor/mcp.json") in r and (pc / ".cursor/mcp.json").read_text() == "{ // mine\n}", r
        # our name is of another server there: pasted by hand under it, the lines would take its place
        (pc / ".cursor/mcp.json").write_text(json.dumps({"mcpServers": {name: {"command": "other"}}}))
        r = await run()
        assert f'another server is called "{name}"' in r and f'"{name}-reader": ' in r and f"[mcp_servers.{name}-reader]" in r and f'"{name}": ' not in r, r
        (pc / ".cursor/mcp.json").write_text("{ // mine\n}")
        # and out again: what stays is named
        r = await run("n", remove=True)
        assert "comment" in r and name in (pc / ".codex/config.toml").read_text() and "Devices" in r and "uv tool uninstall" in r and str(home.HOME) in r, r
        await run("y", remove=True)
        assert (pc / ".codex/config.toml").read_text().strip() == ""
        assert "none of the AI clients" in await run(remove=True) or "comment" in said[0], said
    with computer():
        r = await run()
        assert "No AI client" in r and "claude mcp add" in r, r
    # folders are named instead: right after the sign-in there is no chat to show him yet; later he looks at them and says yes, as for choose
    for known in (False, True):
        await pool.execute("DELETE FROM state WHERE key = 'sight:asked'")
        await pool.execute("DELETE FROM chosen_folders")
        await pool.execute("DELETE FROM chosen_only")
        if known:
            await pool.execute("INSERT INTO dialogs (id, title, kind, folders) VALUES (-5, 'Team', 'group', '[\"Work\"]')")
        with computer():
            if known:
                assert "Nothing is changed" in await stopped("2", "n") and not await pool.fetchval("SELECT 1 FROM chosen_only UNION ALL SELECT 1 FROM chosen_folders"), said
            r = await run("2", *["y"] * known)
            assert ("Team" in r) == known == ("chats: 1" in r) and "Agents see only" in r and "No AI client" in r, r
            assert known or "Agents see only the chats of: Work." in r, r   # which ones were opened, he has to see at once
            assert [x["name"] for x in await pool.fetch("SELECT name FROM chosen_folders")] == ["Work"] and await pool.fetchval("SELECT 1 FROM chosen_only")
            assert "Agents see only" in await run() and not asked
    # signed out by Telegram: again
    await pool.execute("INSERT INTO state (key, value) VALUES ('session', 'revoked')")
    with computer(), patch.object(login, "login", signs_in):
        await failure(run())
        assert len(phones) == 2
    await pool.close()


async def called_by_uvx() -> None:
    """Run out of the cache of uv the program names the command that works there, and gives no client a path into it."""
    git = {"url": "https://example.com/x", "vcs_info": {"vcs": "git", "commit_id": "0123abc", "requested_revision": "main"}}
    for told, source in ((git, "git+https://example.com/x@0123abc"), ({"url": "https://example.com/main.zip", "archive_info": {}}, "https://example.com/main.zip"),
                         ({"url": "file:///C:/a%20b", "dir_info": {}}, "file:///C:/a%20b"), (None, "tg-reader-mcp")):
        dist = SimpleNamespace(read_text=lambda _name, told=told: told and json.dumps(told))
        with patch.object(home, "distribution", lambda _name, dist=dist: dist):
            assert home.source() == source and home._called() == ["tg-reader-mcp"]
            with patch.object(home, "UVX", True):
                called = home._called()
                assert called == ["uvx", *(["--from", source] if told else []), "tg-reader-mcp"], called
                with patch.object(home, "CALL", called), patch.object(sys, "argv", ["/cache/archive-v0/x/bin/tg-reader-mcp"]), computer() as pc:
                    assert cli.command() == called
                    uvx = make_program(pc / "bin", "uvx")
                    assert Path(cli.command()[0]).samefile(uvx) and cli.command()[1:] == called[1:]
    # installed: always by the command that uv has made, though uvx starts the same copy by a path of its own
    with computer("tools/tg-reader-mcp") as pc, patch.object(sys, "prefix", str(pc / "tools" / "tg-reader-mcp")), patch.object(sys, "argv", [str(pc / "tools/tg-reader-mcp/bin/tg-reader-mcp")]):
        (Path(sys.prefix) / "uv-receipt.toml").write_text(f"[tool]\nentrypoints = [{{ name = 'another', install-path = 'x' }}, {{ name = 'tg-reader-mcp', install-path = '{pc.as_posix()}/bin/tg-reader-mcp.exe' }}]\n")
        assert cli.command() == [str(pc / "bin" / "tg-reader-mcp.exe")]
        name, server = clients.entry(cli.command()[0])
        text = json.dumps({"mcpServers": {name: server | {"command": server["command"].upper()}}})
        assert (clients.edited(text, "json", name, server) == text) is (os.name == "nt") and clients.names(text, "json") == [name]


CHECKS = [one_owner, clients_changed, claude_code_changed, clients_found, setup_command, called_by_uvx, files_of_the_program, files_swept, whose_port, from_start_to_end, several_copies, not_signed_in, over_http,
          closed_to_the_agent, commands, owners_yes, for_later, files_from_the_folder, owners_yes_by_the_new_protocol, answers_in_a_terminal, left_to_be_sent, what_agents_see, hidden_and_shown, only_the_chosen, answered_before_the_question, broken_in_the_middle, signing_in, mistakes, interrupted, held_read, state_told, history, interruptions, not_before_the_list, settings_changed,
          voice_by_telegram, voice_while_connected, voice_by_key, voice_command, voice_needs_no_more,
          begun_anew, of_another_version, missed_while_closed]


async def main(only: list[str]) -> int:
    failed = 0
    for check in [c for c in CHECKS if not only or c.__name__ in only]:
        t = time.monotonic()
        try:
            await asyncio.wait_for(check(), 120)
            print(f"{check.__name__}: ok ({time.monotonic() - t:.1f}s)", flush=True)
        except Exception as e:  # noqa: BLE001
            failed += 1
            import traceback
            tb = [f for f in traceback.extract_tb(e.__traceback__) if "tests" in f.filename or "reader" in f.filename]
            print(f"{check.__name__}: FAILED {type(e).__name__}: {str(e)[:1500]}\n    " + "\n    ".join(
                f"{Path(f.filename).name}:{f.lineno} {(f.line or '')[:140]}" for f in tb[-5:]), flush=True)
    return failed


if __name__ == "__main__":
    assert cfg.lite
    sys.exit(asyncio.run(main(sys.argv[1:])))
