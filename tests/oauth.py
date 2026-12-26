"""Connecting an app by OAuth against a real, EMPTY Postgres named "reader": the panel, the MCP server and the courier together, a stand-in
for the site of the app (nothing goes outside).

    DATABASE_URL=postgresql://reader:pw@localhost:5432/reader python tests/oauth.py
"""
import asyncio
import base64
import contextlib
import hashlib
import json
import os
import socket
import sys
import tempfile
import time
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlencode, urlsplit

OWNER, PW = os.environ["DATABASE_URL"], "itApp1234567890ab"
MCP, PANEL, ME = "https://mcp.example.com", "https://panel.example.com", {"Remote-Email": "owner@example.com"}
URLS = {role: f"postgresql://{role}_app:{PW}@{urlsplit(OWNER).hostname}:{urlsplit(OWNER).port or 5432}/reader" for role in ("admin", "mcp", "courier")}
WEB = Path(tempfile.mkdtemp())
(WEB / "index.html").write_text('<!doctype html>\n<html lang="uk">\n', encoding="utf-8")
for _name in ("theme.js", "icon.svg"):
    (WEB / _name).write_text("", encoding="utf-8")
os.environ.update({f"{role.upper()}_DB_PASSWORD": PW for role in URLS} | {f"{role.upper()}_DATABASE_URL": url for role, url in URLS.items()} | {
    "MCP_ORIGIN": MCP, "ADMIN_ORIGIN": PANEL, "MCP_TOKEN": "itToken", "WEB_DIR": str(WEB), "AGENT_LANG": "uk"})

import asyncpg  # noqa: E402
import httpx  # noqa: E402
from aiohttp import web  # noqa: E402
from mcp.server.mcpserver import Context  # noqa: E402

from reader import accounts, admin, common, courier, mcp_server as M, oauth  # noqa: E402
from reader.config import cfg  # noqa: E402

CLIENT, CALLBACK = "https://chat.example/oauth/client.json", "https://chat.example/connector/callback"
CODER = "https://code.example/client"   # a program on the computer of the owner
VERIFIER = "v" * 50
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
SITES = {CLIENT: {"client_id": CLIENT, "client_name": "Чат\u202e", "redirect_uris": [CALLBACK, "https://chat.example/other"],
                  "token_endpoint_auth_method": "private_key_jwt"},   # as ChatGPT has it, which can do without as well
         CODER: {"client_id": CODER, "client_name": "Coder", "redirect_uris": ["http://localhost/callback", "http://127.0.0.1:1234/callback"]}}


def query(**change) -> str:
    """What the browser of the owner comes to the panel with. None: left out."""
    q = {"response_type": "code", "client_id": CLIENT, "redirect_uri": CALLBACK, "code_challenge": CHALLENGE, "code_challenge_method": "S256",
         "resource": MCP + "/mcp", "state": "s&= т"} | change
    return urlencode({k: v for k, v in q.items() if v is not None})


def wrong(q: str, document=None) -> str:
    try:
        oauth.asked(q, json.dumps(document or SITES[CLIENT]))
    except oauth.Wrong as e:
        return str(e)
    raise AssertionError("allowed: " + q)


def words() -> None:
    """What may be asked, before anybody is asked about it."""
    assert f'"{oauth.AUTHORIZE}"' in (Path(__file__).parent.parent / "panel/src/main.tsx").read_text(encoding="utf-8")   # the page is drawn at that address
    it = oauth.asked(query(), json.dumps(SITES[CLIENT]))
    assert (it.client_id, it.name, it.redirect_uri, it.redirect_host, it.loopback, it.state) == (CLIENT, "Чат", CALLBACK, "chat.example", False, "s&= т"), it
    to = urlsplit(oauth.back(it, code="x"))
    assert to.netloc == "chat.example" and parse_qs(to.query) == {"code": ["x"], "state": ["s&= т"], "iss": [MCP]}, to
    assert oauth.back(oauth.asked(query(redirect_uri=CALLBACK + "?a=1", state=None), json.dumps(SITES[CLIENT] | {"redirect_uris": [CALLBACK + "?a=1"]})),
                      error="access_denied") == CALLBACK + "?a=1&error=access_denied&iss=https%3A%2F%2Fmcp.example.com"
    for change in ({"response_type": "token"}, {"response_type": None}, {"code_challenge": None}, {"code_challenge": CHALLENGE + "x"}, {"code_challenge_method": "plain"},
                   {"code_challenge_method": None}):
        assert "PKCE" in wrong(query(**change)), change
    for resource in (None, MCP, MCP + "/mcp/", MCP.upper() + "/mcp", "https://other.example/mcp"):
        assert MCP + "/mcp" in wrong(query(resource=resource)), resource
    assert "двічі" in wrong(query() + "&resource=" + MCP + "/mcp") and "двічі" in wrong(query() + "&any=1&any=2")
    assert "відповідати" in wrong(query(redirect_uri=None)) and "забагато" in wrong(query(state="s" * 4097))
    # who it is: a public site by its name, and nothing that two readers could understand differently
    for client in (None, "chat", "http://chat.example/c", "https://chat.example", "https://chat.example/", "https://chat.example:8443/c", "https://127.0.0.1/c", "https://[::1]/c",
                   "https://2130706433/c", "https://collector/c", "https://chat.example/a/../c", "https://chat.example/..", "https://chat.example/c#x", "https://a@chat.example/c",
                   "https://chat.example\\@b.example/c", "https://чат.example/c", "https://Chat.example/c", "https://chat.example/a b", "https://chat.example/" + "c" * 2000):
        assert "назвати себе" in wrong(query(client_id=client)), client
    assert oauth.host_of("https://xn--80aqu.example:443/a.b/..c/client?x=/../y") == "xn--80aqu.example"
    # the document is of that very address, has a name, and names where the answer may go
    for change in ({"client_id": CLIENT + "/"}, {"client_id": None}, {"client_name": ""}, {"client_name": "\u202e"}, {"redirect_uris": CALLBACK}):
        assert "не відповідає" in wrong(query(), SITES[CLIENT] | change), change
    for document in ("[]", "1", '"x"', "{}", "[" * 5000):
        try:
            raise AssertionError(oauth.asked(query(), document))
        except oauth.Wrong:
            pass
    for uri in (CALLBACK + "/", CALLBACK + "?a", "https://chat.example:8443/connector/callback", "http://chat.example/connector/callback", "https://evil.example/callback",
                "javascript:alert(1)", "app://callback", "http://localhost/callback"):
        assert "не назвав" in wrong(query(redirect_uri=uri)), uri
    for uri in ("http://chat.example/cb", "app://callback", "https://1.2.3.4/cb", "https://chat.example/cb#x", "https://chat.example\\@evil.example/",
                "http://localhost.evil.example/", "http://192.168.0.5/cb"):
        assert "не назвав" in wrong(query(redirect_uri=uri), SITES[CLIENT] | {"redirect_uris": [uri]}), uri   # not even when it names it
    assert oauth.asked(query(), json.dumps(SITES[CLIENT] | {"client_name": "\ud800 a\n b" + "c" * 100})).name == "a b" + "c" * 57
    # a program on his computer: at any port, the rest as it is
    for uri, ok in (("http://localhost:5555/callback", True), ("http://localhost/callback", True), ("http://127.0.0.1:5555/callback", True), ("http://[::1]:5555/callback", False),
                    ("http://localhost:5555/other", False), ("https://localhost:5555/callback", False), ("http://localhost:5555@evil.example/callback", False)):
        q = query(client_id=CODER, redirect_uri=uri)
        if ok:
            it = oauth.asked(q, json.dumps(SITES[CODER]))
            assert it.loopback and it.redirect_uri == uri and it.redirect_host == urlsplit(uri).hostname, it
        else:
            wrong(q, SITES[CODER])


async def way_out() -> None:
    """The courier: only to public addresses, by one answer of the names, and not for long."""
    asked = []

    async def names(_self, host, port=0, family=0):
        asked.append((host, family))
        return [{"hostname": host, "host": a, "port": port, "family": socket.AF_INET, "proto": 0, "flags": 0} for a in found]
    with patch.object(courier.ThreadedResolver, "resolve", names):
        for found, ok in ((["93.184.216.34"], True), (["93.184.216.34", "10.0.0.5"], False), ([], False), *(([a], False) for a in (
                "127.0.0.1", "10.250.12.10", "172.17.0.1", "192.168.0.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1", "255.255.255.255"))):
            try:
                assert [a["host"] for a in await courier.PublicOnly().resolve("a.example", 443)] == found and ok, found
            except OSError:
                assert not ok, found
    assert set(asked) == {("a.example", socket.AF_INET)}

    hits = []

    async def site(request):
        hits.append((request.path, dict(request.headers)))
        if request.path == "/slow":
            await asyncio.sleep(5)
        if request.path == "/away":
            raise web.HTTPFound("/good")
        body = {"/good": b'{"a": 1}', "/long": b'"' + b"x" * courier.DOCUMENT + b'"', "/page": b"<html>", "/bytes": b'"\xff"', "/nul": b'"\0"', "/deep": b"[" * 60000}
        return web.Response(body=body[request.path]) if request.path in body else web.Response(status=404)
    app = web.Application()
    app.router.add_get("/{x}", site)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 8097).start()
    # by a number the names are not asked, so that it can be reached here at all: host_of() lets no number through
    with patch.object(oauth, "host_of", lambda _url: "a.example"), patch.object(courier, "SECONDS", 0.5):
        assert await courier.fetch("http://127.0.0.1:8097/good") == '{"a": 1}'
        sent = {k.lower(): v for k, v in hits[-1][1].items()}
        assert sent["accept-encoding"] == "identity" and "cookie" not in sent and "authorization" not in sent, sent
        for path, why in (("nope", "кодом 404"), ("away", "кодом 302"), ("long", "задовгим"), ("page", "не є JSON"), ("bytes", "не є JSON"), ("nul", "не є JSON"),
                          ("deep", "не є JSON"), ("slow", "не відповідає")):
            try:
                raise AssertionError(await courier.fetch("http://127.0.0.1:8097/" + path))
            except oauth.Wrong as e:
                assert why in str(e), (path, str(e))
        n = len(hits)
        try:
            raise AssertionError(await courier.fetch("http://localhost:8097/good"))   # a name that leads to our own machine
        except oauth.Wrong as e:
            assert "не відповідає" in str(e) and len(hits) == n, hits[n:]
    try:
        raise AssertionError(await courier.fetch(f"https://{'a' * 64}.example/c"))   # not even a name: the courier must live on
    except oauth.Wrong as e:
        assert "не відповідає" in str(e), e
    await runner.cleanup()


class Way:
    """The way of an app: the panel, then the MCP server."""

    def __init__(self, panel: httpx.AsyncClient, http: httpx.AsyncClient) -> None:
        self.panel, self.http = panel, http

    async def post(self, path: str, body: dict) -> httpx.Response:
        return await self.panel.post("/api/apps/" + path, json=body, headers={**ME, "Origin": PANEL}, timeout=20)

    async def ask(self, **change) -> dict:
        r = await self.post("ask", {"query": query(**change)})
        assert r.status_code == 200, r.text
        return r.json()

    async def code(self, **change) -> str:
        r = await self.post("answer", {"id": (await self.ask(**change))["id"], "allow": True})
        got = parse_qs(urlsplit(r.json()["to"]).query)
        assert got["iss"] == [MCP] and got["state"] == ["s&= т"], got
        return got["code"][0]

    async def token(self, **form) -> httpx.Response:
        return await self.http.post("/oauth/token", data={k: v for k, v in form.items() if v is not None})

    async def exchange(self, code: str, **change) -> httpx.Response:
        return await self.token(**{"grant_type": "authorization_code", "code": code, "client_id": CLIENT, "redirect_uri": CALLBACK, "code_verifier": VERIFIER,
                                   "resource": MCP + "/mcp"} | change)

    async def refresh(self, token: str, **change) -> httpx.Response:
        return await self.token(**{"grant_type": "refresh_token", "refresh_token": token, "client_id": CLIENT} | change)

    async def call(self, token: str, tool: str | None = None) -> httpx.Response:
        body = {"method": "tools/call", "params": {"name": tool, "arguments": {}}} if tool else {"method": "tools/list"}
        headers = {"Accept": "application/json, text/event-stream", "Authorization": "Bearer " + token}
        return await self.http.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, **body})

    async def apps(self) -> list[dict]:
        return (await self.panel.get("/api/apps", headers=ME)).json()["apps"]


def dead(r: httpx.Response, error: str = "invalid_grant") -> None:
    assert r.status_code == 400 and r.json() == {"error": error} and r.headers["cache-control"] == "no-store", (r.status_code, r.text)


async def whole(way: Way, pool) -> None:
    """From the question of an app to its first call, and to the end of it."""
    r = await way.http.get("/.well-known/oauth-protected-resource/mcp")
    assert r.json() == (await way.http.get("/.well-known/oauth-protected-resource")).json() == {
        "resource": MCP + "/mcp", "authorization_servers": [MCP], "bearer_methods_supported": ["header"]}, r.text
    meta = (await way.http.get("/.well-known/oauth-authorization-server")).json()
    assert meta["issuer"] == MCP and meta["authorization_endpoint"] == PANEL + "/oauth/authorize" and meta["token_endpoint"] == MCP + "/oauth/token" \
        and meta["code_challenge_methods_supported"] == ["S256"] and "none" in meta["token_endpoint_auth_methods_supported"] \
        and meta["client_id_metadata_document_supported"] is meta["authorization_response_iss_parameter_supported"] is True, meta
    assert "registration_endpoint" not in meta and "scopes_supported" not in meta

    # the page is there for him alone, and what it is to show
    assert (await way.panel.get("/oauth/authorize?" + query(), headers=ME)).text.startswith("<!doctype html>")
    assert (await way.panel.get("/oauth/authorize")).status_code == 403
    assert (await way.panel.post("/api/apps/ask", json={"query": query()}, headers=ME)).status_code == 403   # not from the page
    assert (await way.panel.get("/api/apps", headers=ME)).json() == {"on": True, "url": MCP + "/mcp", "apps": []}
    await pool.execute("INSERT INTO closed_chats (chat_id) VALUES (1), (2); INSERT INTO direct_chats (chat_id) VALUES (2), (3); "
                       "INSERT INTO owner_settings (key, value) VALUES ('tg_writes', 'self')")
    asked = await way.ask()
    assert asked.pop("id") and asked == {"name": "Чат", "host": "chat.example", "to": "chat.example", "loopback": False, "closed": 2, "chosen": None,
                                         "accounts": [{"title": await pool.fetchval("SELECT title FROM core.account_titles"), "writes": "self", "direct": 1}]}, asked
    # while agents see only what he has chosen, an app gets no more, whatever else he has allowed
    await pool.execute("INSERT INTO dialogs (id, title, kind) VALUES (1, 'Архів', 'group'), (3, 'Склад', 'group'), (4, 'Дім', 'group'); "
                       "INSERT INTO chosen_only (one) VALUES (true); INSERT INTO chosen_chats (chat_id, title) VALUES (1, 'Архів'), (4, 'Дім')")
    asked = await way.ask()
    assert (asked["chosen"], asked["closed"], asked["accounts"][0]["direct"]) == (1, 2, 0), asked
    await pool.execute("DELETE FROM chosen_only; DELETE FROM chosen_chats; DELETE FROM dialogs WHERE id IN (1, 3, 4)")
    # the same in two pages, or in one opened again: neither takes the answer away from the other
    with patch.object(admin, "APP_SEC", 2):
        async def later() -> dict:
            await asyncio.sleep(0.1)
            return await way.ask()
        one, two = await asyncio.gather(way.ask(), later())
        assert one["id"] != two["id"] and one["host"] == two["host"]
    asked = await way.ask(client_id=CODER, redirect_uri="http://localhost:5555/callback")
    assert (asked["name"], asked["host"], asked["to"], asked["loopback"]) == ("Coder", "code.example", "localhost", True), asked
    for change, why in (({"resource": None}, MCP + "/mcp"), ({"client_id": "https://nobody.example/c"}, "не відповідає"),
                        ({"redirect_uri": "https://evil.example/"}, "не назвав")):
        r = await way.post("ask", {"query": query(**change)})
        assert r.status_code == 400 and why in r.json()["error"], r.text
    with patch.object(admin, "APP_SEC", 0.5), patch.object(courier, "answer", lambda *_a: asyncio.sleep(0)):
        r = await way.post("ask", {"query": query()})
        assert r.status_code == 400 and "courier" in r.json()["error"], r.text   # what it has said before is not taken for an answer
    await pool.execute("UPDATE core.app_clients SET asked_at = now() - interval '2 minutes'")
    await way.ask()
    assert await pool.fetchval("SELECT array_agg(client_id) FROM core.app_clients") == [CLIENT]   # what nobody waits for goes away
    for path, body in (("ask", {}), ("ask", {"query": 1}), ("ask", []), ("answer", {"id": "x"}), ("answer", {"id": "x", "allow": 1}), ("answer", {"id": 1, "allow": True})):
        assert (await way.post(path, body)).status_code == 400, (path, body)

    # no: the app is told so, nothing is written. One answer to one question, and not after its time
    it = (await way.ask())["id"]
    to = urlsplit((await way.post("answer", {"id": it, "allow": False})).json()["to"])
    assert f"{to.scheme}://{to.netloc}{to.path}" == CALLBACK and parse_qs(to.query) == {"error": ["access_denied"], "state": ["s&= т"], "iss": [MCP]}, to
    assert (await way.post("answer", {"id": it, "allow": True})).status_code == 409
    it = (await way.ask())["id"]
    with patch.object(admin, "ASK_SEC", 0):
        assert (await way.post("answer", {"id": it, "allow": True})).status_code == 409
    assert await pool.fetchval("SELECT count(*) FROM core.app_grants") == 0 == await pool.fetchval("SELECT count(*) FROM audit")
    it = (await way.ask())["id"]
    got = sorted(await asyncio.gather(*(way.post("answer", {"id": it, "allow": True}) for _ in range(3))), key=lambda r: r.status_code)
    assert [r.status_code for r in got] == [200, 409, 409] and await pool.fetchval("SELECT count(*) FROM core.app_grants") == 1, [r.text for r in got]
    r = await way.exchange(parse_qs(urlsplit(got[0].json()["to"]).query)["code"][0])
    assert r.status_code == 200, r.text   # the code he was sent away with is the one that works
    await pool.execute("DELETE FROM core.app_grants; DELETE FROM audit")

    # yes: the code is changed for tokens, once
    code = await way.code()
    assert await way.apps() == []   # it has not come for them yet
    assert await pool.fetchval("SELECT text FROM audit") == 'адмінка, застосунок chat.example ("Чат"): підключено'
    assert await pool.fetchval("SELECT expires_at - now() < interval '2 minutes' FROM core.app_tokens")
    dead(await way.exchange(code, grant_type="password"), "unsupported_grant_type")
    dead(await way.exchange(code, resource=MCP), "invalid_target")
    dead(await way.token(grant_type="authorization_code"), "invalid_request")
    dead(await way.token(), "invalid_request")
    dead(await way.http.post("/oauth/token", json={"grant_type": "authorization_code"}), "invalid_request")
    twice = {"content": "grant_type=refresh_token&grant_type=refresh_token", "headers": {"Content-Type": "application/x-www-form-urlencoded"}}
    dead(await way.http.post("/oauth/token", **twice), "invalid_request")
    r = await way.exchange(code)
    first = r.json()
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store" and (first["token_type"], first["expires_in"]) == ("Bearer", 3600), r.text
    dead(await way.exchange(code))
    (app,), key = await way.apps(), first["access_token"]
    assert (app["host"], app["name"]) == ("chat.example", "Чат") and app["used_at"] and app["connected_at"], app

    # it sees what the owner's own key does, and the call knows whose it is
    r, own = await way.call(key), await way.call("itToken")
    assert r.status_code == 200 and r.json() == own.json(), r.text[:300]
    assert (await way.call(key, "who_calls")).json()["result"]["content"][0]["text"] == str(app["id"])
    assert (await way.call("itToken", "who_calls")).json()["result"]["content"][0]["text"] == "None"
    for bad in (first["refresh_token"], key + "0", key[:-1], "tga_", ""):
        r = await way.call(bad)
        assert r.status_code == 401 and r.json() == {"error": "unauthorized"}, bad
    # a file is taken from the owner's own key alone: that one is refused here only for want of the level
    sent = [await way.http.post("/upload", content=b"x", headers={"Authorization": "Bearer " + k}) for k in (key, "itToken")]
    assert [r.status_code for r in sent] == [401, 403] and await pool.fetchval("SELECT count(*) FROM outgoing") == 0, [r.text for r in sent]
    stored = str([tuple(r) for r in await pool.fetch("SELECT * FROM core.app_tokens")])
    assert not any(x in stored for x in (key, first["refresh_token"], code)), stored

    # last used: not at every call
    await pool.execute("UPDATE core.app_grants SET used_at = now() - interval '4 minutes'")
    was = await pool.fetchval("SELECT used_at FROM core.app_grants")
    await way.call(key)
    assert await pool.fetchval("SELECT used_at FROM core.app_grants") == was
    await pool.execute("UPDATE core.app_grants SET used_at = now() - interval '6 minutes'")
    await way.call(key)
    assert await pool.fetchval("SELECT used_at > now() - interval '1 minute' FROM core.app_grants")

    # revoked in the panel: the very next call is refused, the refresh token too
    assert (await way.post("0/revoke", {})).status_code == 404
    assert (await way.post(f"{app['id']}/revoke", {})).status_code == 200 and await way.apps() == []
    assert (await way.call(key)).status_code == 401
    dead(await way.refresh(first["refresh_token"]))
    assert await pool.fetchval("SELECT text FROM audit ORDER BY id DESC LIMIT 1") == 'адмінка, застосунок chat.example ("Чат"): відкликано'
    # what he has done himself the bot does not tell him; that a code came twice it does
    line, = [r["text"] for r in await pool.fetch("SELECT text FROM audit WHERE sent_at IS NULL")]
    assert "двічі" in line, line


async def exchanges(way: Way, pool) -> None:
    """A code that came to somebody else is of no use to him, nor to anybody after him."""
    for change in ({"code_verifier": "w" * 50}, {"code_verifier": None}, {"client_id": CODER}, {"client_id": None}, {"redirect_uri": "https://chat.example/other"}):
        code = await way.code()
        dead(await way.exchange(code, **change))
        dead(await way.exchange(code))
        assert await pool.fetchval("SELECT count(*) FROM core.app_grants") == 0, change
    assert (await way.exchange(await way.code(), redirect_uri=None, resource=None)).status_code == 200   # as OAuth 2.1 has it
    code = await way.code()
    await pool.execute("UPDATE core.app_tokens SET expires_at = now() WHERE kind = 'code'")
    dead(await way.exchange(code))
    # the port of a program is another every time, and it is that one it has to repeat
    asked = {"client_id": CODER, "redirect_uri": "http://localhost:5555/callback"}
    dead(await way.exchange(await way.code(**asked), client_id=CODER, redirect_uri="http://localhost:5556/callback"))
    assert (await way.exchange(await way.code(**asked), **asked)).status_code == 200
    # two at once: one gets it
    code = await way.code()
    got = await asyncio.gather(*(way.exchange(code) for _ in range(5)))
    assert sorted(r.status_code for r in got) == [200, 400, 400, 400, 400], [r.text for r in got]
    # connected again from the same place: what it had before is over. The other app stays
    old = next(r for r in got if r.status_code == 200).json()
    new = (await way.exchange(await way.code())).json()
    assert (await way.call(old["access_token"])).status_code == 401 and (await way.call(new["access_token"])).status_code == 200
    apps = await way.apps()
    assert [a["host"] for a in apps] == ["chat.example", "code.example"]
    assert (await way.call(new["access_token"], "who_calls")).json()["result"]["content"][0]["text"] == str(apps[0]["id"]) != "1"


async def refreshing(way: Way, pool) -> None:
    async def told() -> list[str]:
        return [r["text"] for r in await pool.fetch("DELETE FROM audit WHERE sent_at IS NULL RETURNING text")]
    await told()
    one = (await way.exchange(await way.code())).json()
    dead(await way.refresh(one["access_token"]))
    dead(await way.refresh(one["refresh_token"], resource="https://other.example/mcp"), "invalid_target")
    two = (await way.refresh(one["refresh_token"], resource=MCP + "/mcp")).json()
    assert len({one["access_token"], one["refresh_token"], two["access_token"], two["refresh_token"]}) == 4
    assert (await way.call(one["access_token"])).status_code == (await way.call(two["access_token"])).status_code == 200   # calls on the way are not cut
    # at once by two workers: one gets the new pair, the app stays, and the owner hears of it
    got = await asyncio.gather(*(way.refresh(two["refresh_token"]) for _ in range(2)))
    assert sorted(r.status_code for r in got) == [200, 400], [r.text for r in got]
    three = next(r for r in got if r.status_code == 200).json()
    line, = await told()
    assert 'застосунок chat.example ("Чат")' in line and "двічі" in line, line
    assert (await way.call(three["access_token"])).status_code == 200
    # later it is a copy: whoever has it, the app is cut off
    await pool.execute("UPDATE core.app_tokens SET used_at = now() - interval '61 seconds' WHERE used_at IS NOT NULL")
    dead(await way.refresh(two["refresh_token"]))
    line, = await told()
    assert "відключено" in line, line
    dead(await way.refresh(three["refresh_token"]))
    assert (await way.call(three["access_token"])).status_code == 401 and not await told()
    # of another client
    one = (await way.exchange(await way.code())).json()
    dead(await way.refresh(one["refresh_token"], client_id=CODER))
    assert (await way.call(one["access_token"])).status_code == 401
    # their time: an hour and 60 days; what is over goes away with the next pair, whoever gets it
    one = (await way.exchange(await way.code())).json()
    left = {r["kind"]: r["left"] for r in await pool.fetch("SELECT kind, round(extract(epoch FROM expires_at - now()) / 3600) AS left FROM core.app_tokens t "
                                                           "JOIN core.app_grants g ON g.id = grant_id WHERE client_id = $1 AND t.used_at IS NULL", CLIENT)}
    assert left == {"access": 1, "refresh": 1440}, left
    async with pool.acquire() as con:   # the same where the clocks are changed tomorrow, and back in a hundred days
        t = con.transaction()
        await t.start()
        await con.execute("SELECT set_config('TimeZone', 'AAA0BBB,J' || ($1::int + 1) || ',J' || (($1::int + 100) % 365 + 1), true)", date.today().timetuple().tm_yday % 365)
        new = await oauth.issue(con, await con.fetchval("SELECT id FROM core.app_grants WHERE client_id = $1", CLIENT))
        assert await con.fetchval("SELECT extract(epoch FROM expires_at - now()) / 3600 FROM core.app_tokens WHERE hash = $1", oauth._hash(new["refresh_token"])) == 1440
        await t.rollback()
    await pool.execute("UPDATE core.app_tokens SET expires_at = now() WHERE kind = 'access'")
    assert (await way.call(one["access_token"])).status_code == 401
    assert (await way.refresh(one["refresh_token"], client_id=None)).status_code == 200
    assert await pool.fetchval("SELECT count(*) FROM core.app_tokens t JOIN core.app_grants g ON g.id = grant_id WHERE client_id = $1 AND expires_at <= now()",
                               CLIENT) == 0
    await pool.execute("UPDATE core.app_tokens SET expires_at = now() WHERE grant_id = (SELECT id FROM core.app_grants WHERE client_id = $1)", CODER)
    new = (await way.exchange(await way.code())).json()
    assert await pool.fetchval("SELECT array_agg(client_id) FROM core.app_grants") == [CLIENT]
    # another address of the server: nothing given for the old one works
    with patch.object(oauth, "RESOURCE", "https://moved.example.com/mcp"):
        assert await way.apps() == []
        dead(await way.token(grant_type="refresh_token", refresh_token=new["refresh_token"]))
        assert (await way.call(new["access_token"])).status_code == 401
    restarted()
    assert (await way.call(new["access_token"])).status_code == 200
    # the app says goodbye by either token; whatever else it says, it learns nothing
    for form in ({"token": "x"}, {}, {"token": new["refresh_token"], "token_type_hint": "refresh_token"}):
        r = await way.http.post("/oauth/revoke", data=form or {"a": "b"})
        assert r.status_code == 200 and r.content == b"" and r.headers["cache-control"] == "no-store", r.text
    assert (await way.call(new["access_token"])).status_code == 401 and await pool.fetchval("SELECT count(*) FROM core.app_grants") == 0


def restarted() -> None:
    """The MCP server knows of no token any more, as after `docker compose up`."""
    oauth._known.clear()
    oauth._looked = float("-inf")


async def trouble(way: Way, pool) -> None:
    """The database is away: the app must not think that it was cut off. And made-up keys do not each go to the database."""
    key = (await way.exchange(await way.code())).json()
    away = accounts.Pools(URLS["mcp"].replace(PW, "wrong"), 1, tries=1)
    with patch.object(M.scope, "pools", away):
        for r in (await way.call(key["access_token"]), await way.refresh(key["refresh_token"])):
            assert r.status_code == 503, (r.status_code, r.text)
        restarted()
        for _ in range(2):
            assert (await way.call(key["access_token"])).status_code == 503
    await away.close()
    # no account of Telegram is on: an app may be connected and revoked all the same
    await pool.execute("UPDATE core.accounts SET enabled = false")
    assert (await way.ask())["accounts"] == [] and len(await way.apps()) == 1
    await pool.execute("UPDATE core.accounts SET enabled = true")
    assert (await way.call(key["access_token"])).status_code == 200 == (await way.refresh(key["refresh_token"])).status_code
    looked = []

    def counted(real):
        async def ask(con, q, *a, **k):
            if "core.app_tokens" in q:
                looked.append(q)
            return await real(con, q, *a, **k)
        return ask

    async def flood(n: int) -> list[int]:
        """The status of every answer: made-up keys, each another one, all at once, and the true one among them."""
        keys = [f"tga_{len(looked)}{i:042}" for i in range(n)]
        return [r.status_code for r in await asyncio.gather(*(way.call(k) for k in (*keys, key["access_token"])))]
    with patch.object(asyncpg.Connection, "fetchrow", counted(asyncpg.Connection.fetchrow)), \
            patch.object(asyncpg.Connection, "fetch", counted(asyncpg.Connection.fetch)), patch.object(oauth, "LOOK", 60):
        restarted()
        assert await flood(50) == [401] * 50 + [200] and len(looked) == 2, looked   # what there is, once for them all, and the true one
        assert await flood(50) == [401] * 50 + [200] and len(looked) == 3, looked
        # one that is over is looked for once more, not every time
        await pool.execute("UPDATE core.app_tokens SET expires_at = now() WHERE kind = 'access'")
        assert [(await way.call(key["access_token"])).status_code for _ in range(3)] == [401] * 3 and len(looked) == 4, looked
        with patch.object(oauth, "LOOK", 0):
            await way.call("tga_" + "m" * 43)
        assert len(looked) == 5, looked
    # what is over does not stay in memory, though nobody comes with it any more
    now = time.monotonic()
    oauth._known.update({b"over": now - 1, b"alive": now + 60})
    new = (await way.refresh((await way.exchange(await way.code())).json()["refresh_token"])).json()["access_token"]
    assert b"over" not in oauth._known and {b"alive", oauth._hash(new)} <= oauth._known.keys() and max(oauth._known.values()) <= time.monotonic() + 3600, oauth._known
    del oauth._known[b"alive"]


async def locked_out() -> None:
    """An .env of an older version has no password for the courier: the log names it, and does not blame the database."""
    said = []
    for error in (asyncpg.InvalidPasswordError("x"), ConnectionRefusedError()):
        job = AsyncMock(side_effect=error)
        with patch.object(courier.log, "warning", lambda text, *a: said.append(text % a)), \
                patch.object(courier.asyncio, "sleep", AsyncMock(side_effect=asyncio.CancelledError)), contextlib.suppress(asyncio.CancelledError):
            await courier._again(job, None, 1)
    assert "COURIER_DB_PASSWORD" in said[0] and "away" not in said[0] and "away" in said[1] and len(said) == 2, said


async def main() -> None:
    words()
    await way_out()
    await locked_out()
    # before there is anything: the courier waits for the collector to make its role, as after `docker compose up`
    with patch.object(courier, "fetch", lambda url: site(url)):
        bringing = asyncio.create_task(courier.run_courier(0.05))
        with patch.object(asyncio, "sleep", lambda _s, real=asyncio.sleep: real(0.05)):
            await asyncio.sleep(1)
            pool = await common.connect_db()
            await asyncio.sleep(1)

        @M.mcp.tool()
        async def who_calls(ctx: Context) -> str:
            return str(ctx.request_context.request.state.app)
        started = []
        with patch.object(M.uvicorn, "run", lambda app, **_kw: started.append(app)):
            M.main()
        server, = started
        runner = web.AppRunner(admin.build_app({"owner@example.com"}, PANEL))
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 8099).start()
        async with server.router.lifespan_context(server), httpx.AsyncClient(base_url="http://127.0.0.1:8099") as panel, \
                httpx.AsyncClient(transport=httpx.ASGITransport(app=server, raise_app_exceptions=False), base_url="http://mcp") as http:
            way = Way(panel, http)
            for check in (whole, exchanges, refreshing, trouble):
                await check(way, pool)
                print(check.__name__, "ok")
            # off: nothing of it is there
            key = (await way.exchange(await way.code())).json()["access_token"]
            assert (await way.call(key)).status_code == 200
            with patch.object(cfg, "mcp_origin", ""):
                assert (await panel.get("/api/apps", headers=ME)).json()["on"] is False
                assert "/oauth/authorize" not in admin.load_pages(WEB)
                assert (await way.post("ask", {"query": query()})).status_code == 400
                assert (await way.call(key)).status_code == 401 and (await way.call("itToken")).status_code == 200
        bringing.cancel()
        await runner.cleanup()
    print("oauth checks passed")


async def site(url: str) -> str:
    if url not in SITES:
        raise oauth.Wrong("nobody.example не відповідає")
    return json.dumps(SITES[url])


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
