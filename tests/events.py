"""New messages wake a connected app, against a real, EMPTY Postgres named "reader": the MCP server, the courier and the panel together,
and a stand-in for the site that is told (nothing goes outside).

    DATABASE_URL=postgresql://reader:pw@localhost:5432/reader python tests/events.py
"""
import asyncio
import base64
import hmac
import json
import socket
import sys
import time
from datetime import datetime, timedelta
from unittest.mock import patch

sys.path.insert(0, __file__.rpartition("events.py")[0])
import oauth as O  # noqa: E402 - the way of an app until it has its key
from oauth import CLIENT, CODER, M, ME, PANEL, WEB, Way, admin, cfg, common, courier, httpx, oauth, web  # noqa: E402

from reader import events, journal, permits, schema  # noqa: E402

HOOK, SECRET = "https://chat.example/hooks/7%2Fa?x=%20", "whsec_" + base64.b64encode(b"k" * 32).decode()
IVAN, TEAM, QUIET = 700, -1007, 701   # Іван writes to both accounts of the owner
NAME = "telegram.message.created"
OLD, NEW = "2025-11-25", "2026-07-28"
REAL_URL = courier.URL


class Site:
    """The site of the app: what it has got, and what it answers."""

    def __init__(self) -> None:
        self.got, self.codes, self.echo, self.asked, self.wait = [], [], lambda word: {"challenge": word}, 0, 0.0

    async def answer(self, request):
        body = await request.read()
        self.got.append((request.path_qs, dict(request.headers), body))
        self.check(request.headers, body)
        await asyncio.sleep(self.wait)
        said = json.loads(body)
        if said.get("type") == "verification":
            self.asked += 1
            answer = self.echo(said["challenge"])
            return answer if isinstance(answer, web.Response) else web.json_response(answer)
        return web.Response(status=self.codes.pop(0) if self.codes else 204, headers={"Location": "/elsewhere"})

    @staticmethod
    def check(headers, body: bytes, secret: str = SECRET) -> None:
        signed = f"{headers['webhook-id']}.{headers['webhook-timestamp']}.".encode() + body
        want = base64.b64encode(hmac.digest(base64.b64decode(secret.removeprefix("whsec_")), signed, "sha256")).decode()
        assert headers["webhook-signature"] == "v1," + want and abs(int(headers["webhook-timestamp"]) - time.time()) < 5, headers
        assert headers["Content-Type"] == "application/json" and headers["X-MCP-Subscription-Id"].startswith("sub_"), headers

    def events(self) -> list[dict]:
        return [json.loads(b) for _, _, b in self.got if b'"eventId"' in b]

    def told(self) -> list[tuple]:
        """Which messages it knows of, one at a time."""
        return sorted((e["data"]["account"], e["data"]["chat_id"], e["data"]["message_id"]) for e in self.events())

    def forget(self) -> None:
        self.got.clear()


SITE = Site()


class App(Way):
    key = ""
    courier: asyncio.Task

    def start(self) -> None:
        self.courier = asyncio.create_task(courier.run_courier(0.05))

    async def stop(self) -> None:
        self.courier.cancel()
        await asyncio.wait([self.courier])

    async def rpc(self, method: str, params: dict | None = None, key: str | None = None, version: str = NEW) -> dict:
        headers = {"Accept": "application/json, text/event-stream", "Authorization": "Bearer " + (key or self.key), "MCP-Protocol-Version": version}
        params = dict(params or {})
        if version == NEW:
            headers["Mcp-Method"] = method
            if method == "tools/call":
                headers["Mcp-Name"] = params["name"]
            params["_meta"] = {"io.modelcontextprotocol/protocolVersion": NEW, "io.modelcontextprotocol/clientCapabilities": {},
                               "io.modelcontextprotocol/clientInfo": {"name": "it", "version": "1"}}
        return (await self.http.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=30)).json()

    async def subscribe(self, chat: int | None = None, key: str | None = None, version: str = NEW, delivery: dict | None = None, **more) -> dict:
        return await self.rpc("events/subscribe", {"name": NAME, "arguments": {} if chat is None else {"chat_id": chat}, "cursor": None,
                                                   "delivery": {"mode": "webhook", "url": HOOK, "secret": SECRET} | (delivery or {})} | more, key, version)

    async def unsubscribe(self, chat: int | None = None, url: str = HOOK) -> dict:
        return await self.rpc("events/unsubscribe", {"name": NAME, "arguments": {} if chat is None else {"chat_id": chat}, "delivery": {"mode": "webhook", "url": url}})

    async def connect(self, **change) -> str:
        client = change.get("client_id", CLIENT)
        return (await self.exchange(await self.code(**change), client_id=client, **{k: v for k, v in change.items() if k == "redirect_uri"})).json()["access_token"]

    async def set(self, path: str, account: int = 1, **body) -> httpx.Response:
        return await self.panel.post(f"/api/{path}?account={account}", json=body, headers={**ME, "Origin": PANEL})


def refused(r: dict, code: int, **data) -> str:
    assert r["error"]["code"] == code and (r["error"].get("data") or {}) == data, r
    return r["error"]["message"]


async def until(what, seconds: float = 8) -> None:
    end = time.monotonic() + seconds
    while not (what() if not asyncio.iscoroutinefunction(what) else await what()):
        assert time.monotonic() < end, (SITE.told(), SITE.got[-3:])
        await asyncio.sleep(0.05)


async def rounds() -> None:
    """So long that the courier has looked twice at least."""
    await asyncio.sleep(0.8)


async def written(pool, chat: int, n: int, acc: int = 1, ago: float = 0, **more) -> None:
    """Somebody has written: the collector has stored it."""
    await pool.execute(f"INSERT INTO acc_{acc}.messages (chat_id, msg_id, date, sender_name, text, out, deleted) VALUES ($1, $2, coalesce($6, now() - $3 * interval '1 second'), "
                       "'Іван', 'таємні слова', $4, $5)", chat, n, float(ago), more.get("out", False), more.get("deleted", False), more.get("at"))


async def fixed() -> None:
    """The signature against the example of Standard Webhooks, and what the address may be."""
    with patch.object(courier.time, "time", lambda: 1614265330.5):
        h = courier._signed("whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw", "msg_p5jXN8AQM9LWM0D4loKWxJek", "sub_1", b'{"test": 2432232314}')
    assert h["webhook-signature"] == "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE=" and h["webhook-timestamp"] == "1614265330", h
    for url, host in (("https://hooks.example/a?b=c&d", "hooks.example"), ("https://hooks.example:443/a", "hooks.example"), ("https://hooks.example", "hooks.example"),
                      ("https://hooks.example?a=/../", "hooks.example"), ("http://hooks.example/a", None), ("https://hooks.example:8443/a", None), ("https://u@hooks.example/a", None),
                      ("https://hooks.example/a#b", None), ("https://127.0.0.1/a", None), ("https://[::1]/a", None), ("https://2130706433/", None), ("https://localhost/a", None),
                      ("https://db/a", None), ("https://hooks.example\\@b.example/", None), ("https://hooks.example/a b", None), ("https://hooks.example/\n", None),
                      ("https://Hooks.example/a", None), ("https://хук.example/a", None), ("https://hooks.example/" + "a" * 2000, None), ("", None)):
        assert oauth.hook_host(url) == host, url
    # a public name that leads to our own network, and one that cannot be a name; each word the owner is told by has words of its own
    r = {"url": "https://inside.example/a", "secret": SECRET}

    async def inside(_self, host, port=0, family=0):
        return [{"hostname": host, "host": "10.0.0.5", "port": port, "family": socket.AF_INET, "proto": 0, "flags": 0}]
    with patch.object(courier.ThreadedResolver, "resolve", inside):
        for url in (r["url"], "https://127.0.0.1/a", f"https://{'a' * 64}.example/"):
            try:
                raise AssertionError(await courier.post(r | {"url": url}, "sub_1", "evt_1", {}))
            except courier.Failed as e:
                assert str(e) == "connection_refused", (url, e)
    kinds = ("timeout", "tls_error", "connection_refused", "http_4xx", "http_5xx", "http_3xx")
    assert len({courier.told(k) for k in kinds}) == len(kinds) and courier.told("") == "" and all(k not in courier.told(k) for k in kinds)


async def offered(app: App, pool) -> None:
    """Who sees that there are such events, and what they are."""
    key = app.key
    for version, method in ((NEW, "server/discover"), (OLD, "initialize")):
        hello = {} if version == NEW else {"protocolVersion": OLD, "capabilities": {}, "clientInfo": {"name": "it", "version": "1"}}
        can = (await app.rpc(method, hello, key, version))["result"]["capabilities"]
        assert can["events"] == {} and "tools" in can and (version == OLD or can["extensions"]["io.modelcontextprotocol/events"] == {}), can   # the old one knows no extensions
        can = (await app.rpc(method, hello, "itToken", version))["result"]["capabilities"]
        assert "events" not in can and "io.modelcontextprotocol/events" not in (can.get("extensions") or {}) and "tools" in can, can
        for path in ("list", "subscribe", "unsubscribe"):   # whoever has the owner's own key asks for something that is not there
            r = await app.rpc("events/" + path, {"name": NAME, "delivery": {"url": HOOK}}, "itToken", version)
            assert r["error"] == (await app.rpc("events/any", {}, "itToken", version))["error"] | {"data": "events/" + path}, r
        assert (await app.rpc("events/list", {}, key, version))["result"]["events"] == []   # nothing is chosen
    await pool.execute("INSERT INTO wake_chats (chat_id) VALUES ($1)", QUIET)   # it was closed since: as good as none
    assert (await app.rpc("events/list"))["result"]["events"] == [], "a closed chat"
    await pool.execute("DELETE FROM wake_chats")


async def panel(app: App, pool) -> None:
    """The owner chooses the chats: only where a message can wake somebody."""
    async def chats(account: int = 1) -> dict[int, bool]:
        r = (await app.panel.get(f"/api/chats?account={account}", headers=ME)).json()
        assert r["wake_on"] is True
        return {int(c["id"]): c["wakes"] for c in r["chats"]}
    assert not any((await chats()).values()) and (await app.set("sight", only=True)).status_code == 200
    for chat, why in ((QUIET, "закритий"), (IVAN, "не бачать"), (TEAM, "не бачать")):
        r = await app.set(f"chats/{chat}/wake", on=True)
        assert r.status_code == 409 and why in r.json()["error"], (chat, r.text)
    await app.set("sight", only=False)
    await pool.execute("INSERT INTO dialogs (id, title, kind) VALUES (111, 'Я', 'user'), (703, 'Не збережений', 'user'); INSERT INTO state (key, value) VALUES ('me', '{\"id\": 111}'); "
                       "INSERT INTO chat_rules (chat_id, mode) VALUES (111, 'include'), (702, 'include')")   # 702: he has left it
    for chat, why in ((702, "немає в Telegram"), (703, "зберігай"), (111, "Збережене")):
        r = await app.set(f"chats/{chat}/wake", on=True)
        assert r.status_code == 409 and why in r.json()["error"], (chat, r.text)
    for body in ({}, {"on": 1}, {"on": "true"}):
        assert (await app.set(f"chats/{IVAN}/wake", **body)).status_code == 400
    assert (await app.set("chats/999/wake", on=True)).status_code == 404
    assert not await pool.fetchval("SELECT count(*) FROM wake_chats")
    for _ in range(2):
        assert (await app.set(f"chats/{IVAN}/wake", on=True)).json() == {"ok": True}
    assert (await app.set(f"chats/{TEAM}/wake", on=True)).status_code == 200 == (await app.set(f"chats/{IVAN}/wake", 2, on=True)).status_code
    assert {k for k, v in (await chats()).items() if v} == {IVAN, TEAM} and {k for k, v in (await chats(2)).items() if v} == {IVAN}
    lines = [r[0] for r in await pool.fetch("SELECT text FROM audit WHERE text LIKE '%будить%' ORDER BY id")]
    assert len(lines) == 3 and "Іван" in lines[0] and "нове повідомлення тут будить" in lines[0] and "Робочий" in lines[2], lines
    with patch.object(cfg, "mcp_origin", ""):   # there is nobody to be woken: it can only be taken off
        r = (await app.panel.get("/api/chats", headers=ME)).json()
        assert r["wake_on"] is False and not any(c["wakes"] for c in r["chats"])
        assert (await app.set(f"chats/{TEAM}/wake", on=True)).status_code == 400 and (await app.set(f"chats/{TEAM}/wake", on=False)).status_code == 200
    assert (await app.set(f"chats/{TEAM}/wake", on=False)).status_code == 200 and {k for k, v in (await chats()).items() if v} == {IVAN}
    assert await pool.fetchval("SELECT count(*) FROM audit WHERE text LIKE '%більше не будять%'") == 1
    await app.set(f"chats/{TEAM}/wake", on=True)


async def subscribing(app: App, pool) -> None:
    event, = (await app.rpc("events/list"))["result"]["events"]
    assert event["name"] == NAME and event["delivery"] == ["webhook"] and set(event["payloadSchema"]["required"]) == {"account", "chat_id", "message_id", "time"}, event
    assert event["inputSchema"]["additionalProperties"] is False and "ніколи не від власника" in event["description"], event
    # what is wrong with it is said before anybody is asked, in the words of the specification
    assert "події" in refused(await app.subscribe(name="telegram.message.deleted"), -32023, kind="event")
    for arguments in ({"chat_id": "700"}, {"chat_id": True}, {"chat_id": 1.5}, {"chat_id": None}, {"chat_id": 2 ** 63}, {"chat": IVAN}, {"chat_id": IVAN, "text": "x"}):
        assert "chat_id" in refused(await app.subscribe(arguments=arguments), -32602), arguments
    refused(await app.subscribe(IVAN, delivery={"mode": "poll"}), -32026, feature="deliveryMode", value="poll")
    for url in ("http://chat.example/hook", "https://127.0.0.1/hook", "https://collector/hook", "https://chat.example:8000/hook", "https://chat.example/hook#x"):
        assert "https" in refused(await app.subscribe(IVAN, delivery={"url": url}), -32602), url
    for secret in ("", "k" * 40, "whsec_", "whsec_" + base64.b64encode(b"k" * 23).decode(), "whsec_" + base64.b64encode(b"k" * 65).decode(), SECRET[:-1], SECRET + "!"):
        said = refused(await app.subscribe(IVAN, delivery={"secret": secret}), -32602)
        assert "whsec_" in said and (len(secret) < 10 or secret not in said), secret
    for chat in (QUIET, 999, 703):
        assert "адмінці" in refused(await app.subscribe(chat), -32024), chat
    assert SITE.asked == 0 and not await pool.fetchval("SELECT count(*) FROM core.app_events")

    # the address has to say that it wants this: with that very word, and at once
    def page(status: int, body: bytes):
        return lambda _word: web.Response(status=status, body=body, headers={"Location": "https://chat.example/other"})
    for echo, why in ((lambda word: {"challenge": word + "x"}, "challenge_failed"), (lambda _w: {}, "challenge_failed"), (lambda _w: [1], "challenge_failed"),
                      (page(200, b"<html>"), "challenge_failed"), (page(200, b"[" * 5000), "challenge_failed"), (lambda word: {"challenge": word, "more": "x" * 9000}, "challenge_failed"),
                      (page(302, b""), "challenge_failed"), (page(404, b""), "http_4xx"), (page(500, b""), "http_5xx")):
        with patch.object(SITE, "echo", echo):
            refused(await app.subscribe(IVAN), -32015, reason=why)
        assert not await pool.fetchval("SELECT count(*) FROM core.app_events"), why
    with patch.object(SITE, "wait", 1.0), patch.object(courier, "SECONDS", 0.3):
        refused(await app.subscribe(IVAN), -32015, reason="timeout")
    with patch.object(courier, "URL", lambda _u, encoded: REAL_URL("http://127.0.0.1:1/")):
        refused(await app.subscribe(IVAN), -32015, reason="connection_refused")
    with patch.object(events, "WAIT", 0.5), patch.object(courier, "challenge", lambda *_a: asyncio.sleep(0)):   # the courier is away
        refused(await app.subscribe(IVAN), -32015, reason="timeout")
    assert not await pool.fetchval("SELECT count(*) FROM core.app_events")

    SITE.forget()
    asked = SITE.asked
    r = (await app.subscribe(IVAN))["result"]
    assert r["id"].startswith("sub_") and r["cursor"] is None and r["truncated"] is False and "deliveryStatus" not in r, r
    left = (datetime.fromisoformat(r["refreshBefore"]) - datetime.now().astimezone()).total_seconds()
    assert r["refreshBefore"].endswith("Z") and 86340 < left <= 86400 and SITE.asked == asked + 1, (left, SITE.asked)
    (path, headers, _), = SITE.got
    assert path == "/chat.example/hooks/7%2Fa?x=%20" and headers["webhook-id"].startswith("msg_verification_") and headers["X-MCP-Subscription-Id"] == r["id"], (path, headers)
    # the same one: no other row, no other question, a time of its own
    for ttl, want in ((1, 300), (600_000, 600), (10 ** 12, 86400), (None, 86400)):
        again = (await app.subscribe(IVAN, ttlMs=ttl, version=OLD))["result"]
        left = (datetime.fromisoformat(again["refreshBefore"]) - datetime.now().astimezone()).total_seconds()
        assert again["id"] == r["id"] and want - 60 < left <= want, (ttl, left)
    # to the same address about another chat: it is known
    assert (await app.subscribe(TEAM))["result"]["id"] != r["id"] and SITE.asked == asked + 1
    await pool.execute("UPDATE core.app_events SET verified_at = now() - interval '25 hours'")   # not for ever
    await pool.execute("DELETE FROM core.app_events WHERE chat_id = $1", TEAM)
    assert "result" in await app.subscribe(TEAM) and SITE.asked == asked + 2
    # two at once are one
    got = await asyncio.gather(*(app.subscribe(delivery={"url": HOOK + "two"}) for _ in range(2)))
    assert len({x["result"]["id"] for x in got}) == 1 and await pool.fetchval("SELECT count(*) FROM core.app_events") == 3, got
    grant = await pool.fetchval("SELECT grant_id FROM core.app_events LIMIT 1")
    await pool.execute("INSERT INTO core.app_events (id, grant_id, url, secret, expires_at) SELECT 'sub_' || n, $1, '', '', now() + interval '1 hour' FROM generate_series(1, 17) n", grant)
    refused(await app.subscribe(IVAN, delivery={"url": HOOK + "more"}), -32025, limit="subscriptions", max=20)
    assert "result" in await app.subscribe(IVAN)   # one it has can be renewed
    await pool.execute("DELETE FROM core.app_events WHERE url = '' OR url <> $1", HOOK)
    for _ in range(2):
        assert "error" not in (r := await app.unsubscribe(TEAM)) and not {k for k in r["result"] if k not in ("resultType", "_meta")}, r
    assert await pool.fetchval("SELECT count(*) FROM core.app_events WHERE expires_at > now()") == 1


async def elsewhere(app: App, pool) -> None:
    """The owner has allowed one site; that another one is told he hears of, once."""
    async def lines() -> list[str]:
        return [r[0] for r in await pool.fetch("SELECT text FROM audit WHERE text LIKE '%hooks.example%'")]
    assert not await pool.fetchval("SELECT count(*) FROM audit WHERE text LIKE '%інший сайт%'")
    away = {"url": "https://hooks.example/a"}
    with patch.object(SITE, "echo", lambda _w: {}):
        refused(await app.subscribe(IVAN, delivery=away), -32015, reason="challenge_failed")
    assert len(await lines()) == 1   # it has asked for it
    for chat in (IVAN, TEAM):
        assert "result" in await app.subscribe(chat, delivery=away)
    line, = await lines()
    assert "chat.example" in line and '"Чат"' in line and "будять" in line and "Іван" not in line, line
    (shown,) = [a for a in await app.apps() if a["host"] == "chat.example"]
    assert [(s["host"], s["all"], [c["title"] for c in s["chats"]]) for s in shown["subscriptions"]] == [
        (None, False, ["Іван", "Іван"]), ("hooks.example", False, ["Іван", "Іван"]), ("hooks.example", False, ["Команда"])], shown
    assert {c["account"] for c in shown["subscriptions"][0]["chats"]} == {"Особистий", "Робочий"} and shown["subscriptions"][0]["error"] == "", shown
    await pool.execute("DELETE FROM core.app_events WHERE url <> $1", HOOK)


async def waking(app: App, pool) -> None:
    """What is told, and to whom: which message it is and nothing else, once, however often the courier looks."""
    second = await pool.fetchval("SELECT date_trunc('second', now()) - interval '10 minutes'")
    for table, since in (("core.app_events", "created_at"), ("acc_1.wake_chats", "at"), ("acc_2.wake_chats", "at")):
        await pool.execute(f"UPDATE {table} SET {since} = $1", second + timedelta(seconds=0.7))
    SITE.forget()
    await written(pool, IVAN, 1)
    await written(pool, IVAN, 1, acc=2, ago=30)       # another message in another account, by the same numbers
    await written(pool, IVAN, 2, out=True)
    await written(pool, IVAN, 3, deleted=True)
    await written(pool, IVAN, 4, at=second - timedelta(seconds=1))   # before he chose it, and before it was asked for
    await written(pool, IVAN, 5, at=second)            # in that very second, of which Telegram tells no parts
    await written(pool, TEAM, 5)                       # nobody asked for this one
    await until(lambda: len(SITE.events()) == 3)
    await rounds()
    assert SITE.told() == [(1, IVAN, 1), (1, IVAN, 5), (2, IVAN, 1)], SITE.told()
    for _, headers, body in SITE.got:
        e = json.loads(body)
        assert set(e) == {"eventId", "name", "timestamp", "data", "cursor"} and e["name"] == NAME and e["cursor"] is None and e["eventId"] == headers["webhook-id"], e
        assert set(e["data"]) == {"account", "chat_id", "message_id", "time"} and e["data"]["time"] == e["timestamp"] and e["timestamp"].endswith("Z"), e
        assert not any(w in body.decode() + str(headers) for w in ("Іван", "таємні", "Особистий", "\\u")), body
    # history that is read in is no news, and neither is what is an hour old
    await pool.execute("UPDATE core.app_events SET created_at = now() - interval '3 hours'; UPDATE acc_1.wake_chats SET at = now() - interval '3 hours'")
    await written(pool, IVAN, 6, ago=4000)
    await written(pool, IVAN, 7, ago=3000)
    await until(lambda: len(SITE.events()) == 5)   # and that one of before he chose it is one he has chosen now
    await rounds()
    assert SITE.told() == [(1, IVAN, 1), (1, IVAN, 4), (1, IVAN, 5), (1, IVAN, 7), (2, IVAN, 1)], SITE.told()
    # of every chat the owner chooses, also of one he chooses later
    await app.subscribe(delivery={"url": HOOK + "all"})
    await pool.execute("UPDATE acc_1.wake_chats SET at = now() - interval '3 hours'")
    SITE.forget()
    await asyncio.sleep(0.05)
    await written(pool, TEAM, 8)
    await until(lambda: len(SITE.events()) == 1)
    await app.set(f"chats/{QUIET}/close", closed=False)
    assert (await app.set(f"chats/{QUIET}/wake", on=True)).status_code == 200
    await asyncio.sleep(0.05)
    await written(pool, QUIET, 9)
    await until(lambda: len(SITE.events()) == 2)
    assert SITE.told() == [(1, TEAM, 8), (1, QUIET, 9)], SITE.told()
    await app.set(f"chats/{QUIET}/close", closed=True)
    await app.unsubscribe(url=HOOK + "all")
    # one that is over begins anew: it does not hear of what was written meanwhile
    await app.unsubscribe(IVAN)
    await written(pool, IVAN, 10)
    await asyncio.sleep(1.1)
    SITE.forget()
    await app.subscribe(IVAN)
    await written(pool, IVAN, 11)
    await until(lambda: len(SITE.events()) == 1)
    await rounds()
    assert SITE.told() == [(1, IVAN, 11)], SITE.told()
    # cut off, or the server has another address: nothing more is told
    with patch.object(oauth, "RESOURCE", "https://moved.example.com/mcp"):
        await written(pool, IVAN, 12)
        await rounds()
        assert SITE.told() == [(1, IVAN, 11)], SITE.told()
    await until(lambda: len(SITE.events()) == 2)


async def failing(app: App, pool) -> None:
    """The site is out of order: once more, later, the same event signed anew; and in the end it is given up."""
    async def error() -> str:
        return (await app.apps())[0]["subscriptions"][0]["error"]
    SITE.forget()
    SITE.codes = [500, 302, 404, 200]
    await written(pool, IVAN, 20)
    await until(lambda: len(SITE.events()) == 4)
    await rounds()
    assert len(SITE.events()) == 4 and len({e["eventId"] for e in SITE.events()}) == 1 and await error() == "", SITE.events()   # taken in the end
    assert {p for p, _, _ in SITE.got} == {"/chat.example/hooks/7%2Fa?x=%20"}   # nobody follows it to another address
    for codes, n, said in (([503] * 5, 5, "5xx"), ([413], 1, "4xx"), ([410], 1, ""), ([404] * 5, 5, "4xx")):
        SITE.forget()
        SITE.codes = list(codes)
        await written(pool, IVAN, 21 + await pool.fetchval("SELECT max(msg_id) FROM messages"))
        await until(lambda n=n: len(SITE.events()) == n)
        await rounds()
        assert len(SITE.events()) == n and said in await error() and bool(said) == bool(await error()), (codes, len(SITE.events()), await error())
    # what is given up is not begun again, and the next one that is taken says that all is well
    SITE.forget()
    await written(pool, IVAN, 1000)
    await until(lambda: SITE.told() == [(1, IVAN, 1000)])
    await rounds()
    assert await error() == "" and SITE.told() == [(1, IVAN, 1000)]
    assert [r[0] for r in await pool.fetch("SELECT DISTINCT tries FROM core.app_deliveries WHERE done_at IS NOT NULL ORDER BY 1")] == [1, 4, 5]
    # a site that does not answer holds nobody up: neither a question to another one nor what is posted there
    async def slow(request, real=SITE.answer):
        if b"eventId" in await request.read() and "quick" not in request.path_qs:
            await asyncio.sleep(2)
        return await real(request)
    with patch.object(SITE, "answer", slow):
        for n in range(1001, 1041):
            await written(pool, IVAN, n)
        await asyncio.sleep(0.5)
        start = time.monotonic()
        assert "result" in await app.subscribe(TEAM, delivery={"url": HOOK + "quick"}) and time.monotonic() - start < 1.5
        await asyncio.sleep(1)
        await written(pool, TEAM, 1041)
        await until(lambda: (1, TEAM, 1041) in SITE.told(), 4)
        assert len(SITE.events()) < 40, len(SITE.events())
    await until(lambda: len(SITE.events()) == 42)
    # nor do many of them, each with more to be told than goes at once: everybody has a turn, wherever it stands in the table
    async def late(request, real=SITE.answer):
        await asyncio.sleep(0.3 * ("late" in request.path_qs))
        return await real(request)
    with patch.object(SITE, "answer", late):
        await pool.execute("INSERT INTO core.app_events (id, grant_id, url, chat_id, secret, expires_at, verified_at, created_at) SELECT 'sub_' || n, grant_id, url || CASE n WHEN 116 THEN 'soon' ELSE 'late' END, "
                           "chat_id, secret, expires_at, now(), now() - interval '1 minute' FROM core.app_events, generate_series(100, 116) n WHERE url = $1 AND chat_id = $2", HOOK, IVAN)
        await until(lambda: any("soon" in p and b'"account":1,' in b for p, _, b in SITE.got), 6)   # each account has a turn of its own
        await pool.execute("DELETE FROM core.app_events WHERE url <> $1", HOOK)
        await rounds()
    # nor do names that nobody answers for
    def silent(host, *args, real=socket.getaddrinfo, **kw):
        if host != "silent.example":
            return real(host, *args, **kw)
        time.sleep(1)
        raise socket.gaierror
    with patch.object(socket, "getaddrinfo", silent):
        waiting = [asyncio.create_task(courier.PublicOnly().resolve("silent.example", 443)) for _ in range(40)]
        await asyncio.sleep(0.1)
        start = time.monotonic()
        assert await courier.PublicOnly().resolve("93.184.216.34", 443) and time.monotonic() - start < 0.5, time.monotonic() - start
        await asyncio.gather(*waiting, return_exceptions=True)


async def taken_back(app: App, pool) -> None:
    """Between the row and the posting the owner closes the chat, or no longer wants to be woken by it: it does not go."""
    async def hide(path: str, woke: int, **body) -> None:
        r = (await app.set(path, **body)).json()
        assert (r["direct_off"], r["wake_off"]) == (0, woke), r   # the first is of the chats where agents wrote at once
    assert await pool.fetch("SELECT chat_id FROM acc_2.wake_chats") == [(IVAN,)]
    SITE.forget()
    n = 2000
    for off, on in ((lambda: app.set(f"chats/{IVAN}/wake", on=False), lambda: app.set(f"chats/{IVAN}/wake", on=True)),
                    (lambda: hide(f"chats/{IVAN}/close", 1, closed=True), lambda: hide(f"chats/{IVAN}/close", 0, closed=False)),   # one chat in two accounts
                    (lambda: app.set(f"chats/{IVAN}", save=False), lambda: app.set(f"chats/{IVAN}", save=True)),
                    (lambda: hide("sight", 2, only=True), lambda: hide("sight", 0, only=False)),
                    (lambda: pool.execute("UPDATE messages SET deleted = true WHERE msg_id = $1", n), None)):
        n += 1
        with patch.object(courier, "AGAIN", (1, 1, 1, 1)):
            SITE.codes = [500]
            await written(pool, IVAN, n)
            await until(lambda n=n: SITE.told() == [(1, IVAN, n)])
            await off()
            await asyncio.sleep(1.8)
            assert SITE.told() == [(1, IVAN, n)], (n, SITE.told())   # once, before
        SITE.forget()
        if on:
            await on()
            # closed, not saved or hidden he has to say it again: a chat never begins to wake anybody by itself
            assert (n == 2001) == bool(await pool.fetchval("SELECT count(*) FROM acc_1.wake_chats WHERE chat_id = $1", IVAN)), n
            assert (await app.set(f"chats/{IVAN}/wake", on=True)).status_code == 200
            await rounds()
            assert SITE.told() == [], SITE.told()   # and that message is one of before
    assert await pool.fetchval("SELECT count(*) FROM acc_2.wake_chats") == 0   # hidden is hidden in both accounts
    # nor when he undoes in the journal that he has let it be saved, or opened
    async def undone(path: str, off: dict, on: dict) -> tuple:
        for body in (off, on):
            assert (await app.set(path, **body)).status_code == 200
        n = await pool.fetchval("SELECT max(id) FROM audit WHERE kind IS NOT NULL")
        assert (await app.set(f"chats/{IVAN}/wake", on=True)).status_code == 200
        r, left = (await app.set(f"journal/{n}/undo")).json(), await pool.fetchval("SELECT count(*) FROM wake_chats WHERE chat_id = $1", IVAN)
        assert (await app.set(path, **on)).status_code == 200 and not await pool.fetchval("SELECT count(*) FROM wake_chats WHERE chat_id = $1", IVAN)
        return r["direct_off"], r["wake_off"], left
    assert await undone(f"chats/{IVAN}", {"save": False}, {"save": True}) == (0, 1, 0)
    assert await undone(f"chats/{IVAN}/close", {"closed": True}, {"closed": False}) == (0, 1, 1)   # it goes when he opens the chat: reopen()
    assert (await app.set(f"chats/{IVAN}/wake", on=True)).status_code == 200
    await app.set(f"chats/{TEAM}/wake", on=True)


async def again(app: App, pool) -> None:
    """The courier is stopped and started: what was written meanwhile is told, and nothing twice."""
    SITE.forget()
    await app.stop()
    await written(pool, IVAN, 3000)
    await asyncio.sleep(0.5)
    assert SITE.told() == []
    app.start()
    await until(lambda: SITE.told() == [(1, IVAN, 3000)])
    await app.stop()
    app.start()
    await rounds()
    assert SITE.told() == [(1, IVAN, 3000)]
    # after a day nothing is left of what is over
    await pool.execute("INSERT INTO core.app_events (id, grant_id, url, secret, expires_at, created_at, verified_at) SELECT v.id, g.id, 'https://chat.example/' || v.id, '', "
                       "now() - v.over * interval '1 hour', now() - v.made * interval '1 minute', CASE WHEN v.id <> 'sub_left' THEN now() END "
                       "FROM (SELECT min(id) AS id FROM core.app_grants) g, (VALUES ('sub_day', 25, 3000), ('sub_recent', 23, 3000), ('sub_left', -1, 2)) v (id, over, made)")
    await pool.execute("UPDATE core.app_deliveries SET created_at = now() - interval '25 hours' WHERE msg_id = 1")

    async def tidied() -> bool:
        return not await pool.fetchval("SELECT (SELECT count(*) FROM core.app_events WHERE id IN ('sub_day', 'sub_left')) + (SELECT count(*) FROM core.app_deliveries WHERE msg_id = 1)")
    await until(tidied)
    assert await pool.fetchval("SELECT count(*) FROM core.app_events WHERE id = 'sub_recent'") == 1
    assert await pool.fetchval("SELECT count(*) FROM core.app_deliveries WHERE msg_id = 3000") == 1
    await pool.execute("DELETE FROM core.app_events WHERE id = 'sub_recent'")


async def writing(app: App, pool) -> None:
    """An app that messages wake writes nothing at once, however the owner has let agents write; the others do as before."""
    done = []

    async def telegram(path, payload, binary=False):
        if path == "/message":
            return {"message": {"msg_id": payload["msg_id"], "out": True}, "said": '6 (власника): "Завтра"', "mark": "m6"}
        if path == "/scheduled":   # by an agent: any other changes it at once where it may write so
            return {"messages": [{"msg_id": 12, "date": "2027-01-05T08:00:00+00:00", "own": True, "said": '12 (агента): "Завтра"', "mark": "m12"}]}
        done.append(payload)
        return {"text": "зроблено", "change": 41}

    async def write(key: str, chat: int = IVAN) -> bool:
        """Whether it went at once. If not, the owner is asked, and nothing is done."""
        done.clear()
        asked = await pool.fetchval("SELECT count(*) FROM requests")
        r = await app.rpc("tools/call", {"name": "send_message", "arguments": {"chat": chat, "text": f"Доброго дня {asked}", "account": "Особистий"}}, key)
        assert not r["result"].get("isError"), r
        asked = await pool.fetchval("SELECT count(*) FROM requests") - asked
        assert (len(done), asked) in ((1, 0), (0, 1)), (done, asked)
        return bool(done)
    await permits.set_level(pool, "send")
    await pool.execute("INSERT INTO direct_chats (chat_id) VALUES ($1) ON CONFLICT DO NOTHING; ", IVAN)
    other = await app.connect(client_id=CODER, redirect_uri="http://localhost:5555/callback")
    with patch.object(M, "internal", telegram), patch.object(M.confirm, "outcome", lambda *_a: asyncio.sleep(0, ("waiting", ""))):
        assert await pool.fetchval("SELECT count(*) FROM core.app_events WHERE expires_at > now()") == 1
        assert not await write(app.key) and await write(other) and await write("itToken")
        assert await write(app.key, 111)   # Saved Messages: nobody else sees them
        # every tool that asks at_once(); a chat marked as read cannot be asked about
        for name, arguments, kind in (("change_message", {"chat": IVAN, "msg_id": 6, "action": "edit", "text": "Післязавтра"}, "edit"),
                                      ("forward_message", {"chat": TEAM, "msg_id": 5, "to_chat": IVAN}, "forward"),
                                      ("send_message", {"chat": IVAN, "text": "Вранці", "at": f"{datetime.now() + timedelta(days=2):%Y-%m-%d %H:%M}"}, "send"),
                                      ("change_scheduled", {"chat": IVAN, "scheduled_id": "s12", "action": "edit", "text": "Після обіду"}, "edit"),
                                      ("change_scheduled", {"chat": IVAN, "scheduled_id": "s12", "action": "cancel"}, "delete")):
            done.clear()
            r = await app.rpc("tools/call", {"name": name, "arguments": arguments | {"account": "Особистий"}})
            assert not r["result"].get("isError") and not done and await pool.fetchval("SELECT kind FROM requests ORDER BY id DESC LIMIT 1") == kind, r
        await pool.execute("DELETE FROM requests")   # no more than ten may wait
        r = await app.rpc("tools/call", {"name": "mark_read", "arguments": {"chat": IVAN, "account": "Особистий"}})
        assert r["result"]["isError"] and "будять" in r["result"]["content"][0]["text"] and not done, r
        r = await app.rpc("tools/call", {"name": "mark_read", "arguments": {"chat": IVAN, "account": "Особистий"}}, other)
        assert not r["result"].get("isError") and done.pop()["action"] == "read", r
        # to take back what others see is to write as well. Not what only the owner sees, and not for another app
        change = {}
        for what, chat in (("message", IVAN), ("draft", IVAN), ("message", 111), ("message", QUIET)):
            change[what, chat] = await journal.write(pool, 'Telegram, "Іван": надіслано', "telegram", json.dumps({"what": what, "chat": chat, "msg": 5}), None, {"id": 5},
                                                     account_id=1, chat_id=chat)

        for key, what, ok in ((app.key, ("message", IVAN), False), (other, ("message", IVAN), True), (app.key, ("draft", IVAN), True), (app.key, ("message", 111), True)):
            done.clear()
            r = (await app.rpc("tools/call", {"name": "undo_change", "arguments": {"change_id": change[what]}}, key))["result"]
            assert done == ([{"action": "undo", "change": change[what]}] if ok else []) and ok != ("будять" in r["content"][0]["text"]) == bool(r.get("isError")), (what, r)
        r = (await app.rpc("tools/call", {"name": "undo_change", "arguments": {"change_id": change["message", QUIET]}}))["result"]
        assert r["isError"] and "будять" not in r["content"][0]["text"], r   # of a closed chat it hears as of what has never been
        # the ways round it: to unsubscribe and write, another connection of the same app, one that is only being made
        await app.unsubscribe(IVAN)
        assert not await write(app.key)
        second = await app.connect(client_id=CODER, redirect_uri="http://127.0.0.1:5555/callback")
        assert await pool.fetchval("SELECT count(*) FROM core.app_grants WHERE client_id = $1", CODER) == 2 and await write(second)
        assert "result" in await app.subscribe(TEAM, other) and not await write(other) and not await write(second)
        await app.stop()   # it would take away what is over for a day
        await pool.execute("UPDATE core.app_events SET expires_at = now() - interval '23 hours'")
        assert not await write(app.key) and not await write(second)
        await pool.execute("UPDATE core.app_events SET expires_at = now() - interval '25 hours'")
        assert await write(app.key) and await write(second)
        with patch.object(events, "WAIT", 3):
            making = asyncio.create_task(app.subscribe(TEAM, delivery={"url": HOOK + "slow"}))
            await asyncio.sleep(0.5)
            assert not making.done() and not await write(app.key) and await write(second)
            refused(await making, -32015, reason="timeout")
        assert await write(app.key)
        # one that is cut off in the middle of a call writes nothing at once
        assert await events.woken(pool, 10 ** 6)
        app.start()
        # a refusal of the address does not wipe out what there was
        await app.subscribe(IVAN)
        await app.unsubscribe(IVAN)
        with patch.object(SITE, "echo", lambda _w: {}):
            await app.subscribe(IVAN, delivery={"url": HOOK + "no"})
        assert not await write(app.key)


async def quiet(pool) -> None:
    """The statement that runs every 5 seconds goes by the index, however long the archive is."""
    await pool.execute("INSERT INTO messages (chat_id, msg_id, date) SELECT $1, 10000 + n, now() - n * interval '1 minute' FROM generate_series(1, 50000) n", TEAM)
    await pool.execute("ANALYZE messages")
    async with pool.acquire() as con:
        for q in (courier.NEW, courier.DUE):
            plan = "\n".join(r[0] for r in await con.fetch("EXPLAIN " + q.format(acc="acc_1").replace("$1", "1").replace("$2", "'x'")))
            assert "Seq Scan on messages" not in plan and "Index" in plan, plan
        # nor by how much waits, of which the statistics know nothing yet: thousands together, as after a stop. The oldest goes first
        together = con.transaction()
        await together.start()
        await con.execute("DELETE FROM core.app_events WHERE id <> (SELECT min(id) FROM core.app_events); DELETE FROM core.app_deliveries; "
                          "UPDATE core.app_events SET chat_id = NULL, created_at = now() - interval '1 hour', "
                          "expires_at = now() + interval '1 hour', verified_at = now(); "
                          "UPDATE acc_1.wake_chats SET at = now() - interval '1 hour'; SET LOCAL statement_timeout = '2s'")
        await con.execute("INSERT INTO messages (chat_id, msg_id, date) SELECT $1, 100000 + n, now() - interval '30 minutes' "
                          "+ n * interval '0.1 second' FROM generate_series(1, 3000) n", IVAN)
        for left in (3000, 2990):
            await con.execute(courier.NEW.format(acc="acc_1"), 1, oauth.RESOURCE)
            assert await con.fetchval("SELECT count(*) FROM core.app_deliveries WHERE done_at IS NULL AND chat_id = $1 AND msg_id > 100000", IVAN) == left
            await con.execute("UPDATE core.app_deliveries SET done_at = now() WHERE msg_id < 100000")   # those of the other chat
            due = [r["msg_id"] for r in await con.fetch(courier.DUE.format(acc="acc_1"), 1, oauth.RESOURCE)]
            assert due == [100001 + 3000 - left + n for n in range(10)], due
            await con.execute("UPDATE core.app_deliveries SET done_at = now() WHERE msg_id = ANY($1::bigint[])", due)
        await together.rollback()


async def main() -> None:
    await fixed()
    with patch.object(asyncio, "sleep", lambda _s, real=asyncio.sleep: real(0.05)):
        pool = await common.connect_db()
    await pool.execute("UPDATE core.accounts SET tg_id = 111, name = 'Особистий' WHERE id = 1")
    async with pool.acquire() as con, con.transaction():
        await schema.create_account(con, 1, 222, "Робочий")
    for acc in ("acc_1", "acc_2"):
        await pool.execute(f"INSERT INTO {acc}.state (key, value) VALUES ('heartbeat', ''), ('session', 'ok')")
        for chat, title in ((IVAN, "Іван"), (TEAM, "Команда"), (QUIET, "Сейф")):
            await pool.execute(f"INSERT INTO {acc}.chats (id, title, kind, enabled) VALUES ($1, $2, 'user', true)", chat, title)
            await pool.execute(f"INSERT INTO {acc}.dialogs (id, title, kind, last_date) VALUES ($1, $2, 'user', now())", chat, title)
            await pool.execute(f"INSERT INTO {acc}.chat_rules (chat_id, mode) VALUES ($1, 'include')", chat)
    await pool.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", QUIET)

    app = web.Application()
    app.router.add_post("/{x:.*}", lambda request: SITE.answer(request))
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 8097).start()
    started = []
    with patch.object(M.uvicorn, "run", lambda app, **_kw: started.append(app)):
        M.main()
    server, = started
    page = web.AppRunner(admin.build_app({"owner@example.com"}, PANEL), access_log=None)
    await page.setup()
    await web.TCPSite(page, "127.0.0.1", 8099).start()
    # the address stays as it is said, only the way there is another one: by a number the names are not asked
    with patch.object(courier, "fetch", lambda url: O.site(url)), patch.object(courier, "AGAIN", (0.1, 0.1, 0.1, 0.1)), \
            patch.object(courier, "URL", lambda url, encoded: REAL_URL("http://127.0.0.1:8097/" + url.removeprefix("https://"), encoded=encoded)):
        async with server.router.lifespan_context(server), httpx.AsyncClient(base_url="http://127.0.0.1:8099") as panel_http, \
                httpx.AsyncClient(transport=httpx.ASGITransport(app=server, raise_app_exceptions=False), base_url="http://mcp") as http:
            way = App(panel_http, http)
            way.start()
            try:
                way.key = await way.connect()
                for check in (offered, panel, subscribing, elsewhere, waking, failing, taken_back, again, writing):
                    await check(way, pool)
                    print(check.__name__, "ok")
                await quiet(pool)
                # off: nothing of it is there
                with patch.object(cfg, "mcp_origin", ""):
                    assert (await way.rpc("events/list")) == {"error": "unauthorized"} and (await way.apps()) == []
                # the owner takes the access away: the subscriptions go with it
                for a in await way.apps():
                    assert (await way.post(f"{a['id']}/revoke", {})).status_code == 200
                assert await pool.fetchval("SELECT (SELECT count(*) FROM core.app_events) + (SELECT count(*) FROM core.app_deliveries)") == 0
            finally:   # else a check that fails is waited for: the courier is killed while its pool closes
                await way.stop()
    for r in (runner, page):
        await r.cleanup()
    print("events checks passed")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
