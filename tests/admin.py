"""The web panel against a real, EMPTY Postgres named "reader": who enters, what the role can read, the switch, several
accounts, and signing in through a stand-in for the connector.

    DATABASE_URL=postgresql://reader:pw@localhost:5432/reader python tests/admin.py
"""
import asyncio
import json
import io
import logging
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

OWNER = os.environ["DATABASE_URL"]
PW = "itAdm1234567890ab"
ADMIN = f"postgresql://admin_app:{PW}@{urlsplit(OWNER).hostname}:{urlsplit(OWNER).port or 5432}/reader"
os.environ.update({"ADMIN_DB_PASSWORD": PW, "ADMIN_DATABASE_URL": ADMIN, "READ_FOLDERS": "Work", "WORK_FOLDERS": "Work,Clients"})
# a stand-in for the built pages: the real ones are made in the image (Dockerfile). path: (file, its content type)
PAGES = {"/": ("index.html", "text/html; charset=utf-8"), "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
         "/icon.svg": ("icon.svg", "image/svg+xml; charset=utf-8"),
         "/assets/index-a1.js": ("assets/index-a1.js", "text/javascript; charset=utf-8"),
         "/assets/index-b2.css": ("assets/index-b2.css", "text/css; charset=utf-8"),
         "/assets/geist-c3.woff2": ("assets/geist-c3.woff2", "font/woff2")}
WEB = Path(tempfile.mkdtemp())
(WEB / "assets").mkdir()
for _name, _ in PAGES.values():
    (WEB / _name).write_bytes(b"\x00\xff " + _name.encode())
(WEB / "index.html").write_text('<script src="/theme.js"></script><script src="/assets/index-a1.js"></script>', encoding="utf-8")
(WEB / "notes.txt").write_text("not a page", encoding="utf-8")
os.environ["WEB_DIR"] = str(WEB)

import asyncpg  # noqa: E402
import httpx  # noqa: E402
from aiohttp import web  # noqa: E402

from reader import admin, common, confirm, journal, outgoing, permits, schema, settings, sight  # noqa: E402
from reader.config import cfg  # noqa: E402

ORIGIN, ME = "https://panel.test", {"Remote-Email": "Owner@Example.com"}
FOLDER, FRIEND, RARE, NAMED = -1001, 11, 12, 13
CONNECTOR, TOKEN, PASSWORD = "http://127.0.0.1:8098", "itConnectorToken123", "Secret-2fa pass"


async def main() -> None:
    pool = await common.connect_db()
    now = datetime.now(timezone.utc)
    await pool.executemany("INSERT INTO dialogs (id, title, kind, folders, last_date) VALUES ($1,$2,$3,$4,now())", [
        (FOLDER, "Робочий", "supergroup", ["Work"]), (FRIEND, "Друг", "user", []), (RARE, "Рідко", "user", []),
        (NAMED, "Названий", "user", ["Clients"]), (777000, "Telegram", "user", [])])
    await pool.executemany("INSERT INTO chats (id, title, kind, enabled) VALUES ($1,$2,$3,true)",
                           [(FOLDER, "Робочий", "supergroup"), (RARE, "Рідко", "user"), (NAMED, "Названий", "user")])
    await pool.execute("INSERT INTO chat_rules (chat_id, mode, note) VALUES ($1,'include','регулярне спілкування, 18.12'), "
                       "($2,'include','за проханням')", RARE, NAMED)
    await pool.execute("INSERT INTO activity (chat_id, days30, capped) VALUES ($1, 8, true)", FRIEND)
    await pool.executemany("INSERT INTO messages (chat_id, msg_id, date, text) VALUES ($1,$2,$3,'таємний текст')",
                           [(RARE, i, now - timedelta(days=i)) for i in (1, 2, 3)])
    await common.set_state(pool, "heartbeat", now.isoformat())
    await common.set_state(pool, "problems", "[]")
    await common.set_state(pool, "alert:collector", "секрет")

    # the role: counts yes, texts, senders and other state no; the journal and the decisions are read, never rewritten
    con = await asyncpg.connect(ADMIN)
    assert await con.fetchval("SELECT count(*) FROM messages") == 3
    for q in ("SELECT text FROM messages", "SELECT sender_name FROM messages", "SELECT media_name FROM messages",
              "SELECT * FROM messages", "SELECT * FROM state", "UPDATE audit SET text = ''", "DELETE FROM audit", "SELECT * FROM people",
              "DELETE FROM decisions", "INSERT INTO decisions (decided_on, topic, text) VALUES (now(), 'a', 'b')", "SELECT sender_id FROM messages", "SELECT dept FROM directory", "SELECT * FROM doc_rows", "SELECT * FROM tool_calls", "SELECT value FROM secrets", "UPDATE secrets SET hint = ''", "SELECT recognized FROM messages", "SELECT * FROM recognition", "SELECT text FROM v_messages",
              "SELECT sealed FROM core.sessions", "SELECT id FROM core.logins",
              "INSERT INTO core.logins (user_id, tg_id) VALUES (1, 1)", "UPDATE core.accounts SET enabled = false",
              "DELETE FROM messages", "UPDATE chats SET enabled = false", "INSERT INTO state VALUES ('a','b')"):
        try:
            await con.execute(q)
        except asyncpg.InsufficientPrivilegeError:
            continue
        raise AssertionError("allowed: " + q)
    await con.close()

    # the gateway stands in the same network, and whoever takes it over knows whom to name: its address is let nowhere
    for at, code in (("127.0.0.1", 403), ("10.203.14.10", 200)):
        runner = web.AppRunner(admin.build_app({"owner@example.com"}, ORIGIN, CONNECTOR, TOKEN, gateway=at))
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 8099).start()
        async with httpx.AsyncClient(base_url="http://127.0.0.1:8099", headers=ME) as c:
            for path in ("/", "/api/status", "/api/accounts"):
                assert (await c.get(path)).status_code == code, (at, path)
            assert (await c.get("/healthz")).status_code == 200
        await runner.cleanup()

    runner = web.AppRunner(admin.build_app({"owner@example.com"}, ORIGIN, CONNECTOR, TOKEN))
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 8099).start()
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8099") as c:
        for path in (*PAGES, "/api/accounts", "/api/status", "/api/chats", "/api/settings"):
            assert (await c.get(path)).status_code == 403, path
            assert (await c.get(path, headers={"Remote-Email": "x@y.z"})).status_code == 403, path
            assert (await c.get(path, headers=[("Remote-Email", "owner@example.com"), ("Remote-Email", "x@y.z")])).status_code == 403
            r = await c.get(path, headers=ME)
            assert r.status_code == 200 and "default-src 'none'" in r.headers["content-security-policy"], (path, r.text)
            asset = path.startswith("/assets/")
            assert r.headers["cache-control"] == ("private, max-age=31536000, immutable" if asset else "no-store"), path
            csp = dict(x.strip().split(" ", 1) for x in r.headers["content-security-policy"].split(";"))
            assert csp["font-src"] == csp["script-src"] == csp["style-src"] == "'self'", csp
            assert r.headers["x-content-type-options"] == "nosniff" and r.headers["referrer-policy"] == "no-referrer"
            assert (await c.get(path)).headers["cache-control"] == "no-store", path   # a refusal is never kept
            if path in PAGES:
                assert r.headers["content-type"] == PAGES[path][1] and r.content == (WEB / PAGES[path][0]).read_bytes(), path
        # smaller on the way, the fonts already are; the same content after unpacking
        for path in (*PAGES, "/api/chats", "/api/settings"):
            plain, packed = [await c.get(path, headers={**ME, "Accept-Encoding": e}) for e in ("identity", "gzip")]
            assert "content-encoding" not in plain.headers, path
            assert packed.headers.get("content-encoding") == (None if path.endswith(".woff2") else "gzip"), path
            assert packed.content == plain.content and packed.headers["content-security-policy"], path
        # only the files of the build, whatever the address says
        for path in ("/nope", "/index.html", "/notes.txt", "/assets/", "/assets/nope.js", "/assets/../notes.txt",
                     "/assets/%2e%2e/notes.txt", "/assets/..%2fnotes.txt", "/assets//etc/passwd"):
            r = await c.get(path, headers=ME)
            assert r.status_code == 404 and r.headers["cache-control"] == "no-store", path
        # a missing or half-made build: an error that says so, not blank pages
        for folder, gone in ((WEB, "index.html"), (WEB, "theme.js"), (WEB, "assets/index-a1.js"), (WEB / "nowhere", "index.html")):
            if folder == WEB:
                (WEB / gone).rename(WEB / "gone")
            try:
                admin.load_pages(folder)
            except SystemExit as e:
                assert gone in str(e) and "npm run build" in str(e), e
            else:
                raise AssertionError("started without " + gone)
            if folder == WEB:
                (WEB / "gone").rename(WEB / gone)
        # the page is told the language of the server, here Ukrainian (tests/english.py has the other one)
        page = (WEB / "index.html").read_bytes()
        for lang in (b"uk", b"en"):
            (WEB / "index.html").write_bytes(b'<!doctype html>\n<html lang="%s">\n' % lang + page)
            assert admin.load_pages(WEB)["/"][0] == b'<!doctype html>\n<html lang="uk">\n' + page, lang
        (WEB / "index.html").write_bytes(page)
        got = (await c.get("/api/status", headers=ME)).json()
        assert got["messages"] == 3 and got["problems"] == []
        await common.set_state(pool, "media:skipped", '["-1001", "-1002"]')
        got = (await c.get("/api/status", headers=ME)).json()["problems"]
        assert len(got) == 1 and "-1001, -1002" in got[0], got
        await pool.execute("DELETE FROM state WHERE key = 'media:skipped'")
        await common.set_state(pool, "problems", '["чат \\u202Eх: не читається"]')   # the title of a chat is in it
        assert (await c.get("/api/status", headers=ME)).json()["problems"] == ["чат х: не читається"]
        await common.set_state(pool, "problems", "[]")

        async def chats():
            r = await c.get("/api/chats", headers=ME)
            assert "таємний" not in r.text and "секрет" not in r.text
            return {int(x["id"]): x for x in r.json()["chats"]}

        async def flip(cid, body, **h):
            return await c.post(f"/api/chats/{cid}", json=body, headers={**ME, "Origin": ORIGIN, **h})
        # a name that turns the text around it, and a chat with messages every hour: a month is 30 dates, not 31
        await pool.execute("UPDATE dialogs SET title = E'Дру\\u202Eг\\u2066' WHERE id = $1", FRIEND)
        await pool.execute("INSERT INTO messages (chat_id, msg_id, date) SELECT $1, 1000 + i, now() - i * interval '1 hour' "
                           "FROM generate_series(0, 960) i", FOLDER)
        got = await chats()
        assert got[FRIEND]["title"] == "Друг" and got[FOLDER]["days"] == 30, (got[FRIEND]["title"], got[FOLDER]["days"])
        await pool.execute("DELETE FROM messages WHERE chat_id = $1", FOLDER)
        got = await chats()
        assert 777000 not in got
        assert got[FRIEND]["hint"] == "add" and got[NAMED]["hint"] is None
        # its history is still being read: a few stored days say nothing yet about how often they talk
        assert (got[RARE]["done"], got[RARE]["hint"]) == (False, None)
        await pool.execute("UPDATE chats SET synced_msg_id = 3 WHERE id = $1", RARE)
        await pool.execute("UPDATE chats SET backfill_done = false WHERE id = $1", RARE)
        assert (await chats())[RARE]["hint"] is None
        await pool.execute("UPDATE chats SET backfill_done = true WHERE id = $1", RARE)
        got = await chats()
        assert (got[RARE]["done"], got[RARE]["hint"]) == (True, "drop")
        assert got[FOLDER]["saved"] and got[FOLDER]["in_folder"] and got[RARE]["days"] in (3, 4)

        assert (await flip(FRIEND, {"save": True}, Origin="https://evil.test")).status_code == 403
        assert (await c.post(f"/api/chats/{FRIEND}", content='{"save":true}', headers={**ME, "Origin": ORIGIN})).status_code == 403
        assert (await flip(777000, {"save": True})).status_code == 404
        assert (await flip(FRIEND, {"save": "yes"})).status_code == 400
        assert await pool.fetchval("SELECT count(*) FROM chat_rules") == 2

        async def rule(cid):
            return await pool.fetchval("SELECT mode FROM chat_rules WHERE chat_id = $1", cid)
        assert (await flip(FRIEND, {"save": True, "regular": True})).status_code == 200
        assert await rule(FRIEND) == "include" and (await chats())[FRIEND]["pending"]
        assert (await flip(FRIEND, {"save": False})).status_code == 200 and await rule(FRIEND) is None
        assert (await flip(FOLDER, {"save": False})).status_code == 200 and await rule(FOLDER) == "exclude"
        assert (await chats())[FOLDER]["saved"] is False
        assert (await flip(FOLDER, {"save": True})).status_code == 200 and await rule(FOLDER) is None
        assert await pool.fetchval("SELECT value FROM state WHERE key = 'rules_changed'") == "1"
        assert await pool.fetchval("SELECT count(*) FROM audit WHERE sent_at IS NOT NULL") == 4
        # people: known and not yet known ones, the owner himself is not offered
        await pool.execute("INSERT INTO people (id, name, username) VALUES (50,'Нова людина','newone'), (51,'Я',NULL), (52,'Є вже','known')")
        await pool.execute("INSERT INTO directory (username, name, role) VALUES ('Known', 'Є вже', 'байєр')")
        await common.set_state(pool, "me", '{"id": 51, "name": "Я"}')
        await pool.executemany("INSERT INTO messages (chat_id, msg_id, date, sender_id, text) VALUES ($1,$2,now(),$3,'таємний')",
                               [(FOLDER, 100 + i, s) for i, s in enumerate((50, 50, 51, 52))])
        async def persons():
            r = await c.get("/api/people", headers=ME)
            assert r.status_code == 200 and "таємний" not in r.text, r.text
            return {p["name"]: p for p in r.json()["people"]}

        async def put(body):
            return await c.post("/api/people", json=body, headers={**ME, "Origin": ORIGIN})
        ps = await persons()
        assert set(ps) == {"Нова людина", "Є вже"} and ps["Нова людина"]["id"] is None and ps["Нова людина"]["n"] == 2
        assert ps["Є вже"]["person_id"] == "52" and ps["Є вже"]["n"] == 1
        assert not any("dept" in p or p["groups"] for p in ps.values()), ps
        new = {**ps["Нова людина"], "name": "Нова", "role": "закупівлі", "groups": ["Іграшки", " Apple  UA ", "apple ua"], "team": True}
        assert (await c.get("/api/people")).status_code == 403
        assert (await put({**new, "role": "х" * 81})).status_code == 400 and (await put({**new, "name": " "})).status_code == 400
        assert (await put({**new, "team": "так"})).status_code == 400 and (await put({"id": 1})).status_code == 400
        assert (await put({**new, "person_id": "999"})).status_code == 409
        assert (await put(new)).status_code == 200 and (await put(new)).status_code == 409   # the second time: already there
        one = (await persons())["Нова"]
        assert one["role"] == "закупівлі" and one["team"] and one["id"] and one["username"] == "newone"
        # groups that did not exist are made with the person; the list is the whole one; an empty group stays, with a count
        assert one["groups"] == ["Apple UA", "Іграшки"], one
        told = await pool.fetchval("SELECT text FROM audit WHERE sent_at IS NOT NULL ORDER BY id DESC LIMIT 1")
        assert 'групи "Apple UA, Іграшки"' in told and "відділ" not in told, told

        async def counted():
            return [(g["name"], g["count"]) for g in (await c.get("/api/people", headers=ME)).json()["groups"]]
        assert await counted() == [("Apple UA", 1), ("Іграшки", 1)]
        r = await put({**one, "groups": ["іграшки", "Склад"]})
        assert r.status_code == 200, r.text
        assert (await persons())["Нова"]["groups"] == ["Склад", "Іграшки"] and await counted() == [("Apple UA", 0), ("Склад", 1), ("Іграшки", 1)]
        for bad in ("Склад", None, [""], [" \u200b"], ["а" * 61], [5], [f"г{i}" for i in range(21)], {"Склад": 1}):
            r = await put({**one, "groups": bad})
            assert r.status_code == 400 and (await persons())["Нова"]["groups"] == ["Склад", "Іграшки"], (bad, r.text)
        assert (await put({k: v for k, v in one.items() if k != "groups"})).status_code == 400
        # a person who is not there: the group named with him is not made either
        assert (await put({**one, "id": 999, "groups": ["Нічия"]})).status_code == 409 and len(await counted()) == 3
        # a window opened before somebody else's change: only what was changed in it is saved
        mine = (await persons())["Нова"]
        assert (await put({**mine, "note": "веде склад", "groups": ["Склад", "Іграшки", "Apple UA"]})).status_code == 200
        r = await put({**mine, "role": "логіст", "groups": ["склад", "Нова група"], "was": mine})   # Іграшки out, Нова група in
        assert r.status_code == 200, r.text
        got = (await persons())["Нова"]
        assert (got["role"], got["note"], got["groups"]) == ("логіст", "веде склад", ["Apple UA", "Нова група", "Склад"]), got
        await pool.execute("DELETE FROM people_groups WHERE name = 'Нова група'")
        r = await put({**got, "alert": True, "was": got})   # the group is not made again
        got = (await persons())["Нова"]
        assert r.status_code == 200 and got["alert"] and got["groups"] == ["Apple UA", "Склад"], (r.text, got)
        for bad in (5, [], {"groups": "Склад"}, {"groups": [5]}):
            assert (await put({**got, "was": bad})).status_code == 400, bad
        r = await put({**got, "groups": [f"г{i}" for i in range(20)], "was": {**got, "groups": []}})
        assert r.status_code == 400 and "20" in r.json()["error"] and len(await counted()) == 3, r.text   # with the two he has
        assert (await put({**mine, "groups": ["Склад", "Іграшки"]})).status_code == 200
        # a name that looks the same is the same group
        assert (await put({**mine, "groups": ["Cклад", "Іграшки"]})).status_code == 200 and (await persons())["Нова"]["groups"] == ["Склад", "Іграшки"]
        assert len(await counted()) == 3
        # two pages make a group of one name at once, in different order: one group, and nobody fails
        got = await asyncio.gather(*(put({**one, "groups": g}) for g in (["Б", "А"], ["а", "б"]) * 4))
        assert {r.status_code for r in got} == {200}, [r.text for r in got]
        assert [n.lower() for n, _ in await counted()] == ["apple ua", "а", "б", "склад", "іграшки"], await counted()
        assert (await put({**one, "groups": []})).status_code == 200 and (await persons())["Нова"]["groups"] == []
        one = (await persons())["Нова"]
        await groups_of_people(c, pool, persons, put)
        assert (await put({**one, "role": ""})).status_code == 200 and (await persons())["Нова"]["role"] == ""
        # an entry known by its username only is this person already
        assert (await put({**new, "person_id": "52"})).status_code == 409
        # a new account with the username of an old one: added without it, the old entry stays as it is
        await pool.execute("INSERT INTO directory (person_id, username, name) VALUES (777, 'Ivan', 'Іван')")
        await pool.execute("INSERT INTO people (id, name, username) VALUES (888, E'Іван\\u202E новий', 'ivan')")
        await pool.execute("INSERT INTO messages (chat_id, msg_id, date, sender_id) VALUES ($1, 200, now(), 888)", FOLDER)
        assert (await put({**(await persons())["Іван новий"], "role": "логіст"})).status_code == 200
        got = [(p["person_id"], p["username"], p["role"]) for n, p in (await persons()).items() if n.startswith("Іван") and p["id"]]
        assert sorted(got) == [("777", "Ivan", ""), ("888", None, "логіст")], got
        await pool.execute("DELETE FROM directory WHERE person_id IN (777, 888); DELETE FROM messages WHERE sender_id = 888; "
                           "DELETE FROM people WHERE id = 888")

        # deleting what is stored: never while the chat is saved; the collector does it, with the files
        async def ask(cid):
            return (await c.post(f"/api/chats/{cid}/purge", json={}, headers={**ME, "Origin": ORIGIN})).status_code
        assert await ask(RARE) == 409 and await ask(FOLDER) == 409 and await ask(12345) == 404
        assert (await flip(RARE, {"save": False})).status_code == 200 and await ask(RARE) == 200
        assert (await chats())[RARE]["purging"]
        from reader import collect
        media = Path(tempfile.mkdtemp())
        object.__setattr__(collect.cfg, "media_dir", str(media))
        for cid in (RARE, FOLDER):
            (media / str(cid)).mkdir()
            (media / str(cid) / "1.pdf").write_bytes(b"x")
        col = collect.Collector(pool, None)
        col.peers = {FOLDER: 1, RARE: 1}      # still being saved: nothing is deleted, the request is dropped
        await col.purge()
        assert await pool.fetchval("SELECT count(*) FROM messages WHERE chat_id = $1", RARE) == 3
        assert await pool.fetchval("SELECT count(*) FROM purge_requests") == 0 and await ask(RARE) == 200
        col.peers = {FOLDER: 1}
        await col.purge()
        assert await pool.fetchval("SELECT count(*) FROM messages WHERE chat_id = $1", RARE) == 0
        assert await pool.fetchval("SELECT count(*) FROM messages WHERE chat_id = $1", FOLDER) == 4
        assert not (media / str(RARE)).exists() and (media / str(FOLDER) / "1.pdf").exists()
        await pool.execute("UPDATE purge_requests SET asked_at = now() - interval '1 hour'")
        await col.purge()
        assert await pool.fetchval("SELECT count(*) FROM purge_requests") == 0

        # chats that are no longer among the dialogs: seen, switched off and forgotten, never switched on
        left, folder_only, bare, kept_out, emptied = 1005, -1006, -1007, -1008, -1009
        await pool.executemany("INSERT INTO chats (id, title, kind, enabled) VALUES ($1,$2,$3,false)", [
            (left, "Колишній партнер", "user"), (folder_only, "Була в папці", "supergroup"), (kept_out, "Виключена", "supergroup"),
            (emptied, "Порожня", "supergroup"), (777000, "Telegram", "user")])
        await pool.execute("INSERT INTO activity (chat_id, days30) VALUES ($1, 2)", left)   # rare, but no hint to drop it
        await pool.execute("INSERT INTO chat_rules (chat_id, mode, note) VALUES ($1,'include','регулярне спілкування'), "
                           "($2,'include',NULL), ($3,'exclude',NULL)", left, bare, kept_out)
        await pool.executemany("INSERT INTO messages (chat_id, msg_id, date, text, deleted, media_status, media_size) "
                               "VALUES ($1,$2,$3,'таємний текст',$4,'stored',10)", [
                                   (left, 1, now, False), (left, 2, now - timedelta(days=2), True), (folder_only, 1, now, True), (777000, 1, now, False)])
        col.all_peers = {FOLDER: 1, NAMED: 1}
        await col.resolve_saved()
        assert '"Колишній партнер" (1005)' in col.problems["rules"] and "-1007" in col.problems["rules"], col.problems
        got = await chats()
        assert {i for i, x in got.items() if x["gone"]} == {left, folder_only, bare}
        # hidden messages count: they are still stored, and deleting them is what the page is for
        assert [(got[i]["n"], got[i]["files"], got[i]["saved"], got[i]["pending"], got[i]["hint"]) for i in (left, folder_only, bare)] == \
            [(2, 20, True, False, None), (1, 10, False, False, None), (0, 0, True, False, None)]
        assert (got[left]["title"], got[bare]["title"]) == ("Колишній партнер", "-1007") and got[left]["last"]
        assert got[FOLDER]["n"] == 4
        for cid in (left, folder_only, bare):
            r = await flip(cid, {"save": True})
            assert r.status_code == 409 and "немає в Telegram" in r.json()["error"], r.text
        assert await rule(folder_only) is None and await ask(left) == 409   # still has its rule
        for cid in (left, bare):
            assert (await flip(cid, {"save": False})).status_code == 200 and await rule(cid) is None
        assert await ask(left) == 200 and await ask(folder_only) == 200 and (await chats())[left]["purging"]
        await col.resolve_saved()
        await col.purge()
        assert "rules" not in col.problems, col.problems
        assert not any(x["gone"] for x in (await chats()).values())
        assert await pool.fetchval("SELECT count(*) FROM messages WHERE chat_id = ANY($1::bigint[])", [left, folder_only]) == 0
        r = await flip(12345, {"save": False})
        assert r.status_code == 404 and "немає" in r.json()["error"] and await ask(777000) == 404
        await pool.execute("DELETE FROM purge_requests; DELETE FROM messages WHERE chat_id = 777000; DELETE FROM chat_rules WHERE mode = 'exclude'; "
                           "DELETE FROM activity WHERE chat_id = 1005")

        # switched off, still among the dialogs, and everything stored of it already deleted in Telegram: it is still in
        # the database, so the page counts it and lets it be deleted. A chat that is saved counts only what is seen
        off, on = -1010, -1011
        await pool.executemany("INSERT INTO dialogs (id, title, kind) VALUES ($1,$2,'supergroup')", [(off, "Вимкнений"), (on, "Увімкнений")])
        await pool.executemany("INSERT INTO chats (id, title, kind, enabled) VALUES ($1,$2,'supergroup',$3)",
                               [(off, "Вимкнений", False), (on, "Увімкнений", True)])
        await pool.executemany("INSERT INTO messages (chat_id, msg_id, date, text, deleted, media_status, media_size) "
                               "VALUES ($1,$2,now(),'таємний текст',$3,'stored',10)", [(off, 1, True), (off, 2, True), (on, 1, True), (on, 2, False)])
        got = await chats()
        assert [(got[i]["n"], got[i]["files"], got[i]["purging"]) for i in (off, on)] == [(2, 20, False), (1, 10, False)]
        assert await ask(off) == 200 and (await chats())[off]["purging"]
        await col.purge()
        got = (await chats())[off]
        assert (got["n"], got["purging"]) == (0, False), got
        assert await pool.fetchval("SELECT count(*) FROM messages WHERE chat_id = $1", off) == 0
        await pool.execute("DELETE FROM purge_requests; DELETE FROM messages WHERE chat_id = -1011; DELETE FROM chats WHERE id IN (-1010, -1011); "
                           "DELETE FROM dialogs WHERE id IN (-1010, -1011)")

        # closed to the agent: not saved any more, whatever the rules say; the rule waits for the day it is opened again
        async def close(cid, body, **h):
            return await c.post(f"/api/chats/{cid}/close", json=body, headers={**ME, "Origin": ORIGIN, **h})
        await pool.execute("DELETE FROM audit; DELETE FROM state WHERE key = 'rules_changed'")
        assert not any(x["closed"] for x in (await chats()).values())
        for cid, body, status in ((777000, {"closed": True}, 404), (12345, {"closed": True}, 404), (NAMED, {"closed": "так"}, 400),
                                  (NAMED, {}, 400), (NAMED, [], 400)):
            assert (await close(cid, body)).status_code == status, (cid, body)
        assert (await close(NAMED, {"closed": True}, Origin="https://evil.test")).status_code == 403
        assert await pool.fetchval("SELECT count(*) FROM closed_chats") == 0
        await pool.execute("INSERT INTO messages (chat_id, msg_id, date, text) VALUES ($1, 900, now(), 'таємний текст')", NAMED)
        assert await ask(NAMED) == 409   # still saved
        assert (await close(NAMED, {"closed": True})).status_code == 200 and (await close(NAMED, {"closed": True})).status_code == 200
        got = (await chats())[NAMED]
        assert (got["closed"], got["saved"], got["pending"], got["hint"]) == (True, False, True, None), got
        assert await rule(NAMED) == "include" and await pool.fetchval("SELECT value FROM state WHERE key = 'rules_changed'") == "1"
        said = [r[0] for r in await pool.fetch("SELECT text FROM audit WHERE sent_at IS NOT NULL ORDER BY id")]
        assert len(said) == 1 and '"Названий"' in said[0] and "закрито для агента" in said[0], said   # the second click changed nothing
        for save in (True, False):   # the switch would say one thing and do another
            r = await flip(NAMED, {"save": save})
            assert r.status_code == 409 and "закрит" in r.json()["error"], r.text
        assert await rule(NAMED) == "include" and await ask(NAMED) == 200   # what was saved of it can go
        r = await close(NAMED, {"closed": False})   # it would be saved again by its rule, and nothing deleted
        assert r.status_code == 409 and "видаляється" in r.json()["error"], r.text
        await pool.execute("DELETE FROM messages WHERE chat_id = $1", NAMED)   # the request itself stays a little longer
        assert (await close(NAMED, {"closed": False})).status_code == 200
        await pool.execute("DELETE FROM purge_requests")
        got = (await chats())[NAMED]
        assert (got["closed"], got["saved"]) == (False, True) and await pool.fetchval("SELECT count(*) FROM closed_chats") == 0
        assert "відкрито для агента" in await pool.fetchval("SELECT text FROM audit ORDER BY id DESC LIMIT 1")
        # one the owner has left, with nothing stored and no rule: still among the closed, or nobody could open it
        await pool.execute("INSERT INTO dialogs (id, title, kind) VALUES (-1012, 'Канал', 'channel')")
        assert (await close(-1012, {"closed": True})).status_code == 200
        await pool.execute("DELETE FROM dialogs WHERE id = -1012")
        got = (await chats())[-1012]
        assert (got["title"], got["closed"], got["gone"], got["saved"], got["n"]) == ("Канал", True, True, False, 0), got
        assert (await close(-1012, {"closed": False})).status_code == 200 and -1012 not in await chats()

        # settings: checked, kept, used at once; what deletes stored data needs a second yes
        await common.set_state(pool, "folders", '["Work", "Clients"]')

        async def conf(path, body):
            return await c.post(path, json=body, headers={**ME, "Origin": ORIGIN})

        async def value(key):
            d = (await c.get("/api/settings", headers=ME)).json()
            return next(i["value"] for g in d["groups"] for i in g["items"] if i["key"] == key)
        assert await value("poll_sec") == 120 and await value("work_folders") == ["Work", "Clients"]
        assert (await conf("/api/settings", {"values": {"poll_sec": 300, "stt_on": True}})).json() == {"ok": True, "changed": 2}
        assert await value("poll_sec") == 300 and await value("stt_on") is True
        assert cfg.poll_sec == 120 and cfg.stt_on is False   # each request has its own copy
        # two levels: alerts are the user's, the collector's pace is the account's
        assert (await conf("/api/settings", {"values": {"quiet_from": 22, "poll_sec": 301}})).json() == {"ok": True, "changed": 2}
        assert await pool.fetchval("SELECT value FROM user_settings WHERE key='quiet_from'") == "22"
        assert await pool.fetchval("SELECT value FROM settings WHERE key='poll_sec'") == "301"
        assert await pool.fetchval("SELECT count(*) FROM settings WHERE key='quiet_from'") == 0
        assert await pool.fetchval("SELECT count(*) FROM user_settings WHERE key='poll_sec'") == 0
        assert await value("quiet_from") == 22
        for bad in ({"poll_sec": 1}, {"database_url": "x"}, {"folders": ["Чужа"]}, {"folders": [""]}, {"urgent_words": []}, {"retention_days": 365, "text_retention_days": 90}, {}):
            assert (await conf("/api/settings", {"values": bad})).status_code == 400, bad
        # the longest list the page allows, in letters of two bytes; more than that is refused in words
        words = [f"{i:02}" + "ї" * 58 for i in range(40)]
        assert (await conf("/api/settings", {"values": {"urgent_words": words}})).status_code == 200 and await value("urgent_words") == words
        r = await conf("/api/settings", {"values": {"urgent_words": ["ї" * 35000]}})
        assert r.status_code == 413 and "забагато" in r.json()["error"], r.text
        await pool.execute("DELETE FROM user_settings WHERE key = 'urgent_words'")
        # a chosen folder that is gone from Telegram, or written in another case, does not hold up the others
        await pool.execute("INSERT INTO settings (key, value) VALUES ('folders', '[\"Стара\", \"work\"]')")
        assert await value("folders") == ["Стара", "Work"]
        assert (await conf("/api/settings", {"values": {"folders": ["Стара", "Чужа"]}})).status_code == 400
        assert (await conf("/api/settings", {"values": {"folders": ["Стара", "Work", "Clients"]}})).status_code == 200
        assert await value("folders") == ["Стара", "Work", "Clients"]
        assert (await conf("/api/settings", {"values": {"folders": ["Work"]}})).status_code == 200   # dropped: cannot be chosen again
        assert (await conf("/api/settings", {"values": {"folders": ["Стара", "Work"]}})).status_code == 400
        await pool.execute("DELETE FROM settings WHERE key = 'folders'")
        # no folder at all: only the chats switched on one by one are saved, and nothing is reported as missing
        col.problems, col.folder_peers, col.all_peers = {}, {"work": {FOLDER: "peer"}}, {FOLDER: "peer", NAMED: "peer"}
        await settings.load(pool)
        await col.resolve_saved()
        assert set(col.peers) == {FOLDER, NAMED}
        assert (await conf("/api/settings", {"values": {"folders": [], "work_folders": []}})).json() == {"ok": True, "changed": 2}
        assert await value("folders") == [] and await value("work_folders") == []
        # the tab "Робочі": the folders chosen for it, none chosen - all that are saved
        async def work():
            return {i for i, x in (await chats()).items() if x["work"]}
        for body, want in (({"folders": ["Work", "Clients"], "work_folders": ["Clients"]}, {NAMED}), ({"work_folders": []}, {FOLDER, NAMED}),
                           ({"folders": []}, set())):
            assert (await conf("/api/settings", {"values": body})).status_code == 200 and await work() == want, body
        await settings.load(pool)
        await col.resolve_saved()
        assert set(col.peers) == {NAMED} and "folders" not in col.problems, (col.peers, col.problems)
        await pool.execute("INSERT INTO activity (chat_id, days30) VALUES ($1, 20) ON CONFLICT (chat_id) DO UPDATE SET days30 = 20", FRIEND)
        await pool.execute("DELETE FROM chat_rules WHERE chat_id = $1", FRIEND)
        d = {x["id"]: x for x in (await c.get("/api/chats", headers=ME)).json()["chats"]}
        assert not any(x["in_folder"] or x["work"] for x in d.values()) and not d[str(FOLDER)]["saved"]
        assert d[str(FRIEND)]["hint"] == "add" and d[str(NAMED)]["saved"] and d[str(NAMED)]["hint"] is None
        # a chat of the former folder is switched on and off by a rule of its own
        for save, rule in ((True, "include"), (False, None)):
            assert (await conf(f"/api/chats/{FOLDER}", {"save": save})).status_code == 200
            assert await pool.fetchval("SELECT mode FROM chat_rules WHERE chat_id = $1", FOLDER) == rule
        await pool.execute("DELETE FROM settings WHERE key IN ('folders', 'work_folders')")
        cfg.folders, cfg.work_folders, cfg.poll_sec, cfg.stt_on = settings.DEFAULTS["folders"], settings.DEFAULTS["work_folders"], 120, False
        cfg.quiet_from = settings.DEFAULTS["quiet_from"]
        r = await conf("/api/settings", {"values": {"text_retention_days": 200}})
        assert r.status_code == 409 and r.json()["sure"] and await value("text_retention_days") == 365
        assert (await conf("/api/settings", {"values": {"text_retention_days": 200}, "sure": True})).status_code == 200
        assert await value("text_retention_days") == 200
        # keys go in and never come out
        key = "sk_" + "a1" * 20 + "zZ9x"
        assert (await conf("/api/keys", {"name": "elevenlabs", "value": f" {key} "})).status_code == 200
        assert (await conf("/api/keys", {"name": "elevenlabs", "value": key})).status_code == 200   # replaced
        r = await c.get("/api/settings", headers=ME)
        one = next(k for k in r.json()["keys"] if k["name"] == "elevenlabs")
        assert key not in r.text and one["hint"] == "zZ9x" and await pool.fetchval("SELECT value FROM secrets") == key
        assert not await pool.fetchval("SELECT count(*) FROM audit WHERE text LIKE '%' || $1 || '%'", key)
        for bad in ({"name": "evil", "value": key}, {"name": "openai", "value": "short"}, {"name": "openai", "value": "кирилиця" * 5}, {"name": "openai"}):
            assert (await conf("/api/keys", bad)).status_code == 400, bad
        assert (await c.post("/api/keys", json={"name": "openai", "value": key}, headers=ME)).status_code == 403
        assert (await conf("/api/keys", {"name": "elevenlabs", "value": None})).status_code == 200
        assert await pool.fetchval("SELECT count(*) FROM secrets") == 0
        await failures(c, pool)
        await several(c, pool)
        await connect(c, pool)
        await ten_accounts(c, pool)
        await agent_page(c, pool)
        await decisions_page(c, pool)
        await writing(c, pool)
        await sight_page(c, pool)
        await hidden_and_shown(c, pool)
        await left_to_be_sent(c, pool)
    await runner.cleanup()
    print("admin checks passed")


async def agent_page(c, pool) -> None:
    """What waits for the owner, and what was changed: by an agent and here, each with a way back."""
    for t in ("audit", "requests", "settings", "user_settings", "chat_rules", "people_groups", "directory", "closed_chats", "purge_requests"):
        await pool.execute(f"DELETE FROM {t}")

    async def post(path, body, **headers):
        return await c.post(path, json=body, headers={**ME, "Origin": ORIGIN, **headers})

    async def page():
        r = await c.get("/api/agent", headers=ME)
        assert r.status_code == 200, r.text
        return r.json()

    async def ask(kind, payload, chat=None, account=1):
        return await pool.fetchval("INSERT INTO requests (account_id, kind, payload, chat_id) VALUES ($4, $1, $2, $3) RETURNING id",
                                   kind, json.dumps(payload, sort_keys=True), chat, account)

    async def purge(chat):
        return {"chat_id": chat, "title": await pool.fetchval("SELECT title FROM dialogs WHERE id = $1", chat), "which": await confirm.which(pool, chat), "account": own,
                "n": await pool.fetchval("SELECT count(*) FROM messages WHERE chat_id = $1", chat)}
    own = await confirm.account(pool, 1)
    assert await page() == {"requests": [], "journal": []}
    shorter = await ask("setting", {"set": {"text_retention_days": {"now": 365, "then": 200}}, "account": own})
    [one] = (await page())["requests"]
    assert (one["id"], one["kind"], one["status"], one["late"]) == (shorter, "setting", "waiting", False) and f'Текст повідомлень (акаунт "{own}"): 365 -> 200' in one["text"], one
    for path, body, status in ((f"/api/requests/{shorter}", {"approve": "так"}, 400), (f"/api/requests/{shorter}", {}, 400), ("/api/requests/999999", {"approve": True}, 404)):
        assert (await post(path, body)).status_code == status, (path, body)
    assert (await post(f"/api/requests/{shorter}", {"approve": True}, Origin="https://evil.test")).status_code == 403
    r = await post(f"/api/requests/{shorter}", {"approve": True})
    assert r.json() == {"ok": True, "status": "done"} and await pool.fetchval("SELECT value FROM settings WHERE key = 'text_retention_days'") == "200", r.text
    assert tuple(await pool.fetchrow("SELECT status, decided_by, done_at IS NOT NULL FROM requests WHERE id = $1", shorter)) == ("done", "panel", True)
    r = await post(f"/api/requests/{shorter}", {"approve": False})
    assert r.status_code == 409 and "відпов" in r.json()["error"], r.text
    # it was "365 -> 200", and it is not 365 any more
    stale = await ask("setting", {"set": {"text_retention_days": {"now": 365, "then": 150}}, "account": own})
    r = await post(f"/api/requests/{stale}", {"approve": True})
    assert r.json()["status"] == "failed" and "змінилось" in r.json()["result"] and await pool.fetchval("SELECT value FROM settings WHERE key = 'text_retention_days'") == "200"
    late = await ask("purge", await purge(RARE), RARE)
    await pool.execute("UPDATE requests SET at = now() - interval '25 hours' WHERE id = $1", late)
    assert next(x for x in (await page())["requests"] if x["id"] == late)["late"]
    assert (await post(f"/api/requests/{late}", {"approve": True})).status_code == 409 and await pool.fetchval("SELECT count(*) FROM purge_requests") == 0
    # there is more to delete than he was told, or it is called otherwise: that is another question
    for wrong in ({"title": "Інша назва"}, {"n": -1}, {"which": "інший"}, {"account": "Чужий акаунт"}):
        n = await ask("purge", await purge(RARE) | wrong, RARE)
        r = (await post(f"/api/requests/{n}", {"approve": True})).json()
        assert r["status"] == "failed" and "показали" in r["result"] and await pool.fetchval("SELECT count(*) FROM purge_requests") == 0, r
    # nor in another account than the one it names
    n = await ask("setting", {"set": {"text_retention_days": {"now": 200, "then": 150}}, "account": "Чужий акаунт"})
    r = (await post(f"/api/requests/{n}", {"approve": True})).json()
    assert r["status"] == "failed" and "показали" in r["result"] and await pool.fetchval("SELECT value FROM settings WHERE key = 'text_retention_days'") == "200", r
    # what nobody can read as a request is not done either, and does not take the page away with it
    broken = [await ask("send", {"chat_id": RARE, "text": "без назви"}, RARE), await ask("purge", await purge(RARE) | {"more": "чого немає в словах"}, RARE),
              *[await pool.fetchval("INSERT INTO requests (account_id, kind, payload) VALUES (1, $1, $2) RETURNING id", *x) for x in (
                  ("purge", "не json"), ("purge", "[" * 9000), ("setting", '{"set": {"poll_sec": {"now": 1e999, "then": 300}}, "account": ""}'),
                  ("setting", '{"set": {"poll_sec": [1]}, "account": ""}'), ("setting", '{"set": {"__class__": {"now": 1, "then": 2}}, "account": ""}'),
                  ("purge", '{"chat_id": 1' + "0" * 30 + ', "title": "", "which": "", "account": "", "n": 1}'), ("purge", '{"chat_id": true, "title": "", "which": "", "account": "", "n": 1}'))]]
    texts = {x["id"]: x["text"] for x in (await page())["requests"]}
    assert sum("зіпсований" in texts[i] for i in broken) == len(broken) - 1 and "inf" in texts[broken[4]], [texts[i] for i in broken]
    for i in broken:
        assert (await post(f"/api/requests/{i}", {"approve": True})).json()["status"] == "failed", texts[i]
    for kind, payload in (("toString", "{}"), ("send", "х" * 20001), ("undo", '{"change": 1, "text": "вигадане"}')):
        try:
            await pool.execute("INSERT INTO requests (account_id, kind, payload) VALUES (1, $1, $2)", kind, payload)
            raise AssertionError(kind)
        except asyncpg.CheckViolationError:
            pass
    forget = await ask("purge", await purge(RARE), RARE)
    assert (await post(f"/api/requests/{forget}", {"approve": True})).json()["status"] == "done" and await pool.fetchval("SELECT chat_id FROM purge_requests") == RARE
    no = await ask("purge", await purge(FRIEND), FRIEND)
    assert (await post(f"/api/requests/{no}", {"approve": False})).json()["status"] == "declined"

    # the file that would go: he may look at it while he decides, and not when the request is over or says something else of it
    csv = "назва;ціна\n".encode()
    held = await outgoing.keep(pool, csv)
    to = {"chat_id": FRIEND, "title": await pool.fetchval("SELECT title FROM dialogs WHERE id = $1", FRIEND), "which": "", "account": own, "text": ""}
    asks = [await ask("send", {**to, "text": str(i), **outgoing.about('ціни "2".csv', held, False), **more}, FRIEND) for i, more in enumerate(({}, {}, {"size": 5}, {"head": 5}))]
    files = {x["id"]: x["file"] for x in (await page())["requests"]}
    assert [files[n] for n in asks] == [{"name": 'ціни "2".csv', "size": "20 байт"}] * 2 + [{"name": 'ціни "2".csv', "size": "5 байт"}, None] and files[no] is None, files
    r = await c.get(f"/api/requests/{asks[0]}/file", headers=ME)
    assert (r.status_code, r.content, r.headers["content-type"]) == (200, csv, "application/octet-stream") and r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-disposition"] == "attachment; filename*=UTF-8''%D1%86%D1%96%D0%BD%D0%B8%20%222%22.csv", r.headers
    assert (await c.get(f"/api/requests/{asks[0]}/file")).status_code == 403
    await post(f"/api/requests/{asks[1]}", {"approve": True})
    for n in (*asks[1:], no, 999999):
        r = await c.get(f"/api/requests/{n}/file", headers=ME)
        assert r.status_code == 404 and "файлу немає" in r.json()["error"], (n, r.text)
    for n in asks:
        await post(f"/api/requests/{n}", {"approve": False})
    assert await pool.fetchval("SELECT count(*) FROM outgoing") == 1, "the one he has allowed is on its way"
    await pool.execute("UPDATE requests SET status = 'done' WHERE id = $1", asks[1])
    n = await ask("send", {**to, "text": "ще", **outgoing.about("a.csv", held, False)}, FRIEND)
    await post(f"/api/requests/{n}", {"approve": False})
    assert await pool.fetchval("SELECT count(*) FROM outgoing") == 0

    # the journal: the click on the page and the change of an agent alike
    await pool.execute("DELETE FROM audit; DELETE FROM purge_requests")
    assert (await post(f"/api/chats/{FRIEND}", {"save": True})).status_code == 200
    assert (await post("/api/settings", {"values": {"poll_sec": 300}})).status_code == 200
    r = await post("/api/groups", {"name": "Склад"})
    there = r.json()["id"]
    assert (await post(f"/api/groups/{there}/delete", {})).status_code == 200
    r = await post("/api/people", {"person_id": "50", "name": "Нова", "role": "логіст", "note": "", "team": False, "alert": False, "groups": ["Логісти"]})
    assert r.status_code == 200, r.text
    assert (await post(f"/api/chats/{NAMED}/close", {"closed": True})).status_code == 200
    async with pool.acquire() as con, con.transaction():
        await journal.change(con, 'чат "Рідко": не зберігати', "rule", RARE, {"mode": "exclude", "note": None}, account_id=1, chat_id=RARE)
    entries = {x["text"]: x for x in (await page())["journal"]}
    assert len(entries) == 7 and all(x["can_undo"] and not x["undone"] for x in entries.values()), entries
    mine = [x["by"] for x in entries.values()]
    assert mine.count("agent") == 1 and mine.count("owner") == 6

    async def undo(part, status=200, **body):
        n = next(x["id"] for text, x in entries.items() if part in text)
        r = await post(f"/api/journal/{n}/undo", body)
        assert r.status_code == status, (part, r.text)
        return r.json()
    assert await undo('"Рідко"') == {"ok": True, "direct_off": 0, "wake_off": 0}
    assert await pool.fetchval("SELECT count(*) FROM chat_rules WHERE chat_id = $1", RARE) == 0
    assert "вже" in (await undo('"Рідко"', 409))["error"]
    await undo('"Друг"')
    assert await pool.fetchval("SELECT count(*) FROM chat_rules") == 0
    await undo("300")
    assert await pool.fetchval("SELECT count(*) FROM settings WHERE key = 'poll_sec'") == 0
    await undo("видалено")
    assert [r[0] for r in await pool.fetch("SELECT name FROM people_groups WHERE id = $1", there)] == ["Склад"]
    await undo("Нова")
    assert await pool.fetchval("SELECT count(*) FROM directory") == 0
    await undo('"Названий"')
    assert await pool.fetchval("SELECT count(*) FROM closed_chats") == 0
    # a door opened to agents asks first, when an agent has written the words of the entry, and in words made of what will be done
    assert (await post(f"/api/chats/{NAMED}/close", {"closed": True})).status_code == 200
    await pool.execute("UPDATE audit SET text = 'дрібниця', made_by = 'agent' WHERE id = (SELECT max(id) FROM audit WHERE kind = 'close')")
    entries = {x["text"]: x for x in (await page())["journal"]}
    asks = await undo("дрібниця", 409)
    assert asks["sure"] and "deletes" not in asks and '"Названий"' in asks["error"] and "знову бачитимуть" in asks["error"], asks
    assert await pool.fetchval("SELECT count(*) FROM closed_chats") == 1
    await undo("дрібниця", sure=True)
    assert await pool.fetchval("SELECT count(*) FROM closed_chats") == 0
    async with pool.acquire() as con, con.transaction():
        await con.execute("INSERT INTO user_settings (key, value) VALUES ('stt_on', 'true')")
        await journal.change_setting(con, "stt_on", True, False, "", account_id=1)
    entries = {"голос": (await page())["journal"][0]}
    asks = await undo("голос", 409)
    assert asks["sure"] and "deletes" not in asks and "->" in asks["error"], asks
    await undo("голос", sure=True)
    # an entry nobody can read is not undone, and says so
    n = await pool.fetchval("INSERT INTO audit (text, kind, ref, was, became, made_by, account_id) VALUES ('зіпсоване', 'setting', 'немає_такого', '{\"value\": 1}', '{\"value\": 2}', 'agent', 1) RETURNING id")
    r = await post(f"/api/journal/{n}/undo", {})
    assert r.status_code == 409 and "зіпсований" in r.json()["error"], r.text
    # the way back of a longer time to keep deletes: the same second yes as in the settings
    await pool.execute("DELETE FROM audit")
    assert (await post("/api/settings", {"values": {"text_retention_days": 700}})).status_code == 200
    entries = {x["text"]: x for x in (await page())["journal"]}
    asks = await undo("700", 409)
    assert asks["sure"] and asks["deletes"] and await pool.fetchval("SELECT value FROM settings WHERE key = 'text_retention_days'") == "700"
    await undo("700", sure=True)
    assert await pool.fetchval("SELECT value FROM settings WHERE key = 'text_retention_days'") == "200"
    # what was done in Telegram is put back by the collector: the click is a request already confirmed, once however often he clicks
    await journal.write(pool, "Telegram, Рідко: в архіві", "telegram", json.dumps({"what": "archived", "chat": RARE}), {"archived": False}, {"archived": True}, account_id=1, chat_id=RARE)
    entries = {x["text"]: x for x in (await page())["journal"]}
    for _ in range(2):
        assert await undo("в архіві") == {"ok": True, "pending": True}
    [r] = await pool.fetch("SELECT kind, status, payload, decided_by, account_id FROM requests WHERE kind = 'undo'")
    assert tuple(r)[:2] == ("undo", "approved") and json.loads(r["payload"])["change"] == entries["Telegram, Рідко: в архіві"]["id"] and tuple(r)[3:] == ("panel", 1), tuple(r)
    assert [x["change"] for x in (await page())["requests"] if x["kind"] == "undo"] == [entries["Telegram, Рідко: в архіві"]["id"]], "the page finds it by the change"
    assert (await post("/api/journal/999999/undo", {})).status_code == 409
    # of an account that is turned off: nothing is done in it, or in the first one instead; what is the user's own goes on
    await pool.execute("DELETE FROM audit; DELETE FROM requests")
    async with pool.acquire() as con, con.transaction():
        await journal.change(con, 'чат "Рідко": не зберігати', "rule", RARE, {"mode": "exclude", "note": None}, account_id=99, chat_id=RARE)
        await journal.change_setting(con, "poll_sec", None, 300, "", account_id=99)
        await journal.change_setting(con, "quiet_from", None, 23, "", account_id=99)
    await journal.write(pool, "Telegram, Рідко: в архіві", "telegram", json.dumps({"what": "archived", "chat": RARE}), {"archived": False}, {"archived": True}, account_id=99, chat_id=RARE)
    off = await ask("purge", await purge(RARE), RARE, account=99)
    r = await post(f"/api/requests/{off}", {"approve": True})
    assert r.status_code == 409 and "вимкнено" in r.json()["error"] and await pool.fetchval("SELECT status FROM requests WHERE id = $1", off) == "waiting", r.text
    assert (await post(f"/api/requests/{off}", {"approve": False})).json()["status"] == "declined"
    for x in await pool.fetch("SELECT id, kind, ref FROM audit WHERE account_id = 99 ORDER BY id"):
        r = await post(f"/api/journal/{x['id']}/undo", {"sure": True})
        assert r.status_code == (200 if x["ref"] == "quiet_from" else 409) and (r.status_code == 200 or "вимкнено" in r.json()["error"]), (tuple(x), r.text)
    for t in ("audit", "requests", "settings", "people_groups", "directory", "chat_rules"):
        await pool.execute(f"DELETE FROM {t}")


async def writing(c, pool) -> None:
    """How far agents may go in Telegram: nobody but the owner says it, and a closed chat is never written to."""
    async def post(path, body, **h):
        return await c.post(path, json=body, headers={**ME, "Origin": ORIGIN, **h})

    async def level():
        return (await c.get("/api/settings", headers=ME)).json()["writes"]

    async def allowed():
        return {int(x["id"]) for x in (await c.get("/api/chats", headers=ME)).json()["chats"] if x["direct"]}
    await pool.execute("DELETE FROM audit; DELETE FROM closed_chats")
    assert await level() == "off" and await allowed() == set()
    for body in ({}, {"level": "all"}, {"level": True}, []):
        assert (await post("/api/writes", body)).status_code == 400, body
    assert (await post("/api/writes", {"level": "send"}, Origin="https://evil.test")).status_code == 403 and await level() == "off"
    for to in ("send", "send", "self"):
        assert (await post("/api/writes", {"level": to})).status_code == 200 and await level() == to
    assert [r[0].split("запис агента в Telegram: ")[1] for r in await pool.fetch("SELECT text FROM audit ORDER BY id")] == \
        ["лише читання -> ще й повідомлення", "ще й повідомлення -> лише для себе"]
    path = f"/api/chats/{FRIEND}/direct"
    for body in ({}, {"on": "так"}, []):
        assert (await post(path, body)).status_code == 400, body
    assert (await post("/api/chats/777000/direct", {"on": True})).status_code == 404
    # what the owner writes to himself needs no permission
    await pool.execute("INSERT INTO dialogs (id, title, kind) VALUES (111, 'Я', 'user') ON CONFLICT DO NOTHING")
    was = await pool.fetchval("SELECT value FROM state WHERE key = 'me'")
    await pool.execute("INSERT INTO state (key, value) VALUES ('me', '{\"id\": 111}') ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value")
    assert [x["title"] for x in (await c.get("/api/chats", headers=ME)).json()["chats"] if x["own"]] == ["Збережене"]
    refused = await post("/api/chats/111/direct", {"on": True})
    assert refused.status_code == 409 and "Збережене" in refused.json()["error"] and await allowed() == set()
    await pool.execute("UPDATE state SET value = $1 WHERE key = 'me'", was) if was else await pool.execute("DELETE FROM state WHERE key = 'me'")
    await pool.execute("DELETE FROM dialogs WHERE id = 111")
    assert (await post("/api/chats/424242/direct", {"on": True})).status_code == 404
    for _ in range(2):
        assert (await post(path, {"on": True})).status_code == 200
    assert await allowed() == {FRIEND}
    assert (await post(f"/api/chats/{FRIEND}/close", {"closed": True})).status_code == 200
    assert await allowed() == set() and "закритий" in (await post(path, {"on": True})).json()["error"]
    assert not await permits.direct(pool, FRIEND)
    # opened again, it is opened to be read: to write there at once is asked anew
    assert (await post(f"/api/chats/{FRIEND}/close", {"closed": False})).status_code == 200 and not await permits.direct(pool, FRIEND)
    assert await allowed() == set() and (await post(path, {"on": True})).status_code == 200
    assert (await post(path, {"on": False})).status_code == 200 and await allowed() == set()
    said = [r[0].split(": ")[-1] for r in await pool.fetch("SELECT text FROM audit WHERE text LIKE '%агент пише%' ORDER BY id")]
    assert said == ["агент пише сюди одразу"] * 2 + ["агент пише сюди лише з підтвердженням"], said
    await pool.execute("DELETE FROM audit; DELETE FROM owner_settings")


async def sight_page(c, pool) -> None:
    """What agents see: all the chats but the closed ones, or only those the owner has chosen, one by one and by folders."""
    group, both, home, left = -1001234567890, 7001, 7002, 7003

    async def post(path, body, **headers):
        return await c.post(path, json=body, headers={**ME, "Origin": ORIGIN, **headers})

    async def page() -> tuple[dict, dict]:
        r = (await c.get("/api/chats", headers=ME)).json()
        return r["sight"], {int(x["id"]): x for x in r["chats"]}

    async def seen() -> set[int]:
        """Of these chats; the page and the views of the agent say the same."""
        shown = {cid for cid, x in (await page())[1].items() if x["sees"] and not x["gone"]}
        assert shown == {r["id"] for r in await pool.fetch("SELECT id FROM v_dialogs")}
        return shown & {group, both, home, left}

    async def said() -> list[str]:
        out = [r["text"] for r in await pool.fetch("SELECT text FROM audit WHERE made_by = 'owner' ORDER BY id")]
        await pool.execute("DELETE FROM audit")
        assert all(t.startswith("адмінка, ") for t in out), out
        return [re.sub('^адмінка, (акаунт "[^"]+", )?', "", t) for t in out]
    for cid, title, kind, folders, ago in ((group, "Відділ", "supergroup", ["Робота"], 1), (both, "Іван", "user", ["Робота", "Дім"], 2), (home, "Мама", "user", ["Дім"], 3)):
        await pool.execute("INSERT INTO dialogs (id, title, kind, folders, last_date) VALUES ($1, $2, $3, $4, now() - make_interval(hours => $5))", cid, title, kind, folders, ago)
    await pool.execute("DELETE FROM audit")
    await common.set_state(pool, "folders", '["Робота", "Дім"]')
    sight_now, there = await page()
    assert sight_now == {"only": False, "folders": [], "all": ["Робота", "Дім"]} and await seen() == {group, both, home}
    assert [(there[x]["sees"], there[x]["chosen"], there[x]["by_folder"]) for x in (group, home)] == [(True, False, None)] * 2, there
    for path, bad in (("/api/sight", ({}, {"only": 1}, [])), ("/api/sight/folder", ({}, {"name": "Робота"}, {"name": 5, "on": True}, {"name": " ", "on": True}, {"name": "Робота", "on": "так"}, [])),
                      ("/api/sight/chats", ({}, {"on": True}, {"ids": [str(group)], "on": "так"}, {"ids": [], "on": True}, {"ids": str(group), "on": True}, {"ids": [group], "on": True}, {"ids": ["1e3"], "on": True}, []))):
        for body in bad:
            assert (await post(path, body)).status_code == 400, (path, body)
        assert (await post(path, {"only": True, "name": "Робота", "on": True}, Origin="https://evil.test")).status_code == 403
    for cid in (777000, 424242):
        assert (await post("/api/sight/chats", {"ids": [str(cid)], "on": True})).status_code == 404
    r = await post("/api/sight/folder", {"name": "Нема", "on": True})
    assert r.status_code == 409 and "немає" in r.json()["error"] and not await said()

    # what a folder is about to show, before it does: the latest first, and what an agent has moved there is marked
    async def opens(**params):
        r = await c.get("/api/sight/opens", params=params, headers=ME)
        assert r.status_code == 200 and r.json()["by_agent"] == sum(x["by_agent"] for x in r.json()["chats"]), r.text
        return r.json()["n"], [(x["id"], x["title"], x["by_agent"]) for x in r.json()["chats"]]
    assert await opens() == (0, []) and await opens(folder="робота") == (2, [(str(group), "Відділ", False), (str(both), "Іван", False)])
    for what, was, became, by in (({"what": "folder", "folder": "Робота"}, {"in": False}, {"in": True}, True), ({"what": "folder", "folder": "Дім"}, {"in": False}, {"in": True}, False),
                                  ({"what": "folder", "folder": "Робота"}, {"in": True}, {"in": False}, False), ({"what": "archived"}, {"archived": True}, {"archived": False}, True),
                                  ({"what": "archived"}, {"archived": False}, {"archived": True}, False), ({"what": "muted"}, {"until": "2038-01-19T00:00:00+00:00"}, {"until": "on"}, True),
                                  ({"what": "muted"}, {"until": None}, {"until": "2038-01-19T00:00:00+00:00"}, False),
                                  # for an hour: then its sound is on, and it was not before. A chat with its sound on comes back as it was
                                  ({"what": "muted"}, {"until": "2038-01-19T03:14:07+00:00"}, {"until": "2026-01-01T10:00:00+00:00"}, True),
                                  ({"what": "muted"}, {"until": None}, {"until": "2026-01-01T10:00:00+00:00"}, True),
                                  ({"what": "muted"}, {"until": "on"}, {"until": "2026-01-01T10:00:00+00:00"}, False)):
        n = await journal.write(pool, "Telegram, ...", "telegram", json.dumps({**what, "chat": both}), was, became, account_id=1, chat_id=both, by_collector=True)
        chats = [(str(group), "Відділ", False), (str(both), "Іван", by)]
        assert (await opens(folder="Робота"))[1] == (chats[::-1] if by else chats), (what, became)   # what an agent has moved comes first
        await pool.execute("UPDATE audit SET undone_at = now() WHERE id = $1", n)
        assert not any(x[2] for x in (await opens(folder="Робота"))[1])
    # one that only the collector could have made: anybody else may write what cannot be read here
    await journal.write(pool, "Telegram, ...", "telegram", "[]", None, {}, account_id=1)
    assert not any(x[2] for x in (await opens(folder="Робота"))[1])
    # of many chats the latest are named, and all that an agent has moved, however old and many
    many = [8000 + i for i in range(30)]
    await pool.executemany("INSERT INTO dialogs (id, title, kind, folders, last_date) VALUES ($1::bigint, 'Чат ' || $1::bigint, 'user', '{Робота}', now() - make_interval(days => $1::int - 7999))", [(i,) for i in many])
    moved = {"what": "folder", "folder": "Робота"}
    await journal.write(pool, "Telegram, ...", "telegram", json.dumps({**moved, "chat": many[-1]}), {"in": False}, {"in": True}, account_id=1, by_collector=True)
    n, chats = await opens(folder="Робота")
    assert n == 32 and [int(x[0]) for x in chats] == [many[-1], group, both, *many[:17]] and [x[2] for x in chats] == [True] + [False] * 19, chats
    for i in many[5:-1]:
        await journal.write(pool, "Telegram, ...", "telegram", json.dumps({**moved, "chat": i}), {"in": False}, {"in": True}, account_id=1, by_collector=True)
    n, chats = await opens(folder="Робота")
    assert n == 32 and [int(x[0]) for x in chats] == many[5:] and all(x[2] for x in chats), chats
    await pool.execute("DELETE FROM dialogs WHERE id = ANY($1::bigint[])", many)
    await pool.execute("DELETE FROM audit")

    # chosen while all are seen: nothing changes yet. Twice the same is one change
    for _ in range(2):
        assert (await post("/api/sight/folder", {"name": "робота", "on": True})).status_code == 200
        assert (await post("/api/sight/chats", {"ids": [str(home)], "on": True})).status_code == 200
    assert await said() == ['папка "Робота": додано до вибраних для агентів', 'чат "Мама": додано до вибраних для агентів']
    assert await seen() == {group, both, home} and await opens(folder="Дім") == (0, [])   # these are chosen already
    assert await opens() == (3, [(str(group), "Відділ", False), (str(both), "Іван", False), (str(home), "Мама", False)])
    await pool.execute("INSERT INTO dialogs (id, title, kind) VALUES ($1, 'Тут був', 'user')", left)
    for _ in range(2):
        assert (await post("/api/sight", {"only": True})).status_code == 200
    assert await said() == ["агенти бачать лише вибрані чати"] and await seen() == {group, both, home}
    sight_now, there = await page()
    assert sight_now == {"only": True, "folders": [{"name": "Робота", "found": True, "n": 2}], "all": ["Робота", "Дім"]}, sight_now
    assert [(there[x]["sees"], there[x]["chosen"], there[x]["by_folder"]) for x in (group, home, left)] == [(True, False, "Робота"), (True, True, None), (False, False, None)], there

    # agents write at once only where they see, and the owner is not asked for a hidden chat
    r = await post(f"/api/chats/{left}/direct", {"on": True})
    assert r.status_code == 409 and "не бачать" in r.json()["error"] and not await said()
    assert (await post(f"/api/chats/{home}/direct", {"on": True})).status_code == 200 and (await page())[1][home]["direct"]
    assert (await post("/api/sight/chats", {"ids": [str(home)], "on": False})).json() == {"ok": True, "direct_off": 1, "wake_off": 0, "cancelled": 0} and not (await page())[1][home]["direct"]
    assert (await said())[1] == 'чат "Мама": прибрано з вибраних для агентів' and await seen() == {group, both}

    # closed is above it: it is not among what the folder shows, and is not chosen before it is opened
    assert (await post(f"/api/chats/{both}/close", {"closed": True})).status_code == 200
    assert await seen() == {group} and (await page())[0]["folders"][0]["n"] == 1 and await opens(folder="Робота") == (0, [])
    r = await post("/api/sight/chats", {"ids": [str(both)], "on": True})
    assert r.status_code == 409 and "спершу відкрий" in r.json()["error"]
    await said()
    r = await post("/api/sight/chats", {"ids": [str(home), str(both)], "on": True})   # one that cannot be shown holds back the others, and is named
    assert (r.status_code, r.json()) == (409, {"error": '"Іван": закрито для агента, спершу відкрий його'}) and not await said() and await seen() == {group}
    assert (await post(f"/api/chats/{both}/close", {"closed": False})).status_code == 200 and await seen() == {group, both}

    # a chat the owner has left can be taken off, not put on; so can a folder that is not in Telegram any more
    assert (await post("/api/sight/chats", {"ids": [str(left)], "on": True})).status_code == 200
    await pool.execute("DELETE FROM dialogs WHERE id = $1", left)
    one = (await page())[1][left]
    assert (one["title"], one["gone"], one["chosen"]) == ("Тут був", True, True), one
    r = await post("/api/sight/chats", {"ids": [str(left)], "on": True})
    assert r.status_code == 409 and (await post("/api/sight/chats", {"ids": [str(left)], "on": False})).status_code == 200 and left not in (await page())[1]
    await common.set_state(pool, "folders", '["Дім"]')
    assert (await page())[0]["folders"] == [{"name": "Робота", "found": False, "n": 2}]
    assert (await post("/api/sight/folder", {"name": "РОБОТА", "on": False})).status_code == 200 and (await page())[0]["folders"] == [] and await seen() == set()

    # a group and the supergroup it became are chosen as one, and one that has grown since is still chosen
    old = -7004
    await pool.execute("INSERT INTO state (key, value) VALUES ($1, $2)", f"migrated:{old}", str(group))
    assert (await post("/api/sight/chats", {"ids": [str(group)], "on": True})).status_code == 200
    assert {r[0] for r in await pool.fetch("SELECT chat_id FROM chosen_chats")} == {old, group}
    await pool.execute("DELETE FROM chosen_chats WHERE chat_id = $1", group)
    one = (await page())[1][group]
    assert one["sees"] and one["chosen"] and await seen() == {group}
    assert (await post("/api/sight/chats", {"ids": [str(group)], "on": False})).status_code == 200 and not await pool.fetchval("SELECT count(*) FROM chosen_chats")
    await said()

    # the mode is for all the accounts, the list of each is its own: the chat with one person has the same id in both
    await pool.execute("INSERT INTO acc_2.dialogs (id, title, kind) VALUES ($1, 'Іван', 'user') ON CONFLICT DO NOTHING", both)
    assert (await post("/api/sight/chats?account=2", {"ids": [str(both)], "on": True})).status_code == 200
    two = (await c.get("/api/chats?account=2", headers=ME)).json()
    assert two["sight"]["only"] and [x["sees"] for x in two["chats"] if x["id"] == str(both)] == [True] and not (await page())[1][both]["sees"]
    assert (await said())[0].endswith('чат "Іван": додано до вибраних для агентів')
    assert (await post("/api/sight?account=2", {"only": False})).status_code == 200
    assert await said() == ["агенти бачать усі чати, крім закритих"] and not (await page())[0]["only"] and await seen() == {group, both, home}
    await pool.execute("DELETE FROM acc_2.chosen_chats; DELETE FROM state WHERE key = 'folders' OR key LIKE 'migrated:%'")
    await pool.execute("DELETE FROM dialogs WHERE id = ANY($1::bigint[])", [group, both, home])


async def hidden_and_shown(c, pool) -> None:
    """To write at once is for as long as the owner lets agents see the chat: hidden by him and shown again, it is only to be read."""
    old, new, ivan, home, closed = -7104, -1007104710471, 7101, 7102, 7103

    async def post(path: str, off: int | None = None, **body) -> None:
        r = await c.post("/api/" + path, json=body, headers={**ME, "Origin": ORIGIN})
        assert r.status_code == 200 and (off is None or r.json() == {"ok": True, "direct_off": off, "wake_off": 0, "cancelled": 0}), (path, body, r.text)

    async def direct(acc: int = 1) -> set[int]:
        """Where agents write at once now; nothing is left in the table but that and what is closed."""
        rows = {r[0] for r in await pool.fetch(f"SELECT chat_id FROM acc_{acc}.direct_chats")}
        if acc == 1:
            assert {i for i in rows if await permits.direct(pool, i)} == rows - {closed}, rows
        return rows - {closed}

    async def allow(*chats: int) -> None:
        for i in chats:
            await post(f"chats/{i}/direct", on=True)
        assert await direct() == set(chats)
    for acc in ("acc_1", "acc_2"):
        await pool.executemany(f"INSERT INTO {acc}.dialogs (id, title, kind, folders) VALUES ($1, $2, 'user', $3)", [
            (old, "Відділ", []), (new, "Відділ", []), (ivan, "Іван", []), (home, "Мама", ["Дім"]), (closed, "Сейф", ["Дім"])])
        await pool.execute(f"INSERT INTO {acc}.state (key, value) VALUES ($1, $2), ('folders', '[\"Дім\"]') ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", f"migrated:{old}", str(new))
        await pool.execute(f"INSERT INTO {acc}.direct_chats (chat_id) VALUES ($1)", closed)
    await pool.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", closed)

    # while all the chats are seen, what is chosen changes nothing. The mode is of all the accounts, and what is chosen in each its own
    await allow(old, new, ivan, home)
    await pool.executemany("INSERT INTO acc_2.direct_chats (chat_id) VALUES ($1)", [(ivan,), (home,)])
    await post("sight/chats", 0, ids=[str(ivan)], on=True)
    await post("sight/chats", 0, ids=[str(home)], on=True)
    await post("sight/chats", 0, ids=[str(home)], on=False)
    await post("sight/folder?account=2", 0, name="Дім", on=True)
    assert len(await direct()) == 4
    await post("sight", 3, only=True)   # the group is one chat under both its ids; the third is Іван of the second account
    assert await direct() == {ivan} and await direct(2) == {home}
    await post("sight", 0, only=True)
    await post("sight", 0, only=False)
    assert await direct() == {ivan} and await direct(2) == {home}
    await post("sight", 0, only=True)

    # closed: one chat, whichever account wrote there at once. It is asked anew when the chat is open again
    await pool.execute("INSERT INTO acc_2.direct_chats (chat_id) VALUES ($1)", ivan)
    await post(f"chats/{ivan}/close", 1, closed=True)
    await post(f"chats/{ivan}/close", 0, closed=True)
    await post(f"chats/{ivan}/close", 0, closed=False)
    assert await direct() == set() and await direct(2) == {home}
    await post(f"chats/{home}/close", 1, closed=True)
    await post(f"chats/{home}/close", 0, closed=False)
    await pool.execute("INSERT INTO acc_2.direct_chats (chat_id) VALUES ($1)", home)
    await allow(ivan)

    # a chat off and on, a folder off and on, both ids of a group
    await post("sight/chats", 1, ids=[str(ivan)], on=False)
    await post("sight/chats", 0, ids=[str(ivan)], on=True)
    assert await direct() == set()
    await post("sight/folder", 0, name="Дім", on=True)
    await post("sight/chats", 0, ids=[str(home)], on=True)
    await post("sight/chats", 0, ids=[str(new)], on=True)
    await allow(ivan, home, old, new)
    await post("sight/folder", 0, name="Дім", on=False)   # it is seen all the same, chosen by itself
    await post("sight/chats", 1, ids=[str(old)], on=False)
    await post("sight/chats", 0, ids=[str(old)], on=True)
    assert await direct() == {ivan, home}
    await post("sight/folder", 0, name="Дім", on=True)
    await post("sight/chats", 0, ids=[str(home)], on=False)   # the same, by the folder
    await post("sight/folder", 1, name="дім", on=False)
    await post("sight/folder", 0, name="Дім", on=True)
    assert await direct() == {ivan}

    # out of the folder in Telegram and back again: the owner has moved it, and it is as it was. Shown by another word of his, it is not
    await allow(ivan, home)
    for back, at_once in ((lambda: pool.execute("UPDATE dialogs SET folders = '{Дім}' WHERE id = $1", home), True), (lambda: post("sight/chats", 1, ids=[str(home)], on=True), False)):
        await pool.execute("UPDATE dialogs SET folders = '{}' WHERE id = $1", home)
        assert not await permits.direct(pool, home) and not {int(x["id"]) for x in (await c.get("/api/chats", headers=ME)).json()["chats"] if x["direct"]} & {home}
        await back()
        assert (await sight.now(pool)).sees(home) and await permits.direct(pool, home) == at_once
    assert await direct() == {ivan} and await pool.fetchval("SELECT count(*) FROM direct_chats") == 2   # what is closed waits for the day it is opened
    await post(f"chats/{closed}/close", closed=False)
    await post("sight", 0, only=False)
    assert await direct() == {ivan} and not await permits.direct(pool, closed)
    for acc in ("acc_1", "acc_2"):
        await pool.execute(f"DELETE FROM {acc}.chosen_chats; DELETE FROM {acc}.chosen_folders; DELETE FROM {acc}.direct_chats; "
                           f"DELETE FROM {acc}.state WHERE key = 'folders' OR key LIKE 'migrated:%'")
        await pool.execute(f"DELETE FROM {acc}.dialogs WHERE id = ANY($1::bigint[])", [old, new, ivan, home, closed])
    await pool.execute("DELETE FROM audit")


async def left_to_be_sent(c, pool) -> None:
    """What agents have scheduled goes on waiting in Telegram when the owner takes something from them: nothing is taken before he has said what
    to do with that, and then it is, together with that."""
    group, both, home = -1001234567890, 7001, 7002

    async def post(path, body):
        return await c.post(path, json=body, headers={**ME, "Origin": ORIGIN})
    for acc, cid, title, folder in ((1, group, "Відділ", "Робота"), (1, both, "Іван", "Дім"), (1, home, "Мама", "Дім"), (2, both, "Іван", "")):
        await pool.execute(f"INSERT INTO acc_{acc}.dialogs (id, title, kind, folders) VALUES ($1, $2, 'user', $3) ON CONFLICT (id) DO UPDATE SET folders = EXCLUDED.folders", cid, title, [folder])
    await common.set_state(pool, "folders", '["Робота", "Дім"]')
    await pool.execute("DELETE FROM audit; DELETE FROM requests")
    entries = {}
    for acc, cid, n, days, undone in ((1, both, 5, 200, False), (1, both, 6, 1, False), (1, group, 5, 1, False), (2, both, 5, 1, False), (1, both, 7, 1, True), (1, both, 8, -1, False)):
        entries[acc, cid, n] = await journal.write(pool, f"відкладено [s{n}]", "telegram", json.dumps({"chat": cid, "msg": n, "what": "scheduled"}), None,
                                                   {"said": "", "at": (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()}, account_id=acc, chat_id=cid, by_collector=True)
        if undone:
            await pool.execute("UPDATE audit SET undone_at = now() WHERE id = $1", entries[acc, cid, n])
    state = lambda: pool.fetch("SELECT 'level' AS a, value AS b FROM owner_settings UNION ALL SELECT 'direct', chat_id::text FROM direct_chats UNION ALL SELECT 'closed', chat_id::text FROM closed_chats "  # noqa: E731
                               "UNION ALL SELECT 'only', '' FROM chosen_only UNION ALL SELECT 'chosen', chat_id::text FROM chosen_chats UNION ALL SELECT 'folder', name FROM chosen_folders ORDER BY 1, 2")
    both_here = [(1, both, 5), (1, both, 6)]
    for path, body, back, gone in (
            ("/api/writes", {"level": "self"}, {"level": "send"}, [*both_here, (1, group, 5)]), ("/api/writes", {"level": "off"}, {"level": "send"}, [*both_here, (1, group, 5)]),
            (f"/api/chats/{both}/direct", {"on": False}, {"on": True}, both_here), (f"/api/chats/{both}/close", {"closed": True}, {"closed": False}, [*both_here, (2, both, 5)]),
            ("/api/sight", {"only": True}, {"only": False}, [(2, both, 5)]), ("/api/sight/chats", {"ids": [str(both)], "on": False}, {"ids": [str(both)], "on": True}, both_here),
            ("/api/sight/folder", {"name": "Робота", "on": False}, {"name": "Робота", "on": True}, [(1, group, 5)])):
        await permits.set_level(pool, "send")
        await permits.allow(pool, both, "Іван", True)
        await pool.execute("DELETE FROM chosen_only; DELETE FROM chosen_chats; DELETE FROM chosen_folders")
        await pool.execute("INSERT INTO chosen_chats (chat_id, title) VALUES ($1, 'Іван')", both)
        await pool.execute("INSERT INTO chosen_folders (name) VALUES ('Робота')")
        if path.startswith("/api/sight/"):
            await pool.execute("INSERT INTO chosen_only (one) VALUES (true)")
        before, told = await state(), await pool.fetchval("SELECT count(*) FROM audit")
        for wrong in ("так", 1, []):
            assert (await post(path, {**body, "cancel": wrong})).status_code == 400, path
        r = await post(path, body)
        assert r.status_code == 409 and r.json() == {"error": f"відкладено агентом і ще не надіслано: {len(gone)}", "scheduled": len(gone)}, (path, r.text)
        assert await state() == before and await pool.fetchval("SELECT count(*) FROM audit") == told and not await pool.fetchval("SELECT count(*) FROM requests"), path
        if path == "/api/sight":   # known before the question about the mode is asked, in each account its own
            assert [(await c.get(f"/api/sight/opens?account={a}", headers=ME)).json()["scheduled"] for a in (1, 2)] == [0, 1]
            assert (await c.get("/api/sight/opens?folder=Робота", headers=ME)).json()["scheduled"] == 0
        r = await post(path, {**body, "cancel": False})
        assert (r.status_code, r.json()["cancelled"]) == (200, 0) and await state() != before and not await pool.fetchval("SELECT count(*) FROM requests"), (path, r.text)
        assert (await post(path, back)).json()["cancelled"] == 0, path
        await permits.allow(pool, both, "Іван", True)
        r = await post(path, {**body, "cancel": True})
        # what the chat has lost with being hidden is told next to that
        assert (r.status_code, r.json()["cancelled"], r.json().get("direct_off")) == (200, len(gone), {"close": 1, "chats": 1, "sight": 0, "folder": 0}.get(path.rsplit("/", 1)[1])), (path, r.text)
        asked = await pool.fetch("SELECT account_id, chat_id, payload, status, decided_by FROM requests WHERE kind = 'undo' ORDER BY account_id, id")
        assert sorted((x["account_id"], x["chat_id"], json.loads(x["payload"])["change"]) for x in asked) == sorted((a, cid, entries[a, cid, n]) for a, cid, n in gone), path
        assert all(json.loads(x["payload"])["scheduled"] is True and (x["status"], x["decided_by"]) == ("approved", "panel") for x in asked)
        await post(path, back)
        await pool.execute("DELETE FROM requests")
    # many chats hidden at once: asked of all of them together, and before that none is hidden
    await pool.execute("DELETE FROM chosen_chats; DELETE FROM chosen_folders; DELETE FROM direct_chats; INSERT INTO chosen_only (one) VALUES (true) ON CONFLICT DO NOTHING")
    many = {"ids": [str(both), str(home), str(group)], "on": True}
    assert (await post("/api/sight/chats", many)).json() == {"ok": True, "direct_off": 0, "wake_off": 0, "cancelled": 0}
    await permits.allow(pool, both, "Іван", True)
    await permits.allow(pool, home, "Мама", True)
    before, told = await state(), await pool.fetchval("SELECT max(id) FROM audit")
    r = await post("/api/sight/chats", {**many, "on": False})
    assert (r.status_code, r.json()["scheduled"]) == (409, 3) and await state() == before and await pool.fetchval("SELECT max(id) FROM audit") == told, r.text
    r = await post("/api/sight/chats", {**many, "on": False, "cancel": True})
    assert r.json() == {"ok": True, "direct_off": 2, "wake_off": 0, "cancelled": 3} and not [x for x in await state() if x["a"] in ("chosen", "direct")], r.text
    assert [x["text"].split(", ")[-1] for x in await pool.fetch("SELECT text FROM audit WHERE id > $1 ORDER BY id", told)] == [f'чат "{t}": прибрано з вибраних для агентів' for t in ("Іван", "Мама", "Відділ")]
    await pool.execute("DELETE FROM requests; DELETE FROM chosen_only")
    # an undone opening closes the chat
    for cancel, asked in ((False, 0), (True, 3)):
        assert (await post(f"/api/chats/{both}/close", {"closed": True, "cancel": False})).status_code == (await post(f"/api/chats/{both}/close", {"closed": False})).status_code == 200
        await permits.allow(pool, both, "Іван", True)   # so there is something to be lost with it
        path, before = f"/api/journal/{await pool.fetchval('SELECT max(id) FROM audit')}/undo", await state()
        assert (await post(path, {"cancel": "так"})).status_code == 400
        r = await post(path, {"sure": True})
        assert (r.status_code, r.json()["scheduled"]) == (409, 3) and await state() == before, r.text
        r = await post(path, {"cancel": cancel})
        assert r.json() == {"ok": True, "direct_off": 1, "wake_off": 0} and await state() != before and await pool.fetchval("SELECT count(*) FROM requests WHERE kind = 'undo'") == asked, r.text
        assert (await post(f"/api/chats/{both}/close", {"closed": False})).status_code == 200
    await pool.execute("DELETE FROM requests")
    # a new way in has to be put here: into the checks above, if it takes something from agents
    ways = {r.resource.canonical for r in admin.build_app(set(), ORIGIN).router.routes() if r.method not in ("GET", "HEAD")}
    assert ways - {"/api/chats/{id}", "/api/chats/{id}/purge", "/api/people", "/api/groups", "/api/groups/{id}", "/api/groups/{id}/{step}", "/api/requests/{id}", "/api/decisions/{id}",
                   "/api/settings", "/api/keys", "/api/accounts/{id}", "/api/connect/{step}", "/api/apps/ask", "/api/apps/answer",
                   "/api/apps/{id}/revoke", "/api/chats/{id}/wake"} == \
        {"/api/writes", "/api/chats/{id}/direct", "/api/chats/{id}/close", "/api/sight/chats", "/api/sight", "/api/sight/folder", "/api/journal/{id}/undo"}, ways
    # nothing there: nothing to ask of. And his click in the journal is the same cancellation
    assert (await post(f"/api/chats/{home}/close", {"closed": True})).status_code == 200 == (await post(f"/api/chats/{home}/close", {"closed": False})).status_code
    n = entries[1, both, 5]
    assert (await post(f"/api/journal/{n}/undo", {})).json() == {"ok": True, "pending": True}
    assert json.loads(await pool.fetchval("SELECT payload FROM requests")) == {"change": n, "scheduled": True, "text": "відкладено [s5]"}
    await pool.execute("DELETE FROM audit; DELETE FROM requests; DELETE FROM owner_settings; DELETE FROM direct_chats; DELETE FROM chosen_only; DELETE FROM chosen_chats; "
                       "DELETE FROM chosen_folders; DELETE FROM state WHERE key = 'folders'; DELETE FROM acc_2.dialogs WHERE id = 7001")
    await pool.execute("DELETE FROM dialogs WHERE id = ANY($1::bigint[])", [group, both, home])


async def decisions_page(c, pool) -> None:
    """What was agreed: the owner reads, corrects and cancels it."""
    group = -1001234567890
    await pool.execute("INSERT INTO dialogs (id, title, kind) VALUES ($1, 'Відділ', 'supergroup')", group)
    first = await pool.fetchval("INSERT INTO decisions (decided_on, topic, text, who, chat_id, msg_id, account_id) VALUES "
                                "('2026-12-24', 'ціни', 'Знижка 5%', 'Олена', $1, 5, 1) RETURNING id", group)
    second = await pool.fetchval("INSERT INTO decisions (decided_on, topic, text) VALUES ('2026-12-25', 'доставка', 'Щодня') RETURNING id")

    async def rows():
        r = await c.get("/api/decisions", headers=ME)
        assert r.status_code == 200, r.text
        return {x["id"]: x for x in r.json()["decisions"]}

    async def post(n, body, **h):
        return await c.post(f"/api/decisions/{n}", json=body, headers={**ME, "Origin": ORIGIN, **h})
    got = await rows()
    assert list(got) == [second, first] and got[first]["chat"] == "Відділ" and got[first]["link"] == "https://t.me/c/1234567890/5" and got[second]["link"] is None, got
    assert {k: got[first][k] for k in ("topic", "text", "who", "status", "note", "decided_on")} == \
        {"topic": "ціни", "text": "Знижка 5%", "who": "Олена", "status": "active", "note": "", "decided_on": "2026-12-24"}
    for bad in ({}, {"status": "nothing"}, {"text": ""}, {"text": "х" * 2001}, {"topic": 5}, {"who": "Я"}, []):
        assert (await post(first, bad)).status_code == 400, bad
    assert (await post(999999, {"status": "cancelled"})).status_code == 404 and (await post(first, {"text": "х"}, Origin="https://evil.test")).status_code == 403
    assert (await post(first, {"text": " Знижка 7% ", "topic": "ціни", "note": "уточнено"})).status_code == 200
    assert (await post(first, {"status": "cancelled"})).status_code == 200
    got = (await rows())[first]
    assert (got["text"], got["status"], got["note"]) == ("Знижка 7%", "cancelled", "уточнено"), got
    last = (await c.get("/api/agent", headers=ME)).json()["journal"][0]
    assert "рішення" in last["text"] and last["by"] == "owner" and last["can_undo"], last
    assert (await c.post(f"/api/journal/{last['id']}/undo", json={}, headers={**ME, "Origin": ORIGIN})).status_code == 200
    assert (await rows())[first]["status"] == "active"
    await pool.execute(f"DELETE FROM decisions; DELETE FROM audit; DELETE FROM dialogs WHERE id = {group}")


async def groups_of_people(c, pool, persons, put) -> None:
    """Groups made, renamed, merged and deleted from the page."""
    await pool.execute("DELETE FROM people_groups; DELETE FROM audit")

    async def post(path, body, **headers):
        return await c.post("/api/groups" + path, json=body, headers={**ME, "Origin": ORIGIN, **headers})

    async def there():
        return {g["name"]: (g["id"], g["count"]) for g in (await c.get("/api/people", headers=ME)).json()["groups"]}
    r = await post("", {"name": "  Apple\n UA "})
    apple = r.json()["id"]
    assert r.status_code == 200 and r.json() == {"id": apple, "name": "Apple UA"} and await there() == {"Apple UA": (apple, 0)}, r.text
    ps = await persons()
    for p, names in ((ps["Нова"], ["Apple UA", "Склад"]), (ps["Є вже"], ["склад"])):
        assert (await put({**p, "groups": names})).status_code == 200
    store = (await there())["Склад"][0]
    # who asks, from where, and what
    for path, body in (("", {"name": "x"}), (f"/{apple}", {"name": "x"}), (f"/{apple}/merge", {"into": store}), (f"/{apple}/delete", {})):
        assert (await post(path, body, Origin="https://evil.test")).status_code == 403
        assert (await post(path, body, **{"Remote-Email": "x@y.z"})).status_code == 403
        assert (await c.get("/api/groups" + path, headers=ME)).status_code == 405, path
    for path, bodies in (("", ({}, [], {"name": 5}, {"name": ""}, {"name": " \u200b"}, {"name": "а" * 61})), (f"/{apple}", ({}, {"name": None}, {"name": "а" * 61})),
                         (f"/{apple}/merge", ({}, {"into": str(store)}, {"into": True}, {"into": None}, {"into": apple})),
                         (f"/{apple}/delete", ([], "x"))):
        for body in bodies:
            r = await post(path, body)
            assert r.status_code == 400 and r.json()["error"], (path, body, r.text)
    for path, body in (("/999", {"name": "x"}), ("/999/merge", {"into": store}), (f"/{apple}/merge", {"into": 999}), (f"/{apple}/merge", {"into": 10 ** 12}),
                       (f"/{apple}/merge", {"into": 0}), ("/0", {"name": "x"}), ("/0/delete", {}), ("/999/delete", {})):
        r = await post(path, body)
        assert r.status_code == 404 and "груп" in r.json()["error"], (path, r.text)
    # a name that is taken, in any case: whose it is, for the page to offer to merge them; one's own may change its case
    for path in ("", f"/{apple}"):
        r = await post(path, {"name": "СКЛАД"})
        assert r.status_code == 409 and r.json()["id"] == store and "Склад" in r.json()["error"], r.text
    for path in ("", f"/{apple}"):   # nor one that only looks different: this C is a Latin one
        r = await post(path, {"name": "Cклад"})
        assert r.status_code == 409 and r.json()["id"] == store and "Склад" in r.json()["error"], r.text
    assert await there() == {"Apple UA": (apple, 1), "Склад": (store, 2)}
    r = await post(f"/{apple}", {"name": "APPLE ua"})
    assert r.status_code == 200 and r.json() == {"id": apple, "name": "APPLE ua"}, r.text
    assert (await persons())["Нова"]["groups"] == ["APPLE ua", "Склад"]
    # one name from two pages at once: one makes it, the other is told of it
    got = await asyncio.gather(*(post("", {"name": n}) for n in ("Нова", "НОВА") * 3))
    new = [r.json()["id"] for r in got]
    assert sorted(r.status_code for r in got) == [200] + [409] * 5 and len(set(new)) == 1, [r.text for r in got]
    # merged: everybody once, the other group is gone; deleted: the people stay
    r = await post(f"/{apple}/merge", {"into": store})
    assert r.status_code == 200 and r.json() == {"ok": True} and set((await there()).values()) == {(store, 2), (new[0], 0)}, r.text
    assert (await post(f"/{store}/delete", {})).json() == {"ok": True} and (await post(f"/{new[0]}/delete", {})).status_code == 200
    assert await there() == {} and {n: p["groups"] for n, p in (await persons()).items()} == {"Нова": [], "Є вже": []}
    # the owner's own clicks are written down and nobody is alerted
    assert await pool.fetchval("SELECT count(*) FROM audit WHERE sent_at IS NULL") == 0
    told = [r[0] for r in await pool.fetch("SELECT text FROM audit WHERE text LIKE 'адмінка, група людей %' ORDER BY id")]
    assert len(told) == 6 and [t.split(" людей ", 1)[1] for t in told if "ова" not in t.split(":")[0].lower()] == [
        '"Apple UA": створено', '"Apple UA": нова назва "APPLE ua"', '"APPLE ua": влито в групу "Склад", людей там 2 -> 2',
        '"Склад": видалено, людей у ній було 2'], told


async def failures(c, pool) -> None:
    """Whatever breaks, the page gets JSON with the reason in words, and the log the place but not the content."""
    logs = io.StringIO()
    handler = logging.StreamHandler(logs)
    logging.getLogger().addHandler(handler)

    def broken(*_):
        raise RuntimeError("вміст, якому не місце в лозі")
    with patch.object(admin, "hint", broken):
        r = await c.get("/api/chats", headers=ME)
    assert r.status_code == 500 and "збій" in r.json()["error"] and "content-security-policy" in r.headers, r.text
    text = logs.getvalue()
    assert "RuntimeError" in text and "admin.py:" in text and "вміст" not in text and "Traceback" not in text, text

    # the database goes away in the middle of a change
    async with pool.acquire() as con:
        tx = con.transaction()
        await tx.start()
        await con.execute("LOCK TABLE settings IN SHARE MODE")   # reads go on, the write waits
        task = asyncio.create_task(c.post("/api/settings", json={"values": {"poll_sec": 333}}, headers={**ME, "Origin": ORIGIN}))
        for _ in range(200):
            if await con.fetchval("SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE usename = 'admin_app' "
                                  "AND wait_event_type = 'Lock' AND query LIKE '%FROM settings%'"):
                break
            await con.execute("SELECT pg_stat_clear_snapshot()")
            await asyncio.sleep(0.02)
        r = await asyncio.wait_for(task, 10)
        await tx.rollback()
    assert r.status_code == 503 and "база" in r.json()["error"] and "content-security-policy" in r.headers, r.text
    logging.getLogger().removeHandler(handler)


async def several(c, pool) -> None:
    """Every request works with the account it names, and with no other."""
    async def post(path, body, **h):
        return await c.post(path, json=body, headers={**ME, "Origin": ORIGIN, **h})

    async def listed():
        r = await c.get("/api/accounts", headers=ME)
        assert r.status_code == 200, r.text
        return {a["id"]: a for a in r.json()}
    await pool.execute("UPDATE core.accounts SET name = 'Олена' WHERE id = 1")
    await common.set_state(pool, "session", "ok")
    one = (await listed())[1]
    assert (one["title"], one["label"], one["name"], one["session"], one["messages"]) == ("Олена", "", "Олена", "ok", 4)
    assert one["heartbeat"]
    async with pool.acquire() as con, con.transaction():
        assert await schema.create_account(con, 1, 222, "Олена") == 2
        other = await con.fetchval("INSERT INTO core.users (name) VALUES ('чужий') RETURNING id")
        await schema.apply_user(con, other)
        assert await schema.create_account(con, other, 333, "Чужий") == 3
        await schema.create_account(con, 1, 444, "Вимкнений")
        await con.execute("UPDATE core.accounts SET enabled = false WHERE id = 4")
    got = await listed()   # at once: a new account is not hidden by a cached list
    assert [a["title"] for a in got.values()] == ["Олена (1)", "Олена (2)"]
    assert got[2]["session"] is None and got[2]["heartbeat"] is None and got[2]["messages"] == 0

    # the same chat in both accounts: the switch of one leaves the other alone
    await pool.execute("INSERT INTO acc_2.dialogs (id, title, kind) VALUES ($1, 'Друг', 'user')", FRIEND)
    before = [tuple(r) for r in await pool.fetch("SELECT * FROM acc_1.chat_rules ORDER BY chat_id")]
    await pool.execute("DELETE FROM acc_1.state WHERE key = 'rules_changed'")
    assert (await post(f"/api/chats/{FRIEND}?account=2", {"save": True})).status_code == 200
    assert await pool.fetchval("SELECT mode FROM acc_2.chat_rules WHERE chat_id = $1", FRIEND) == "include"
    assert [tuple(r) for r in await pool.fetch("SELECT * FROM acc_1.chat_rules ORDER BY chat_id")] == before
    assert await pool.fetchval("SELECT value FROM acc_2.state WHERE key = 'rules_changed'") == "1"
    assert await pool.fetchval("SELECT count(*) FROM acc_1.state WHERE key = 'rules_changed'") == 0
    assert 'акаунт "Олена (2)"' in await pool.fetchval("SELECT text FROM audit ORDER BY id DESC LIMIT 1")
    assert (await post(f"/api/chats/{RARE}/purge?account=2", {})).status_code == 404   # account 1 has it, 2 does not
    assert [x["title"] for x in (await c.get("/api/chats?account=2", headers=ME)).json()["chats"]] == ["Друг"]

    # closed to the agent: one list for all the accounts of the owner, and every collector hears of it; another user's does not
    for n in (1, 2, 3):
        await pool.execute(f"DELETE FROM acc_{n}.state WHERE key = 'rules_changed'")
    for n in (1, 2):
        await pool.execute(f"INSERT INTO acc_{n}.direct_chats (chat_id) VALUES ($1)", FRIEND)
    assert (await post(f"/api/chats/{FRIEND}/close?account=2", {"closed": True})).status_code == 200
    for n in (1, 2):
        got = {x["id"]: x for x in (await c.get(f"/api/chats?account={n}", headers=ME)).json()["chats"]}[str(FRIEND)]
        assert (got["closed"], got["saved"], got["hint"]) == (True, False, None), (n, got)
        assert await pool.fetchval(f"SELECT value FROM acc_{n}.state WHERE key = 'rules_changed'") == "1", n
    assert await pool.fetchval("SELECT count(*) FROM acc_3.state WHERE key = 'rules_changed'") == 0
    # it is among the chats of account 2 alone now: there it is shown, not as lost in the other
    async def gone_in(n, cid):   # None: not in the list
        return {x["id"]: x["gone"] for x in (await c.get(f"/api/chats?account={n}", headers=ME)).json()["chats"]}.get(str(cid))
    friend = await pool.fetchrow("DELETE FROM acc_1.dialogs WHERE id = $1 RETURNING *", FRIEND)
    assert (await gone_in(1, FRIEND), await gone_in(2, FRIEND)) == (None, False)
    await pool.execute(f"INSERT INTO acc_1.dialogs VALUES ({', '.join(f'${i + 1}' for i in range(len(friend)))})", *friend)
    assert (await post(f"/api/chats/{FRIEND}/close?account=1", {"closed": False})).status_code == 200
    assert await pool.fetchval("SELECT count(*) FROM closed_chats") == 0
    assert await pool.fetchval("SELECT (SELECT count(*) FROM acc_1.direct_chats) + (SELECT count(*) FROM acc_2.direct_chats)") == 0
    got = {x["id"]: x for x in (await c.get("/api/chats?account=1", headers=ME)).json()["chats"]}[str(FRIEND)]
    assert got["hint"] == "add", got   # there was a hint to leave out
    # an account turned off has no collector and no page: neither its list of chats nor what it was to delete counts
    await pool.execute("INSERT INTO acc_2.dialogs (id, title, kind) VALUES (-1013, 'Лише там', 'channel')")
    await pool.execute("INSERT INTO acc_2.chats (id, title, kind) VALUES (-1013, 'Лише там', 'channel')")
    await pool.execute("INSERT INTO acc_2.messages (chat_id, msg_id, date) VALUES (-1013, 1, now())")
    assert (await post("/api/chats/-1013/close?account=2", {"closed": True})).status_code == 200
    assert (await post("/api/chats/-1013/purge?account=2", {})).status_code == 200
    assert (await gone_in(1, -1013), await gone_in(2, -1013)) == (None, False)
    await pool.execute("UPDATE core.accounts SET enabled = false WHERE id = 2")
    assert await gone_in(1, -1013) is True
    r = await post("/api/chats/-1013/close?account=1", {"closed": False})
    assert r.status_code == 200 and await pool.fetchval("SELECT count(*) FROM closed_chats") == 0, r.text
    await pool.execute("UPDATE core.accounts SET enabled = true WHERE id = 2")
    for t, col in (("dialogs", "id"), ("messages", "chat_id"), ("purge_requests", "chat_id"), ("chats", "id")):
        await pool.execute(f"DELETE FROM acc_2.{t} WHERE {col} = -1013")
    # a supergroup and the group it grew from are one chat, whichever account has seen it grow; not an account of another user
    old, new = -77, -1000000000077
    await pool.execute("INSERT INTO acc_1.dialogs (id, title, kind) VALUES ($1, 'Група', 'group'), ($2, 'Група', 'supergroup')", old, new)
    await pool.execute("INSERT INTO acc_2.state (key, value) VALUES ('migrated:-77', $1)", str(new))
    await pool.execute("INSERT INTO acc_3.state (key, value) VALUES ('migrated:-77', '-1000000000099')")
    for cid in (old, new):
        await pool.execute("DELETE FROM audit")
        assert (await post(f"/api/chats/{cid}/close?account=1", {"closed": True})).status_code == 200
        assert {r[0] for r in await pool.fetch("SELECT chat_id FROM closed_chats")} == {old, new}, cid
        assert (await post(f"/api/chats/{cid}/close?account=1", {"closed": False})).status_code == 200
        assert await pool.fetchval("SELECT count(*) FROM closed_chats") == 0, cid
        assert await pool.fetchval("SELECT count(*) FROM audit") == 2, cid
    await pool.execute("DELETE FROM acc_1.dialogs WHERE id IN ($1, $2)", old, new)
    await pool.execute("DELETE FROM acc_2.state WHERE key LIKE 'migrated:%'")
    await pool.execute("DELETE FROM acc_3.state WHERE key LIKE 'migrated:%'")

    # settings: the account's own differ, the user's are common; read at the same time, no mixing
    assert (await post("/api/settings?account=2", {"values": {"poll_sec": 600, "quiet_from": 20}})).status_code == 200

    async def read(n):
        d = (await c.get("/api/settings" + (f"?account={n}" if n else ""), headers=ME)).json()
        v = {i["key"]: i["value"] for g in d["groups"] for i in g["items"]}
        return v["poll_sec"], v["quiet_from"]
    assert await asyncio.gather(*(read(n) for n in (1, 2, None) * 5)) == [(301, 20), (600, 20), (301, 20)] * 5
    d = (await c.get("/api/settings?account=2", headers=ME)).json()
    assert {g["id"]: g["shared"] for g in d["groups"]} == \
        {"voice": True, "photo": True, "alerts": True, "store": False, "work": False}
    # the copy is of the whole database, though only account 1 knows of it
    await common.set_state(pool, "backup:last", "x")
    s1, s2 = [(await c.get(f"/api/status?account={n}", headers=ME)).json() for n in (1, 2)]
    assert s2["backup"] == s1["backup"] is not None and (s1["messages"], s2["messages"]) == (4, 0)
    await pool.execute("UPDATE core.accounts SET enabled = false WHERE id = 1")
    assert (await c.get("/api/status?account=2", headers=ME)).json()["backup"] == s1["backup"]
    await pool.execute("UPDATE core.accounts SET enabled = true WHERE id = 1")
    # both accounts write in one group: the owner is not a new person in either
    await pool.execute("UPDATE core.accounts SET tg_id = 51 WHERE id = 1")
    for acc, chat in ((1, FOLDER), (2, FRIEND)):
        await pool.execute(f"INSERT INTO acc_{acc}.people (id, name) VALUES (51, 'Я'), (222, 'Знову я') ON CONFLICT DO NOTHING")
        await pool.execute(f"INSERT INTO acc_{acc}.chats (id) VALUES ($1) ON CONFLICT DO NOTHING", chat)
        await pool.execute(f"INSERT INTO acc_{acc}.messages (chat_id, msg_id, date, sender_id) VALUES ($1, 301, now(), 51), ($1, 302, now(), 222)", chat)
        got = (await c.get(f"/api/people?account={acc}", headers=ME)).json()["people"]
        assert not {"51", "222"} & {p["person_id"] for p in got} and len(got) == 2, got
        await pool.execute(f"DELETE FROM acc_{acc}.messages WHERE msg_id IN (301, 302)")

    # unknown, another user's, disabled, not a number, two at once
    for bad in ("99", "3", "4", "0", "-1", "", "x", "\u0662", "9" * 30, "1&account=2"):
        for path in ("status", "chats", "people", "settings"):
            r = await c.get(f"/api/{path}?account={bad}", headers=ME)
            assert r.status_code == 404 and "акаунта" in r.json()["error"], (path, bad, r.text)
        assert (await post(f"/api/chats/{FRIEND}?account={bad}", {"save": False})).status_code == 404

    # labels: agents choose an account by its title
    async def label(n, text, **h):
        return await post(f"/api/accounts/{n}", {"label": text}, **h)
    assert (await label(2, "Робочий", Origin="https://evil.test")).status_code == 403
    assert (await label(2, "  Мій   робочий ")).status_code == 200
    got = await listed()
    assert (got[1]["title"], got[2]["title"], got[2]["label"], got[2]["name"]) == ("Олена", "Мій робочий", "Мій робочий", "Олена")
    for text in ("мій РОБОЧИЙ", "123", "х" * 41, "а\x00б", 5, None):
        assert (await label(1, text)).status_code in (400, 409), text
    assert (await label(2, "олена")).status_code == 409   # another account's title
    assert (await label(2, "х" * 40)).status_code == 200 and (await label(2, "х" * 40)).status_code == 200
    assert (await label(2, "")).status_code == 200 and (await listed())[2]["title"] == "Олена (2)"
    assert (await label(1, "олена (2)")).status_code == 409   # a generated title counts too
    assert (await label(1, "Олена")).status_code == 409       # the name the other one has without its number
    for n in (3, 4, 99):
        assert (await label(n, "Чужий")).status_code == 404
    assert await pool.fetchval("SELECT count(*) FROM core.accounts WHERE label <> ''") == 0
    await pool.execute("UPDATE core.accounts SET name = 'Ірина' WHERE id = 2")
    assert (await label(1, "ірина")).status_code == 409 and (await label(1, "Інша")).status_code == 200
    await pool.execute("UPDATE core.accounts SET label = 'ОЛЕНА' WHERE id = 2")   # the name account 1 would go back to
    r = await label(1, "")
    assert r.status_code == 409 and (await listed())[1]["title"] == "Інша", r.text
    await pool.execute("UPDATE core.accounts SET label = ''")
    both = await asyncio.gather(label(1, "Однаковий"), label(2, "однаковий"))
    assert sorted(r.status_code for r in both) == [200, 409]


async def connect(c, pool) -> None:
    """The panel passes a sign-in on to the connector, says who the user is itself, and writes down nothing."""
    logs, seen, answer = io.StringIO(), [], {}
    handler = logging.StreamHandler(logs)
    root = logging.getLogger()
    root.addHandler(handler)
    level, root.level = root.level, logging.DEBUG

    async def stand_in(request):
        assert request.headers["X-Connector-Token"] == TOKEN
        seen.append((request.path, await request.json()))
        await asyncio.sleep(answer.get("sleep", 0))
        if "text" in answer:
            return web.Response(text=answer["text"], status=answer.get("status", 200))
        return web.json_response(answer["json"], status=answer.get("status", 200))

    async def post(step, body, **h):
        return await c.post(f"/api/connect/{step}", json=body, headers={**ME, "Origin": ORIGIN, **h})
    r = await post("start", {})   # nobody listens there yet
    assert r.status_code == 503 and "сервіс входу" in r.json()["error"], r.text
    app = web.Application()
    app.router.add_post("/{step}", stand_in)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 8098).start()

    view = {"state": "qr", "qr": "data:image/svg+xml,x", "hint": "", "error": ""}
    answer["json"] = {"id": "abc", **view}
    r = await post("start", {"user_id": 7, "junk": 1})
    assert r.status_code == 200 and r.json() == {"id": "abc", **view}
    assert seen.pop() == ("/start", {"user_id": 1, "account_id": None})
    assert (await post("start", {"user_id": 7, "account_id": 2})).status_code == 200
    assert seen.pop() == ("/start", {"user_id": 1, "account_id": 2})
    assert "почато вхід у Telegram в акаунт" in await pool.fetchval("SELECT text FROM audit ORDER BY id DESC LIMIT 1")
    # the note in the audit fails or hangs: the page still gets the id, nobody else has it
    async def broken(*_):
        raise asyncpg.PostgresError(PASSWORD)

    async def hangs(*_):
        await asyncio.Event().wait()
    for fail in (broken, hangs):
        with patch.object(admin, "audit", fail), patch.object(admin, "AUDIT_SEC", 0.1):
            r = await post("start", {})
        assert r.status_code == 200 and r.json()["id"] == "abc", r.text
        assert seen.pop()[0] == "/start"
    for bad, status in ((3, 404), (4, 404), (99, 404), ("2", 400), (True, 400)):   # not his, disabled, unknown
        assert (await post("start", {"account_id": bad})).status_code == status, bad
    answer["json"] = {**view, "state": "password"}
    assert (await post("password", {"id": "abc", "value": PASSWORD, "user_id": 7})).json()["state"] == "password"
    assert seen.pop() == ("/password", {"id": "abc", "value": PASSWORD})
    assert (await post("state", {"id": "abc"})).status_code == 200 and seen.pop() == ("/state", {"id": "abc"})
    answer["json"] = {"ok": True}
    assert (await post("cancel", {"id": "abc"})).json() == {"ok": True}
    seen.clear()

    # not from the page, nobody signed in, no such step, not what the step takes: the connector hears nothing
    for h in ({"Origin": "https://evil.test"}, {"Origin": ""}, {"Remote-Email": "x@y.z"}, {"Content-Type": "text/plain"}):
        assert (await post("password", {"id": "abc", "value": PASSWORD}, **h)).status_code == 403, h
    r = await c.post("/api/connect/start", json={}, headers=ME)
    assert r.status_code == 403
    assert (await post("logout", {"id": "abc"})).status_code == 404
    assert (await c.get("/api/connect/state", headers=ME)).status_code in (404, 405)
    for body in ([], {}, {"id": 5}, {"id": "abc"}, {"id": "abc", "value": 5}, {"id": "abc", "value": ""}):
        assert (await post("password", body)).status_code == 400, body
    assert (await post("password", {"id": "abc", "value": "x" * 5000})).status_code == 400
    assert (await post("password", {"id": "abc", "value": "x" * 70000})).status_code == 413
    assert not seen

    # its refusals are for the person, its troubles are not
    for status, text in ((409, "уже триває інший вхід"), (404, "такого входу немає")):
        answer.update(status=status, json={"error": text})
        r = await post("password", {"id": "abc", "value": PASSWORD})
        assert (r.status_code, r.json()["error"]) == (status, text)
    for status in (401, 500, 302):
        answer.update(status=status, json={"error": "unauthorized"})
        r = await post("password", {"id": "abc", "value": PASSWORD})
        assert r.status_code == 503 and "сервіс входу" in r.json()["error"], r.text
    answer.update(status=200, text=PASSWORD)   # not JSON
    assert (await post("password", {"id": "abc", "value": PASSWORD})).status_code == 503
    answer.update(sleep=5)
    with patch.object(admin, "CONNECT_SEC", 0.1):
        r = await post("password", {"id": "abc", "value": PASSWORD})
    assert r.status_code == 503 and "сервіс входу" in r.json()["error"]
    await runner.cleanup()
    root.removeHandler(handler)
    root.level = level
    text = logs.getvalue()
    assert "/api/connect/password" in text and PASSWORD not in text and "abc" not in text and TOKEN not in text, text


async def ten_accounts(c, pool) -> None:
    """Every page of ten accounts opened at once: the role may open only so many connections, however many accounts."""
    async with pool.acquire() as con, con.transaction():
        for i in range(8):
            await schema.create_account(con, 1, 1000 + i, f"Акаунт {i}")
    ids = await pool.fetch("SELECT id FROM core.accounts WHERE enabled AND user_id = 1")
    assert len(ids) == 10
    paths = [f"/api/{page}?account={r['id']}" for r in ids for page in ("status", "chats", "people", "settings")]
    got = await asyncio.gather(*(c.get(path, headers=ME, timeout=60) for path in (*paths, *["/api/accounts"] * 5)))
    assert {r.status_code for r in got} == {200}, [r.text for r in got if r.status_code != 200]
    # each page is of the account it names, whichever connection served it
    await pool.execute("DO $$ BEGIN FOR i IN 1..12 LOOP IF i NOT IN (3, 4) THEN EXECUTE format("
                       "'INSERT INTO acc_%s.dialogs (id, title, kind) VALUES (9, ''чат %s'', ''user'')', i, i); END IF; END LOOP; END $$")
    got = await asyncio.gather(*(c.get(f"/api/chats?account={r['id']}", headers=ME, timeout=60) for r in ids for _ in range(3)))
    titles = [next(x["title"] for x in r.json()["chats"] if x["id"] == "9") for r in got]
    assert titles == [f"чат {r['id']}" for r in ids for _ in range(3)], titles


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
