# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Web panel of the owner: is the collector alive, which chats are saved, and a switch for each chat.

It also holds the directory of people (who is who, for the agent), deletes what is stored of a chat, says which chats
agents see (sight.py), and keeps the settings (settings.py) and the keys of the recognition services. A key goes in and
never comes out: the role cannot read it.

What it can reach is decided by the database role admin_app (schema/*.sql): counts and dates of messages, chat titles,
the rules of chats, the directory. It cannot read message text, files or who sent which message, and has no Telegram
session; of the files agents want to send it gets the one of a request that waits, for the owner to look at. Deleting is only asked for here (purge_requests); the collector does it.

Every request names the Telegram account it is about (?account=<id>, by default the first one): two tabs may show two
accounts. Signing in to Telegram is the work of the connector (connector.py): the panel passes the steps on, says itself
who the user is, and neither keeps nor logs what was typed.

Here the owner also allows an app to be connected (oauth.py) and takes it back. The page of that is /oauth/authorize, where the app sends him.

Who enters: Pangolin signs the user in and sets Remote-Email (it overwrites whatever the client sent). The panel
listens only on the edge address (ADMIN_BIND), where nothing but Pangolin and the gateway lives, refuses the gateway (GATEWAY_IP), and lets in only
ADMIN_EMAILS. A change must be JSON sent from the panel's own page (Origin), so another site cannot click for the owner.
"""
import asyncio
import json
import logging
import os
import re
import secrets
import shutil
import time
import traceback
from pathlib import Path
from urllib.parse import quote

import aiohttp
import asyncpg
from aiohttp import web

from . import accounts, ahead, chats as chat_actions, confirm, courier, groups, journal, oauth, outgoing, permits, schema, settings, sight
from .accounts import Account
from .common import PANEL_NOTE, REGULAR_NOTE
from .config import SERVICE_CHATS, Config, cfg
from .lang import tr

log = logging.getLogger("admin")

# the built pages (panel/, npm run build): the image puts them here (Dockerfile); WEB_DIR=panel/dist for a run without it
WEB = Path(os.environ.get("WEB_DIR") or Path(__file__).resolve().parent / "web")
DECISION = {"topic": 100, "text": 2000, "note": 500}   # as in remember_decision and update_decision
PERSON = {"name": 80, "role": 80, "note": 300}   # the same limits as set_person of the MCP
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".woff2": "font/woff2"}
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                               "img-src 'self' data:; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
}
ASSETS = "/assets/"   # names with a hash of the content: a new build has new names, so the browser may keep them
ASSETS_CACHE = "private, max-age=31536000, immutable"
PACKED = ("text/", "application/json", "image/svg+xml")   # what gets smaller on the way; the fonts already are
LABEL = 40            # characters of the owner's own name for an account
CONNECT_SEC = 60.0    # the connector answers a step within 20 s, ending a session it no longer needs takes longer
APP_SEC = 12.0        # the courier gives an app 10 s to say who it is
ASK_SEC = 600.0       # the owner may take that long to allow it
AUDIT_SEC = 5.0       # the note about a sign-in that has already begun never holds back its answer for longer
NO_CONNECTOR = tr("the sign-in service does not answer now, try again in a minute", "сервіс входу зараз не відповідає, спробуй за хвилину")
BAD = tr("the request is wrong, reload the page", "неправильний запит, онови сторінку")
CONNECT = {"start", "state", "phone", "code", "password", "cancel"}


def user_id() -> int:
    """Whose accounts the panel shows. The only user so far; later the one Remote-Email belongs to."""
    return 1


def mine_at() -> str:
    """Where the tables of that user are."""
    return f"u_{user_id()}."


def names(value: str) -> set[str]:
    return {x.strip().lower() for x in value.split(",") if x.strip()}


def plan(in_folder: bool, save: bool) -> str | None:
    """The rule that gives the wanted state: none when the folder alone already gives it."""
    if save:
        return None if in_folder else "include"
    return "exclude" if in_folder else None


def hint(c: Config, kind: str, saved: bool, days: int | None, rule: str | None, note: str | None, in_folder: bool) -> str | None:
    """The owner's rule for personal chats: saved when they talk a few times a week. Chats he named himself (the
    folder, rules with any other note) are his decision and get no hint."""
    if kind != "user" or days is None:
        return None
    if not saved and rule != "exclude" and days >= c.regular_days:
        return "add"
    if saved and not in_folder and rule == "include" and (note or "").startswith(REGULAR_NOTE) and days < c.regular_days:
        return "drop"
    return None


HERE = tr("panel, ", "адмінка, ")   # of the journal: a change made on this page


def of_chat(title: str, chat_id: int) -> str:
    """What such an entry of the journal is about."""
    return tr(f'chat "{title[:200] or chat_id}": ', f'чат "{title[:200] or chat_id}": ')


async def audit(con, text: str) -> None:
    """Of what cannot be put back; the rest goes through journal.change() or record()."""
    await journal.told(con, HERE + text, owner=True)


def losing(new: dict[str, tuple]) -> web.Response | None:
    """The next cleanup deletes for good: never by one click."""
    less = ", ".join(settings.SETTINGS[k].label for k, (was, v) in new.items() if settings.SETTINGS[k].shrink and v < was)
    return web.json_response({"error": tr(f"this will delete a part of what is saved: {less}", f"це видалить частину збереженого: {less}"),
                              "sure": True, "deletes": True}, status=409) if less else None


def shown(text: str) -> str:
    """Written by other people: without the marks that turn the direction of the text around it (U+202E and others)."""
    return re.sub("[\u202a-\u202e\u2066-\u2069]", "", text)


def where(e: Exception) -> str:
    """The calls down to the error, for the log: its own text may quote what was typed or stored."""
    return " > ".join(f"{Path(f.f_code.co_filename).name}:{line}" for f, line in traceback.walk_tb(e.__traceback__))


def told(body: dict) -> bool | None:
    """What he has said of the messages that agents have scheduled where he takes something from them (ahead.py): whether to cancel them;
    None before he was asked, and the answer to that is Ahead."""
    if not isinstance(cancel := body.get("cancel"), bool | None):
        raise TypeError
    return cancel


class Refused(Exception):
    """str() is the reason shown to the owner."""


def plain(title: str) -> str:
    return " ".join(title.split())


async def rename(con: asyncpg.Connection, account_id: int, label: str) -> None:
    """Set the owner's name of an account. The caller holds the transaction: a refusal rolls it back.
    Agents choose an account by its title, whatever the case, so no two may look the same."""
    await con.fetch("SELECT id FROM core.accounts WHERE user_id = $1 ORDER BY id FOR UPDATE", user_id())   # one at a time

    async def others() -> set[str]:   # base: a title carries a number only because of a namesake
        rows = await con.fetch("SELECT t.title, coalesce(nullif(a.label, ''), a.name) AS base FROM core.account_titles t "
                               "JOIN core.accounts a USING (id) WHERE t.enabled AND t.user_id = $1 AND t.id <> $2",
                               user_id(), account_id)
        return {plain(x).lower() for r in rows for x in r}
    if label and label.lower() in await others():
        raise Refused(tr("another account already has this name", "так уже зветься інший акаунт"))
    await con.execute("UPDATE core.accounts SET label = $2 WHERE id = $1", account_id, label)
    title = await con.fetchval("SELECT title FROM core.account_titles WHERE id = $1", account_id)
    if plain(title).lower() in await others():   # an empty label: the name in Telegram may be another one's label
        raise Refused(tr("the name is the same as that of another account", "назва збігається з іншим акаунтом"))


def load_pages(folder: Path) -> dict[str, tuple[bytes, str]]:
    """Address -> content and type of every file the panel serves: nothing else can be asked for. All as they were built, but the page
    itself is told our language (panel/src/lib/lang.ts). Without a complete build the panel does not start: an error in the log is
    better than a blank page."""
    names = {"/": "index.html", "/theme.js": "theme.js", "/icon.svg": "icon.svg"}
    names |= {ASSETS + f.name: "assets/" + f.name for f in sorted(folder.glob("assets/*")) if f.is_file()}
    names |= {oauth.AUTHORIZE: "index.html"} if cfg.mcp_origin else {}
    missing = [n for n in names.values() if not (folder / n).is_file()]
    if not missing:
        html = (folder / "index.html").read_text(encoding="utf-8")
        missing = [p[1:] for p in re.findall(r'(?:src|href)="(/[^"]+)"', html) if p not in names]
    if missing:
        raise SystemExit(f"the panel's pages are not built, missing in {folder}: {', '.join(missing)}. The image builds "
                         "them itself (Dockerfile); without it: npm run build in panel/ and WEB_DIR=panel/dist")

    def content(n: str) -> bytes:
        body = (folder / n).read_bytes()
        return re.sub(rb'<html lang="\w+">', b'<html lang="%s">' % cfg.lang.encode(), body, count=1) if n == "index.html" else body
    return {path: (content(n), TYPES.get(Path(n).suffix, "application/octet-stream")) for path, n in names.items()}


def build_app(emails: set[str], origin: str, connector_url: str = "", connector_token: str = "",
              gateway: str = "") -> web.Application:
    pages = load_pages(WEB)
    # 6 for all accounts together. tries=1: a page gets its error at once
    pools = accounts.Pools(os.environ["ADMIN_DATABASE_URL"], 6, tries=1, connect=5)
    pools.ttl = 0   # an account just connected must open at once

    async def mine() -> list[Account]:
        return [a for a in await pools.all() if a.user_id == user_id()]

    async def choose(request: web.Request) -> None:
        """The account of the request, its pool and settings; a wrong one is an error, never another account."""
        accs, given = await mine(), request.query.getall("account", None)
        if given is None:
            a = accs[0] if accs else None
        else:
            a = next((a for a in accs if given == [str(a.id)]), None)
        if a is None:
            raise web.HTTPNotFound(reason=tr("there is no such account or it is turned off", "такого акаунта немає або його вимкнено"))
        request["db"], request["id"] = await pools.get(a), a.id
        request["cfg"] = await settings.values(request["db"])
        request["account"] = tr(f'account "{plain(a.title)[:60]}", ', f'акаунт "{plain(a.title)[:60]}", ') if len(accs) > 1 else ""   # for the audit

    def saved_folders(c: Config) -> set[str]:
        return {f.lower() for f in c.folders}

    @web.middleware
    async def gate(request: web.Request, handler):
        if request.path == "/healthz":
            return web.Response(text="ok")
        who = request.headers.getall("Remote-Email", [])
        if gateway and request.remote == gateway:   # the internet talks to it, and it has no business here: taken over, it would name the owner
            log.warning("the gateway asked for %s: refused", request.path[:80])
            res = web.json_response({"error": tr("no access", "немає доступу")}, status=403)
        elif len(who) != 1 or who[0].strip().lower() not in emails:
            res = web.json_response({"error": tr("no access", "немає доступу")}, status=403)
        elif request.method not in ("GET", "HEAD") and (
                request.content_type != "application/json" or request.headers.get("Origin", "").lower() != origin):
            res = web.json_response({"error": tr("the request did not come from a page of the panel", "запит прийшов не зі сторінки адмінки")}, status=403)
        else:
            try:
                if request.path.startswith("/api/") and not request.path.startswith(("/api/accounts", "/api/apps", "/api/connect/")):
                    await choose(request)
                res = await handler(request)
            except ahead.Ahead as e:
                res = web.json_response({"error": str(e), "scheduled": e.n}, status=409)
            except web.HTTPException as e:
                why = tr("too much text in one request", "забагато тексту в одному запиті") if e.status == 413 else e.reason
                res = web.json_response({"error": why}, status=e.status)
            except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError, TimeoutError) as e:
                log.warning("%s: %s at %s", request.path, type(e).__name__, where(e))
                res = web.json_response({"error": tr("the database is not available now, try again in a minute",
                                                     "база зараз недоступна, спробуй за хвилину")}, status=503)
            except Exception as e:  # noqa: BLE001 - the page takes an answer that is not JSON for a sign-in that has ended
                log.error("%s: %s at %s", request.path, type(e).__name__, where(e))
                res = web.json_response({"error": tr("the panel has failed, try again", "збій панелі, спробуй ще раз")}, status=500)
        res.headers.update(HEADERS)
        if res.status == 200 and request.path.startswith("/api/"):
            res.headers["X-Time-Zone"] = cfg.tz   # the dates on the page are of the same days as those counted here
        if res.status == 200 and request.path.startswith(ASSETS):   # a refusal is never kept
            res.headers["Cache-Control"] = ASSETS_CACHE
        if request.method == "GET" and res.status == 200 and res.content_type.startswith(PACKED):
            res.enable_compression()
        return res

    async def page(request: web.Request):
        body, mime = pages[request.path]
        return web.Response(body=body, content_type=mime, charset=None if mime.startswith(("font/", "application/")) else "utf-8")

    async def status(request: web.Request):
        pool = request["db"]
        st = {r["key"]: r for r in await pool.fetch("SELECT key, value, updated_at FROM v_admin_state")}
        row = await pool.fetchrow(
            "SELECT count(*) AS n, min(date) AS since, coalesce(sum(media_size) FILTER (WHERE media_status = 'stored'), 0) "
            "AS files, count(*) FILTER (WHERE media_status = 'stored') AS nfiles FROM messages WHERE NOT deleted")
        disk = shutil.disk_usage("/")   # the container's root lies on the server's disk

        # the copy is of the whole database, but only the first account has the note, also while it is disabled
        backup = await pool.fetchval("SELECT updated_at FROM " + schema.schema_name("account", 1)
                                     + ".v_admin_state WHERE key = 'backup:last'")

        def at(key):
            return st[key]["updated_at"].isoformat() if key in st else None
        c = request["cfg"]
        problems = json.loads(st["problems"]["value"]) if "problems" in st else []
        if "media:skipped" in st:   # reader/supervisor.py: they stay there until someone sorts them out by hand
            names = json.loads(st["media:skipped"]["value"])
            listed = ", ".join(names[:20]) + (tr(f" and {len(names) - 20} more", f" і ще {len(names) - 20}") if len(names) > 20 else "")
            problems.append(tr(f"Old files were not moved to the folder of the account, because such names are there already: {listed}",
                               f"Старі файли не перенесено в теку акаунта, бо такі назви там уже є: {listed}"))
        return web.json_response({
            "session": st["session"]["value"] if "session" in st else None, "session_at": at("session"),
            "heartbeat": at("heartbeat"), "backup": backup.isoformat() if backup else None,
            "problems": [shown(p) for p in problems],
            "messages": row["n"], "since": row["since"].isoformat() if row["since"] else None,
            "files": int(row["files"]), "nfiles": row["nfiles"],
            "disk_free": disk.free, "disk_total": disk.total,
            "text_days": c.text_retention_days, "file_days": c.retention_days, "regular_days": c.regular_days,
        })

    async def chats(request: web.Request):
        pool = request["db"]
        # closed and in the list of no account any more: shown in each while it is closed, or nobody could open it
        lost = [r["chat_id"] for r in await pool.fetch("SELECT chat_id FROM closed_chats")]
        for acc in await own_schemas(pool, "AND enabled") if lost else ():
            lost = [r[0] for r in await pool.fetch(f"SELECT x FROM unnest($1::bigint[]) x WHERE x NOT IN (SELECT id FROM {acc}.dialogs)", lost)]
        # gone: no longer among the dialogs (left, deleted there), but with an archive or a rule. Of a chat that is gone
        # or not saved all that is stored is counted, hidden messages too: what can be deleted must not read as nothing
        rows = await pool.fetch(
            """WITH m AS (SELECT chat_id, count(*) AS n, min(date) AS since, max(date) AS last,
                      coalesce(sum(media_size) FILTER (WHERE media_status = 'stored'), 0) AS files,
                      count(DISTINCT date::date) FILTER (WHERE date >= date_trunc('day', now()) - interval '29 days') AS days FROM messages WHERE NOT deleted OR chat_id NOT IN (SELECT id FROM dialogs)
                      OR chat_id NOT IN (SELECT id FROM chats WHERE enabled) GROUP BY chat_id),
               d AS (SELECT id, title, kind, username, folders, last_date, false AS gone FROM dialogs UNION ALL
                     SELECT chat_id, coalesce(c.title, ''), coalesce(c.kind, ''), NULL, '{}', m.last, true
                     FROM (SELECT chat_id FROM m UNION SELECT chat_id FROM chat_rules WHERE mode = 'include'
                           UNION SELECT chat_id FROM chosen_chats UNION SELECT unnest($2::bigint[])) x
                     LEFT JOIN m USING (chat_id) LEFT JOIN chats c ON c.id = chat_id
                     WHERE chat_id NOT IN (SELECT id FROM dialogs))
               SELECT d.id, coalesce(nullif(d.title, ''), x.title, s.title, '') AS title, d.kind, d.username, d.folders, d.last_date, d.gone, coalesce(c.enabled, false) AS saved,
                      c.backfill_done AND c.synced_msg_id IS NOT NULL AS done, p.chat_id IS NOT NULL AS purging,
                      x.chat_id IS NOT NULL AS closed, w.chat_id IS NOT NULL AS direct, k.chat_id IS NOT NULL AS wakes, r.mode, r.note, coalesce(m.n, 0) AS n, m.since, m.days, coalesce(m.files, 0) AS files, a.days30, a.capped,
                      s.chat_id IS NOT NULL OR EXISTS (SELECT 1 FROM chosen_chats o JOIN v_admin_state g ON
                          (g.key, g.value) IN (('migrated:' || o.chat_id, d.id::text), ('migrated:' || d.id, o.chat_id::text))) AS chosen
               FROM d LEFT JOIN chats c ON c.id = d.id LEFT JOIN chat_rules r ON r.chat_id = d.id
               LEFT JOIN m ON m.chat_id = d.id LEFT JOIN activity a ON a.chat_id = d.id
               LEFT JOIN purge_requests p ON p.chat_id = d.id LEFT JOIN closed_chats x ON x.chat_id = d.id
               LEFT JOIN direct_chats w ON w.chat_id = d.id LEFT JOIN wake_chats k ON k.chat_id = d.id LEFT JOIN chosen_chats s ON s.chat_id = d.id WHERE NOT d.id = ANY($1::bigint[]) ORDER BY d.last_date DESC NULLS LAST""", list(SERVICE_CHATS), lost)
        me, seen = await own_id(pool), await sight.now(pool)
        c = request["cfg"]
        out, folders, work = [], saved_folders(c), {f.lower() for f in settings.work_folders(c)}
        every = json.loads(await pool.fetchval("SELECT value FROM v_admin_state WHERE key = 'folders'") or "[]")
        picked = {r["name"].lower(): {"name": r["name"], "found": r["name"].lower() in {f.lower() for f in every}, "n": 0}
                  for r in await pool.fetch("SELECT name FROM chosen_folders ORDER BY lower(name)")}
        for r in rows:
            fl = {f.lower() for f in r["folders"]}
            by = [picked[f] for f in picked if f in fl]
            for f in by:
                f["n"] += not r["closed"]
            in_folder = bool(fl & folders)
            want = not r["closed"] and (r["mode"] == "include" or (in_folder and r["mode"] != "exclude"))
            days = (r["days"] or 0) if r["saved"] else r["days30"]
            out.append({
                "id": str(r["id"]), "kind": r["kind"],
                "title": tr("Saved Messages", "Збережене") if r["id"] == me else shown(r["title"]) or r["username"] or str(r["id"]),
                "files": int(r["files"]), "purging": r["purging"] and r["n"] > 0,
                "username": r["username"], "work": bool(fl & work), "in_folder": in_folder,
                "saved": want, "closed": r["closed"], "gone": r["gone"], "own": r["id"] == me,
                # agents: what they see now; chosen and by_folder hold also while they see all the chats. To write there at once they have to see it
                "sees": seen.sees(r["id"]), "chosen": r["chosen"], "by_folder": by[0]["name"] if by else None, "direct": r["direct"] and seen.sees(r["id"]),
                "wakes": bool(cfg.mcp_origin) and r["wakes"] and want and seen.sees(r["id"]),   # a new message here wakes the apps that asked for it
                "pending": want != r["saved"] and not r["gone"],   # asked for, the collector has not picked it up yet
                "done": bool(r["done"]) if r["saved"] else None,
                "note": r["note"], "n": r["n"], "since": r["since"].isoformat() if r["since"] else None,
                "last": r["last_date"].isoformat() if r["last_date"] else None,
                "days": days, "capped": bool(r["capped"]) and not r["saved"],
                # the days of a chat whose history is still being read are those read so far
                "hint": None if r["gone"] or r["closed"] else hint(c, r["kind"], want, None if r["saved"] and not r["done"] else days,
                                                    r["mode"], r["note"], in_folder),
            })
        return web.json_response({"chats": out, "wake_on": bool(cfg.mcp_origin), "sight": {"only": seen.chosen is not None, "folders": list(picked.values()), "all": every}})

    async def own_schemas(db, which: str = "") -> list[str]:
        """Of all the accounts of the user, whichever one the page shows. One turned off has no page and no collector."""
        return [schema.schema_name("account", r["id"]) for r in await db.fetch(
            f"SELECT id FROM core.account_titles WHERE user_id = $1 {which} ORDER BY id", user_id())]

    async def own_id(pool) -> int | None:
        """Of Saved Messages: the owner himself."""
        return json.loads(await pool.fetchval("SELECT value FROM v_admin_state WHERE key = 'me'") or "{}").get("id")

    async def find(pool, chat_id: int) -> asyncpg.Record:
        """The chat of a request, with its rule; gone: see chats()."""
        d = None if chat_id in SERVICE_CHATS else await pool.fetchrow(
            """SELECT d.*, r.mode, EXISTS (SELECT 1 FROM closed_chats x WHERE x.chat_id = d.id) AS closed FROM (SELECT id, title, folders, false AS gone FROM dialogs
                                        UNION ALL SELECT id, title, '{}', true FROM chats
                                        UNION ALL SELECT chat_id, '', '{}', true FROM chat_rules
                                        UNION ALL SELECT chat_id, title, '{}', true FROM closed_chats
                                        UNION ALL SELECT chat_id, title, '{}', true FROM chosen_chats) d
               LEFT JOIN chat_rules r ON r.chat_id = d.id WHERE d.id = $1 ORDER BY d.gone, d.title DESC LIMIT 1""", chat_id)
        if d is None:
            raise web.HTTPNotFound(reason=tr("there is no such chat any more, reload the page", "такого чату вже немає, онови сторінку"))
        return d

    async def switch(request: web.Request):
        try:
            chat_id, body = int(request.match_info["id"]), await request.json()
            save = body["save"]
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        if not isinstance(save, bool):
            raise web.HTTPBadRequest(reason=BAD)
        pool = request["db"]
        d = await find(pool, chat_id)
        if d["closed"]:
            return web.json_response({"error": tr("the chat is closed to the agent: open it first", "чат закрито для агента: спершу відкрий його")}, status=409)
        if save and d["gone"]:
            return web.json_response({"error": tr("the chat is no longer in Telegram: it can be turned off, or what is saved of it deleted",
                                                  "чату вже немає в Telegram: його можна вимкнути або видалити збережене")}, status=409)
        mode = plan(bool({f.lower() for f in d["folders"]} & saved_folders(request["cfg"])), save)
        note = f"{REGULAR_NOTE}, {PANEL_NOTE}" if save and body.get("regular") is True else PANEL_NOTE
        async with pool.acquire() as con, con.transaction():
            if save:
                await con.execute("DELETE FROM purge_requests WHERE chat_id = $1", chat_id)
            else:   # an agent may save it again, and only the owner lets a chat wake an app
                await con.execute("DELETE FROM wake_chats WHERE chat_id = $1", chat_id)
            await journal.change(con, HERE + request["account"] + of_chat(d["title"], chat_id)
                                 + (tr("save", "зберігати") if save else tr("do not save", "не зберігати")),
                                 "rule", chat_id, mode and {"mode": mode, "note": note}, account_id=request["id"], chat_id=chat_id, owner=True)
        return web.json_response({"ok": True})

    async def close(request: web.Request):
        """Close a chat to the agent, or open it: in every account of the owner, a group is the same one in each. A
        supergroup and the group it grew from are one chat under two ids, with one title. The rule stays for the day it is
        opened again."""
        try:
            chat_id, body = int(request.match_info["id"]), await request.json()
            closed, cancel = body["closed"], told(body)
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        if not isinstance(closed, bool):
            raise web.HTTPBadRequest(reason=BAD)
        pool, n = request["db"], 0
        d = await find(pool, chat_id)
        async with pool.acquire() as con, con.transaction():
            ids = await chat_actions.ids(con, chat_id)
            direct = closed and await writes_at_once(con, ids)
            was, woke = await journal.state(con, "close", json.dumps(ids)), await waking(con)
            try:
                changed = await chat_actions.close(con, ids, d["title"]) if closed else await chat_actions.reopen(con, ids)
            except ValueError as e:
                return web.json_response({"error": str(e)}, status=409)
            if changed:
                await journal.record(con, HERE + of_chat(d["title"], chat_id)
                                     + (tr("closed to the agent", "закрито для агента") if closed else tr("open to the agent", "відкрито для агента")),
                                     "close", json.dumps(ids), was, account_id=request["id"], chat_id=chat_id, owner=True)
                n = await ahead.settle(con, [r for r in await ahead.found(con, mine_at()) if r["chat_id"] in ids] if closed else [], cancel, "panel")
            wake_off = await waking(con) < woke
        # one chat, in however many accounts it was written to at once or woke an app
        return web.json_response({"ok": True, "direct_off": int(changed and direct), "wake_off": int(wake_off), "cancelled": n})

    async def writes_at_once(con, ids: list[int]) -> bool:
        """Whether agents may write to the chat at once, in any of his accounts. ids: chat_actions.ids()."""
        return any([await con.fetchval(f"SELECT EXISTS (SELECT 1 FROM {acc}direct_chats WHERE chat_id = ANY($1::bigint[]))", ids)
                    for acc in await chat_actions.accounts(con)])

    async def allow(request: web.Request):
        """Whether an agent writes to the chat at once; to any other each message goes once the owner has confirmed it."""
        try:
            chat_id, body = int(request.match_info["id"]), await request.json()
            on, cancel, n = body["on"], told(body), 0
            if not isinstance(on, bool):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        d = await find(request["db"], chat_id)
        if on and (d["closed"] or d["gone"]):
            return web.json_response({"error": tr("the chat is closed to the agent: open it first", "чат закритий для агента: спершу відкрий його")
                                      if d["closed"] else tr("the chat is no longer in Telegram", "чату вже немає в Telegram")}, status=409)
        if on and not (await sight.now(request["db"])).sees(chat_id):
            return web.json_response({"error": tr("agents do not see this chat: add it to the chosen ones first",
                                                  "агенти не бачать цього чату: спершу додай його до вибраних")}, status=409)
        if on and chat_id == await own_id(request["db"]):
            return web.json_response({"error": tr("the agent writes to Saved Messages without permission too, only you see them",
                                                  "у Збережене агент пише й без дозволу, його бачиш лише ти")}, status=409)
        async with request["db"].acquire() as con, con.transaction():
            if await permits.allow(con, chat_id, d["title"], on):
                await audit(con, request["account"] + of_chat(d["title"], chat_id)
                            + (tr("the agent writes here at once", "агент пише сюди одразу") if on else
                               tr("the agent writes here only what you have confirmed", "агент пише сюди лише з підтвердженням")))
                if not on:
                    ids = await chat_actions.ids(con, chat_id)
                    n = await ahead.settle(con, [r for r in await ahead.found(con, mine_at()) if r["account_id"] == request["id"] and r["chat_id"] in ids], cancel, "panel")
        return web.json_response({"ok": True, "cancelled": n})

    async def waking(con) -> int:
        """How many chats the owner lets wake an app, in all his accounts. What hides some of them tells how many it takes that from."""
        return sum([await con.fetchval(f"SELECT count(*) FROM {acc}wake_chats WHERE chat_id NOT IN (SELECT chat_id FROM closed_chats)")
                    for acc in await chat_actions.accounts(con)]) if cfg.mcp_origin else 0

    async def wake(request: web.Request):
        """Whether a new message there wakes the apps that asked to be woken: they learn which one it is and read it themselves."""
        try:
            chat_id, on = int(request.match_info["id"]), (await request.json())["on"]
            if not isinstance(on, bool) or on and not cfg.mcp_origin:
                raise TypeError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        d = await find(request["db"], chat_id)
        saved = d["mode"] == "include" or d["mode"] != "exclude" and bool({f.lower() for f in d["folders"]} & saved_folders(request["cfg"]))
        hidden, own = not (await sight.now(request["db"])).sees(chat_id), await own_id(request["db"])
        for no, why in ((d["closed"], tr("the chat is closed to the agent: open it first", "чат закритий для агента: спершу відкрий його")),
                        (d["gone"], tr("the chat is no longer in Telegram", "чату вже немає в Telegram")),
                        (hidden, tr("agents do not see this chat: add it to the chosen ones first", "агенти не бачать цього чату: спершу додай його до вибраних")),
                        (chat_id == own, tr("only you write to Saved Messages, and what you write wakes nobody", "у Збережене пишеш лише ти, а твоє нікого не будить")),
                        (not saved, tr("only a saved chat wakes an app: save it first", "будить застосунок лише збережений чат: спершу зберігай його"))):
            if on and no:
                return web.json_response({"error": why}, status=409)
        async with request["db"].acquire() as con, con.transaction():
            if await con.fetchval("INSERT INTO wake_chats (chat_id, title) VALUES ($1, $2) ON CONFLICT DO NOTHING RETURNING 1", chat_id, d["title"]) if on else \
                    await con.fetchval("DELETE FROM wake_chats WHERE chat_id = $1 RETURNING 1", chat_id):
                await audit(con, request["account"] + of_chat(d["title"], chat_id)
                            + (tr("a new message here wakes connected apps", "нове повідомлення тут будить підключені застосунки") if on else
                               tr("messages here wake no app any more", "повідомлення звідси більше не будять застосунків")))
        return web.json_response({"ok": True})

    async def put_sight_chats(request: web.Request):
        """Whether agents see these chats while they see only chosen ones: all of them or, when one cannot be shown or he has to be asked
        first, none, so that he is asked once. By a folder a chat may be seen all the same."""
        try:
            body = await request.json()
            chat_ids, on, cancel = body["ids"], body["on"], told(body)
            if not (isinstance(on, bool) and isinstance(chat_ids, list) and chat_ids and all(isinstance(i, str) and re.fullmatch("-?[0-9]{1,18}", i) for i in chat_ids)):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        those = [await find(request["db"], int(i)) for i in chat_ids]
        for d in those if on else ():
            if d["closed"] or d["gone"]:
                why = tr("closed to the agent, open it first", "закрито для агента, спершу відкрий його") if d["closed"] else tr("no longer in Telegram", "вже немає в Telegram")
                return web.json_response({"error": f'"{shown(d["title"]) or d["id"]}": {why}'}, status=409)
        async with request["db"].acquire() as con, con.transaction():
            before, woke, off = await ahead.found(con, mine_at()), await waking(con), 0
            for d in those:
                if (less := await sight.choose(con, await chat_actions.ids(con, d["id"]), d["title"], on)) is not None:
                    off += less
                    await audit(con, request["account"] + of_chat(d["title"], d["id"]) + (
                        tr("added to the chats that agents see", "додано до вибраних для агентів") if on else
                        tr("taken off the chats that agents see", "прибрано з вибраних для агентів")))
            n, wake_off = await ahead.settle(con, await ahead.hidden(con, before, mine_at()), cancel, "panel"), woke - await waking(con)
        return web.json_response({"ok": True, "direct_off": off, "wake_off": wake_off, "cancelled": n})

    async def put_sight(request: web.Request):
        """All the chats but the closed ones, or only the chosen: for every agent and every account. direct_off, here and in the three others that
        change what agents see: in how many chats they wrote at once and do so no more, because he has hidden those. wake_off: how many woke
        an app and do so no more."""
        try:
            body = await request.json()
            on, cancel = body["only"], told(body)
            if not isinstance(on, bool):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        async with request["db"].acquire() as con, con.transaction():
            before, woke = await ahead.found(con, mine_at()), await waking(con)
            if (off := await sight.only(con, on)) is not None:
                await audit(con, tr("agents see only the chosen chats", "агенти бачать лише вибрані чати") if on else
                            tr("agents see every chat but the closed ones", "агенти бачать усі чати, крім закритих"))
            n, wake_off = await ahead.settle(con, await ahead.hidden(con, before, mine_at()), cancel, "panel"), woke - await waking(con)
        return web.json_response({"ok": True, "direct_off": off or 0, "wake_off": wake_off, "cancelled": n})

    async def put_sight_folder(request: web.Request):
        """A folder of Telegram with all that is in it, now and later. One that is not there any more can still be taken off."""
        try:
            body = await request.json()
            name, on, cancel = body["name"], body["on"], told(body)
            if not (isinstance(name, str) and name.strip() and isinstance(on, bool)):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        async with request["db"].acquire() as con, con.transaction():
            every = json.loads(await con.fetchval("SELECT value FROM v_admin_state WHERE key = 'folders'") or "[]")
            name = next((f for f in every if f.lower() == name.lower()), None if on else name)
            if name is None:
                return web.json_response({"error": tr("there is no such folder in Telegram, reload the page", "такої папки в Telegram немає, онови сторінку")}, status=409)
            before, woke = await ahead.found(con, mine_at()), await waking(con)
            if (off := await sight.folder(con, name, on)) is not None:
                await audit(con, request["account"] + tr(f'folder "{name[:200]}": ', f'папка "{name[:200]}": ') + (
                    tr("added to the chats that agents see", "додано до вибраних для агентів") if on else
                    tr("taken off the chats that agents see", "прибрано з вибраних для агентів")))
            n, wake_off = await ahead.settle(con, await ahead.hidden(con, before, mine_at()), cancel, "panel"), woke - await waking(con)
        return web.json_response({"ok": True, "direct_off": off or 0, "wake_off": wake_off, "cancelled": n})

    async def opens(request: web.Request):
        """What the owner is about to show to agents, for him to look at before he says yes: by ?folder=<name>, or by turning the mode on.
        scheduled: how many messages of theirs would stay behind in what the mode hides (ahead.py), to be asked about together with it."""
        pool, folder = request["db"], request.query.get("folder")
        there, me = await sight.opens(pool, request["id"], folder), await own_id(pool)
        left = await ahead.unchosen(pool, request["id"], mine_at()) if folder is None else 0
        return web.json_response({"n": there["n"], "by_agent": there["by_agent"], "scheduled": left, "chats": [{"id": str(x["id"]), "title": tr("Saved Messages", "Збережене") if x["id"] == me else shown(x["title"]) or str(x["id"]),
                                                              "by_agent": x["by_agent"]} for x in there["chats"]]})

    async def put_writes(request: web.Request):
        try:
            body = await request.json()
            to, cancel, n = body["level"], told(body), 0
            if to not in permits.LEVELS:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        async with request["db"].acquire() as con, con.transaction():
            was = await permits.set_level(con, to)
            if was != to:
                said = {"off": tr("only reading", "лише читання"), "self": tr("only for yourself", "лише для себе"),
                        "send": tr("messages too", "ще й повідомлення")}
                await audit(con, request["account"] + tr(f"writing of the agent in Telegram: {said[was]} -> {said[to]}",
                                                         f"запис агента в Telegram: {said[was]} -> {said[to]}"))
            if to != "send":
                n = await ahead.settle(con, [r for r in await ahead.found(con, mine_at()) if r["account_id"] == request["id"]], cancel, "panel")
        return web.json_response({"ok": True, "cancelled": n})

    async def purge(request: web.Request):
        chat_id = int(request.match_info["id"])
        pool = request["db"]
        d = await find(pool, chat_id)
        async with pool.acquire() as con, con.transaction():
            try:
                await chat_actions.forget(con, chat_id)
            except ValueError as e:
                return web.json_response({"error": str(e)}, status=409)
            await audit(con, request["account"] + of_chat(d["title"], chat_id) + tr("delete what is saved", "видалити збережене"))
        return web.json_response({"ok": True})

    async def people(request: web.Request):
        pool = request["db"]
        known = await pool.fetch(
            "SELECT d.*, s.n, s.last_date FROM v_directory d LEFT JOIN v_admin_people s ON s.id = d.person_id ORDER BY d.name")
        fresh = await pool.fetch(
            "SELECT s.* FROM v_admin_people s WHERE NOT EXISTS (SELECT 1 FROM v_directory d WHERE d.person_id = s.id) "
            "AND s.id::text IS DISTINCT FROM (SELECT value::json->>'id' FROM v_admin_state WHERE key = 'me') "
            "AND s.id <> ALL(SELECT tg_id FROM core.accounts WHERE user_id = $1 AND tg_id IS NOT NULL) ORDER BY s.n DESC", user_id())
        return web.json_response({
            "people": [{"id": r["id"], "person_id": str(r["person_id"]) if r["person_id"] else None, "n": r["n"] or 0,
                        "last": r["last_date"].isoformat() if r["last_date"] else None,
                        **{k: r[k] for k in ("username", "name", "role", "groups", "team", "alert", "note")}} for r in known]
            + [{"id": None, "person_id": str(r["id"]), "username": r["username"], "name": shown(r["name"]), "n": r["n"],
                "last": r["last_date"].isoformat(), "role": "", "groups": [], "team": False, "alert": False, "note": ""}
               for r in fresh],
            "groups": [{"id": g["id"], "name": g["name"], "count": g["n"]} for g in await groups.counted(pool)]})

    async def person(request: web.Request):
        """Change an entry of the directory ("id") or add a person seen in the saved chats ("person_id")."""
        try:
            b = await request.json()
            f = {k: b[k].strip() for k in PERSON}
            flags = [b["team"], b["alert"]]
            named = [groups.clean(g) for g in b["groups"]] if isinstance(b["groups"], list) else None
            key = int(b["id"] if b.get("id") is not None else b["person_id"])
            # what the window was opened with: only what differs is saved, the rest may have been changed since. A page of an
            # older version does not send it
            was = b.get("was")
            if was is not None and (not isinstance(was, dict) or not isinstance(was["groups"], list)):
                raise TypeError
            before = None if was is None else {groups.key(g) for g in was["groups"]}
            new = {k: v for k, v in zip((*PERSON, "team", "alert"), (*f.values(), *flags)) if not was or was.get(k) != b[k]}
        except (ValueError, KeyError, TypeError, AttributeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        long = [k for k, cap in PERSON.items() if len(f[k]) > cap]
        if long or not f["name"] or not all(isinstance(x, bool) for x in flags) or not 0 < key < 2 ** 53:
            return web.json_response({"error": tr("the text is too long or there is no name", "задовгий текст або немає імені")}, status=400)
        if named is None or len(named) > groups.PER_PERSON or not all(0 < len(g) <= groups.NAME for g in named):
            return web.json_response({"error": tr(f"there can be up to {groups.PER_PERSON} groups, the name of each from 1 to {groups.NAME} characters",
                                                  f"груп може бути до {groups.PER_PERSON}, назва кожної - від 1 до {groups.NAME} символів")}, status=400)
        pool = request["db"]
        async with pool.acquire() as con, con.transaction():
            entry = await journal.state(con, "person", key) if b.get("id") is not None else None
            if b.get("id") is not None:
                put = "".join(f"{k} = ${i}, " for i, k in enumerate(new, 2))
                done = await con.fetchval(f"UPDATE directory SET {put}updated_at = now() WHERE id = $1 RETURNING id", key, *new.values())
            else:
                # a username taken by an older entry (the person made a new account) stays there: it may be all that one has
                done = await con.fetchval(
                    "INSERT INTO directory (person_id, username, name, role, note, team, alert) "
                    "SELECT id, CASE WHEN NOT EXISTS (SELECT 1 FROM v_directory d WHERE lower(d.username) = lower(p.username)) "
                    "THEN username END, $2, $3, $4, $5, $6 FROM v_admin_people p WHERE id = $1 "
                    "AND NOT EXISTS (SELECT 1 FROM v_directory d WHERE d.person_id = p.id) "
                    "ON CONFLICT DO NOTHING RETURNING id", key, *f.values(), *flags)
            if done is None:
                return web.json_response({"error": tr("the person has been changed or removed meanwhile, reload the page",
                                                      "людину вже змінили або прибрали, онови сторінку")}, status=409)
            had = await groups.of_person(con, done)
            if before is not None:
                sent = {groups.key(g) for g in named}
                named = [g for g in had if groups.key(g) not in before - sent] + [g for g in named if groups.key(g) not in before]
                if len({groups.key(g) for g in named}) > groups.PER_PERSON:
                    raise web.HTTPBadRequest(reason=tr(
                        f"there can be up to {groups.PER_PERSON} groups, and the person is in {len(had)} already, reload the page",
                        f"груп може бути до {groups.PER_PERSON}, а людина вже в {len(had)}, онови сторінку"))
            await groups.put(con, done, await groups.found_or_made(con, named))
            d, now = await con.fetchrow("SELECT * FROM v_directory WHERE id = $1", done), await groups.of_person(con, done)
            gone = ", ".join(g for g in had if g not in now)
            said = tr(f'directory, {d["name"]}: role "{d["role"]}", groups "{", ".join(now)}", team {d["team"]}, urgent {d["alert"]}',
                      f'довідник, {d["name"]}: роль "{d["role"]}", групи "{", ".join(now)}", команда {d["team"]}, термінові {d["alert"]}')
            await journal.record(con, HERE + said + (tr(f"; taken out of groups: {gone}", f"; прибрано з груп: {gone}") if gone else ""),
                                 "person", done, entry, owner=True)
        return web.json_response({"ok": True})

    async def group(request: web.Request):
        """Make a group of people, or rename, merge or delete the one in the address. The people stay in the directory."""
        gid, step = request.match_info.get("id"), request.match_info.get("step")
        gid = gid and int(gid)   # None: a new one
        try:
            b = await request.json()
            name, into = groups.clean(b["name"]) if not step else "", b["into"] if step == "merge" else 0
            if not isinstance(b, dict) or type(into) is not int:
                raise TypeError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        if not step and not 0 < len(name) <= groups.NAME:
            return web.json_response({"error": tr(f"the name of a group: from 1 to {groups.NAME} characters",
                                                  f"назва групи: від 1 до {groups.NAME} символів")}, status=400)
        if step == "merge" and into == gid:
            return web.json_response({"error": tr("it is the same group", "це та сама група")}, status=400)
        async with request["db"].acquire() as con, con.transaction():
            all_ = await groups.locked(con)
            have = dict(all_.values())
            if gid is not None and gid not in have or step == "merge" and into not in have:
                return web.json_response({"error": tr("there is no such group any more, reload the page", "такої групи вже немає, онови сторінку")}, status=404)
            was = {g["id"]: g["n"] for g in await groups.counted(con)}
            touched = [gid, into] if step == "merge" else [gid]
            before = await journal.state(con, "group", json.dumps(touched)) if gid is not None else None
            if step == "merge":
                await groups.merge(con, gid, into)
                now = {g["id"]: g["n"] for g in await groups.counted(con)}
                done = tr(f'merged into "{have[into]}", people there {was[into]} -> {now[into]}',
                          f'влито в групу "{have[into]}", людей там {was[into]} -> {now[into]}')
            elif step:
                await groups.delete(con, gid)
                done = tr(f"deleted, people in it: {was[gid]}", f"видалено, людей у ній було {was[gid]}")
            else:
                other = groups.called(name, all_)
                made = None if other and other[0] != gid else \
                    await groups.make(con, name) if gid is None else await groups.rename(con, gid, name)
                if not made:   # or another page has just made it
                    other = other if other and other[0] != gid else tuple(
                        await con.fetchrow("SELECT id, name FROM people_groups WHERE key = $1", groups.key(name)))
                    return web.json_response({"error": tr(f'there is a group "{other[1]}" already', f'група "{other[1]}" вже є'), "id": other[0]}, status=409)
                done = tr("made", "створено") if gid is None else tr(f'new name "{name}"', f'нова назва "{name}"')
            if gid is None:
                touched, before = [made], {str(made): None}
            said = tr(f'group of people "{have.get(gid, name)}": {done}', f'група людей "{have.get(gid, name)}": {done}')
            await journal.record(con, HERE + said, "group", json.dumps(touched), before, owner=True)
        return web.json_response({"ok": True} if step else {"id": gid or made, "name": name})

    async def get_settings(request: web.Request):
        pool, c = request["db"], request["cfg"]
        st = {r["key"]: r["value"] for r in await pool.fetch("SELECT key, value FROM v_admin_state")}
        keys = {r["name"]: r for r in await pool.fetch("SELECT name, hint, status, checked_at FROM secrets")}
        used = {k: {"n": 0, "hours": 0.0, "usd": 0.0} for k in ("voice", "photo")}
        for r in await pool.fetch("SELECT kind, sum(n) AS n, sum(seconds) AS s, sum(usd) AS usd FROM recognition_usage "
                                  "WHERE month = date_trunc('month', now())::date GROUP BY kind"):
            used[r["kind"]] = {"n": r["n"], "hours": r["s"] / 3600, "usd": r["usd"]}
        known = json.loads(st.get("folders") or "[]")
        spelled = {f.lower(): f for f in known}   # .env may differ from Telegram in case, the page compares as it is

        def value(s: settings.Setting):
            v = getattr(c, s.key)
            return [spelled.get(f.lower(), f) for f in v] if s.kind == "folders" else v
        queue = json.loads(st.get("recognizer") or "{}")
        for k in used:
            used[k] |= {"waiting": (queue.get(k) or {}).get("waiting"), "note": (queue.get(k) or {}).get("note", "")}
        return web.json_response({
            "groups": [{"id": gid, "title": title, "shared": gid in settings.USER_GROUPS, "items": [
                {"key": s.key, "label": s.label, "kind": s.kind, "help": s.help, "min": s.lo, "max": s.hi, "unit": s.unit,
                 "options": s.options, "shrink": s.shrink, "value": value(s)} for s in items]}
                for gid, title, items in settings.GROUPS],
            "folders": known, "used": used, "writes": await permits.level(pool),
            "keys": [{"name": n, "title": t, "hint": keys[n]["hint"] if n in keys else None,
                      "status": keys[n]["status"] if n in keys else None} for n, t in settings.PROVIDERS.items()]})

    async def put_settings(request: web.Request):
        try:
            body = await request.json()
            values, sure = body["values"], body.get("sure") is True
            if not isinstance(values, dict) or not values or not set(values) <= set(settings.SETTINGS):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        pool = request["db"]
        async with pool.acquire() as con, con.transaction():
            try:
                new = await settings.changed(con, values)
            except ValueError as e:
                return web.json_response({"error": str(e)}, status=400)
            if not sure and (less := losing(new)):
                return less
            for k, (was, v) in new.items():
                await journal.change(con, HERE + ("" if k in settings.USER_KEYS else request["account"])
                                     + tr(f'setting "{settings.SETTINGS[k].label}": {was} -> {v}',
                                          f'налаштування "{settings.SETTINGS[k].label}": {was} -> {v}'), "setting", k, {"value": v},
                                     account_id=request["id"], owner=True)
        return web.json_response({"ok": True, "changed": len(new)})

    async def put_key(request: web.Request):
        """Save or remove the key of a service. It goes one way: no request of the panel ever returns it."""
        try:
            b = await request.json()
            name, value = b["name"], b["value"]
            if name not in settings.PROVIDERS or not (value is None or isinstance(value, str)):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        value = value.strip() if value is not None else None
        if value is not None and not settings.KEY_RE.fullmatch(value):
            return web.json_response({"error": tr("this does not look like a key: copy all of it again",
                                                  "це не схоже на ключ: скопіюй його ще раз повністю")}, status=400)
        pool = request["db"]
        async with pool.acquire() as con, con.transaction():
            await con.execute("DELETE FROM secrets WHERE name = $1", name)
            if value is not None:
                await con.execute("INSERT INTO secrets (name, value, hint) VALUES ($1, $2, $3)", name, value, value[-4:])
            await audit(con, tr(f"{settings.PROVIDERS[name]} key: ", f"ключ {settings.PROVIDERS[name]}: ")
                        + (tr("saved", "збережено") if value else tr("deleted", "видалено")))
        return web.json_response({"ok": True})

    def its_file(r) -> dict | None:
        """What the request says of the file that goes with it (outgoing.py: FILE), if any."""
        try:
            p = confirm.read(r) if r["kind"] == "send" else {}
        except ValueError:
            return None
        return p if "sha256" in p else None

    async def agent(request: web.Request):
        """What waits for the owner's word, and the journal: of all his accounts at once, whichever one the page shows."""
        pool, titles = request["db"], {a.id: a.title for a in await mine()}
        several = len(titles) > 1

        def of(r) -> str | None:
            return titles.get(r["account_id"]) if several else None
        asked = await pool.fetch(f"SELECT id, at, account_id, kind, payload, status, result, status = 'waiting' AND NOT ({confirm.OPEN}) AS late, decided_at, decided_by "
                                 "FROM requests WHERE at > now() - interval '30 days' ORDER BY status <> 'waiting', id DESC LIMIT 100")
        made = await pool.fetch("SELECT id, at, text, kind, account_id, made_by, undone_at FROM audit ORDER BY id DESC LIMIT 200")
        return web.json_response({
            "requests": [{**{k: r[k] for k in ("id", "kind", "status", "result", "late", "decided_by")}, "text": shown(confirm.text(r)), "at": r["at"].isoformat(),
                          "decided_at": r["decided_at"].isoformat() if r["decided_at"] else None, "account": of(r),
                          "change": json.loads(r["payload"]).get("change") if r["kind"] == "undo" else None,
                          "file": (p := its_file(r)) and {"name": shown(p["file_name"]), "size": outgoing.weight(p["size"])}} for r in asked],
            "journal": [{"id": r["id"], "at": r["at"].isoformat(), "text": shown(r["text"]), "by": r["made_by"], "account": of(r),
                         "undone": r["undone_at"] is not None, "can_undo": r["kind"] is not None and r["undone_at"] is None} for r in made]})

    async def file(request: web.Request):
        """What a request that waits is about to send."""
        n = int(request.match_info["id"])
        r = await request["db"].fetchrow("SELECT kind, payload FROM requests WHERE id = $1", n)
        try:
            if not (p := r and its_file(r)):
                raise ValueError
            data = await asyncio.to_thread(outgoing.whole, await request["db"].fetchval("SELECT waiting_file($1)", n), p)
        except ValueError:
            raise web.HTTPNotFound(reason=tr("there is no such file, or its request has been answered", "такого файлу немає або на його запит уже відповіли")) from None
        return web.Response(body=data, content_type="application/octet-stream", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(p['file_name'], safe='')}"})

    async def of_account(pool, table: str, n: int, needed) -> asyncpg.Pool:
        """Where the thing with this number is: the tables of its own account. needed(row): whether nothing can be done without them,
        when that account is turned off."""
        r = await pool.fetchrow(f"SELECT * FROM {table} WHERE id = $1", n)
        there = next((a for a in await mine() if r and a.id == r["account_id"]), None)
        if there is None and r and r["account_id"] is not None and needed(r):
            raise web.HTTPConflict(reason=tr("the account is turned off: connect it again first, on the Accounts page",
                                             "акаунт вимкнено: спершу підключи його знову на сторінці Акаунти"))
        return await pools.get(there) if there else pool

    async def answer(request: web.Request):
        try:
            n, yes = int(request.match_info["id"]), (await request.json())["approve"]
            if not isinstance(yes, bool):
                raise TypeError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        async with (await of_account(request["db"], "requests", n, lambda r: yes and r["status"] == "waiting")).acquire() as con, con.transaction():
            r = await con.fetchrow("SELECT status FROM requests WHERE id = $1 FOR UPDATE", n)
            if r is None:
                return web.json_response({"error": tr("there is no such request, reload the page", "такого запиту немає, онови сторінку")}, status=404)
            if r["status"] != "waiting":
                return web.json_response({"error": tr("this request has been answered already, reload the page", "на цей запит уже відповіли, онови сторінку")}, status=409)
            status = await confirm.decide(con, n, yes, "panel")
            result = await con.fetchval("SELECT result FROM requests WHERE id = $1", n)
        if status == "expired":
            return web.json_response({"error": tr("the request has expired: let the agent ask again",
                                                  "строк запиту минув: нехай агент попросить ще раз")}, status=409)
        return web.json_response({"ok": True, "status": status} | ({"result": result} if result else {}))

    async def undo(request: web.Request):
        try:
            n, body = int(request.match_info["id"]), await request.json()
            sure, cancel = body.get("sure") is True, told(body)
        except (ValueError, AttributeError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        def its(r) -> bool:   # the directory, the groups, the decisions and what is closed are the user's, whichever account is on
            return r["kind"] in ("rule", "telegram") or r["kind"] == "setting" and r["ref"] not in settings.USER_KEYS
        async with (await of_account(request["db"], "audit", n, its)).acquire() as con, con.transaction():
            r = await con.fetchrow("SELECT id, kind, ref, was, text, made_by, account_id, chat_id, undone_at FROM audit WHERE id = $1", n)
            if r and r["kind"] == "telegram" and not r["undone_at"]:
                await confirm.undo(con, r, "panel")
                return web.json_response({"ok": True, "pending": True})
            try:
                if r and r["kind"] == "setting" and not sure:
                    was, now = json.loads(r["was"]), getattr(await settings.values(con), r["ref"])
                    if less := losing({r["ref"]: (now, was["value"] if was else settings.DEFAULTS[r["ref"]])}):
                        return less
                # the words of an entry of his own are ours, and he has read them
                if r and r["kind"] and r["made_by"] == "agent" and not r["undone_at"] and not sure and (what := await journal.beyond(con, r)):
                    return web.json_response({"error": what, "sure": True}, status=409)
                woke, direct = await waking(con), False
                done = await journal.undo(con, n, owner=True)
                if done and r["kind"] == "rule" and not await chat_actions.kept(con, int(r["ref"])):   # as in switch()
                    await con.execute("DELETE FROM wake_chats WHERE chat_id = $1", int(r["ref"]))
                if done and r["kind"] == "close" and json.loads(r["was"]):   # he had opened the chat, and now it is closed again
                    ids = json.loads(r["ref"])
                    direct = await writes_at_once(con, ids)
                    await ahead.settle(con, [x for x in await ahead.found(con, mine_at()) if x["chat_id"] in ids], cancel, "panel")
            except ValueError as e:
                return web.json_response({"error": str(e)}, status=409)
            except (KeyError, TypeError, AttributeError):   # none of ours
                return web.json_response({"error": tr("the entry of the journal is broken, it cannot be undone",
                                                      "запис журналу зіпсований, скасувати його не можна")}, status=409)
            wake_off = await waking(con) < woke
        return web.json_response({"ok": True, "direct_off": int(direct), "wake_off": int(wake_off)}) if done else \
            web.json_response({"error": tr("this change has been undone already", "цю зміну вже скасовано")}, status=409)

    async def decisions(request: web.Request):
        pool, titles = request["db"], {a.id: a.title for a in await mine()}
        rows = await pool.fetch("SELECT id, decided_on, topic, text, who, status, note, chat_id, msg_id, account_id FROM decisions "
                                "ORDER BY decided_on DESC, id DESC LIMIT 1000")
        names = {}
        for acc in {r["account_id"] or 1 for r in rows if r["chat_id"]} & set(titles):   # NULL: made before there were accounts
            there = [r["chat_id"] for r in rows if (r["account_id"] or 1) == acc and r["chat_id"]]
            for d in await pool.fetch(f"SELECT id, title FROM {schema.schema_name('account', acc)}.dialogs WHERE id = ANY($1::bigint[])", there):
                names[acc, d["id"]] = d["title"]
        return web.json_response({"decisions": [{
            **{k: shown(r[k]) for k in ("topic", "text", "who", "note")}, "id": r["id"], "status": r["status"], "decided_on": r["decided_on"].isoformat(),
            "chat": shown(names.get((r["account_id"] or 1, r["chat_id"]), "")) or None,
            "link": chat_actions.link(r["chat_id"], r["msg_id"]) or None if r["chat_id"] and r["msg_id"] else None} for r in rows]})

    async def decision(request: web.Request):
        """Correct a decision or change its status; what is not in the request stays."""
        try:
            n, b = int(request.match_info["id"]), await request.json()
            new = {k: v.strip() for k, v in b.items()}
            if not new or not set(new) <= {*DECISION, "status"} or new.get("status", "active") not in ("active", "replaced", "cancelled"):
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        if long := [k for k, v in new.items() if k in DECISION and not (k == "note" or v) or len(v) > DECISION.get(k, 20)]:
            return web.json_response({"error": tr(f"empty or too long: {', '.join(long)}", f"порожнє або задовге: {', '.join(long)}")}, status=400)
        async with request["db"].acquire() as con, con.transaction():
            was = await journal.state(con, "decision", n)
            if was is None:
                return web.json_response({"error": tr("there is no such decision, reload the page", "такої домовленості немає, онови сторінку")}, status=404)
            said = {"active": tr("active again", "повернуто"), "replaced": tr("replaced", "замінено"),
                    "cancelled": tr("cancelled", "скасовано")}.get(new.get("status"), tr("corrected", "виправлено"))
            await journal.change(con, HERE + tr(f'decision #{n} "{was["topic"][:60]}": {said}', f'рішення #{n} "{was["topic"][:60]}": {said}')
                                 + (f', {new["text"]}' if "text" in new else ""),
                                 "decision", n, {**was, **new}, account_id=await con.fetchval("SELECT account_id FROM decisions WHERE id = $1", n),
                                 owner=True)
        return web.json_response({"ok": True})

    async def get_accounts(request: web.Request):
        out = []
        for a in await mine():
            pool = await pools.get(a)
            row = await pool.fetchrow("SELECT label, name FROM core.accounts WHERE id = $1", a.id)
            st = {r["key"]: r for r in await pool.fetch(
                "SELECT key, value, updated_at FROM v_admin_state WHERE key IN ('session', 'heartbeat')")}
            out.append({
                "id": a.id, "title": a.title, "label": row["label"], "name": row["name"],
                "session": st["session"]["value"] if "session" in st else None,
                "session_at": st["session"]["updated_at"].isoformat() if "session" in st else None,
                "heartbeat": st["heartbeat"]["updated_at"].isoformat() if "heartbeat" in st else None,
                "messages": await pool.fetchval("SELECT count(*) FROM messages WHERE NOT deleted")})
        return web.json_response(out)

    async def put_account(request: web.Request):
        try:
            label = (await request.json())["label"]
            if not isinstance(label, str):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        a = next((a for a in await mine() if a.id == int(request.match_info["id"])), None)
        if a is None:
            return web.json_response({"error": tr("there is no such account", "такого акаунта немає")}, status=404)
        label = " ".join(label.split())
        if len(label) > LABEL or any(ord(ch) < 32 for ch in label):
            return web.json_response({"error": tr(f"the name: up to {LABEL} characters", f"назва: до {LABEL} символів")}, status=400)
        if label.replace(" ", "").isdigit():   # a number is an id for the agent
            return web.json_response({"error": tr("the name cannot be only a number", "назва не може бути самим числом")}, status=400)
        try:
            async with (await pools.get(a)).acquire() as con, con.transaction():
                await rename(con, a.id, label)
                await audit(con, tr(f'account "{plain(a.title)[:60]}": name "{label}"', f'акаунт "{plain(a.title)[:60]}": назва "{label}"'))
        except Refused as e:
            return web.json_response({"error": str(e)}, status=409)
        return web.json_response({"ok": True})

    asks: dict[str, tuple[float, oauth.Ask]] = {}   # what waits for the owner's word: checked once, and it is that very thing he answers

    async def said_by(client_id: str) -> str:
        """What an app says of itself: the courier fetches it, not the panel."""
        db = await pools.user(user_id())
        async with db.acquire() as con, con.transaction():   # and not once it is read: another page may be waiting for the same answer
            await con.execute("DELETE FROM core.app_clients WHERE client_id = $1 OR asked_at < now() - interval '1 minute'", client_id)
            await con.execute("INSERT INTO core.app_clients (client_id) VALUES ($1) ON CONFLICT DO NOTHING", client_id)
        until, r = time.monotonic() + APP_SEC, None
        while r is None and time.monotonic() < until:
            await asyncio.sleep(0.2)
            r = await db.fetchrow("SELECT document, error FROM core.app_clients WHERE client_id = $1 AND (document IS NOT NULL OR error <> '')", client_id)
        if r is None or r["document"] is None:
            raise oauth.Wrong(r["error"] if r else tr("nobody has gone to look who it is: is the service courier running?",
                                                      "ніхто не пішов дізнатися, хто це: чи працює сервіс courier?"))
        return r["document"]

    async def ask(request: web.Request):
        """Who wants to be connected, where the answer goes, and what it would get."""
        try:
            query = (await request.json())["query"]
            if not cfg.mcp_origin or not isinstance(query, str):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        try:
            it = oauth.asked(query, await said_by(oauth.client_of(query)))
        except oauth.Wrong as e:
            return web.json_response({"error": str(e)}, status=400)
        now = time.monotonic()
        for old in [k for k, (at, _) in asks.items() if now - at > ASK_SEC]:
            del asks[old]
        asks[number := secrets.token_urlsafe(16)] = now, it
        accs, chosen = [], None   # how many chats the owner has chosen, when agents see only those
        for a in await mine():
            db = await pools.get(a)
            seen = await sight.now(db)
            if seen.chosen is not None:
                chosen = (chosen or 0) + (await sight.opens(db, a.id))["n"]
            accs.append({"title": a.title, "writes": await permits.level(db),
                         "direct": sum(seen.sees(r["chat_id"]) for r in await db.fetch("SELECT chat_id FROM direct_chats"))})
        return web.json_response({
            "id": number, "name": it.name, "host": oauth.host_of(it.client_id), "to": it.redirect_host, "loopback": it.loopback, "accounts": accs, "chosen": chosen,
            "closed": await (await pools.user(user_id())).fetchval("SELECT count(*) FROM closed_chats")})

    async def answer_app(request: web.Request):
        try:
            b = await request.json()
            number, yes = b["id"], b["allow"]
            if not isinstance(number, str) or not isinstance(yes, bool):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise web.HTTPBadRequest(reason=BAD) from None
        at, it = asks.pop(number, (0.0, None))   # before anything is waited for: one answer to one question
        if it is None or time.monotonic() - at > ASK_SEC:
            return web.json_response({"error": tr("this has waited for too long or is answered already: connect the app once more, from the app itself",
                                                  "це чекало задовго або вже має відповідь: підключи застосунок ще раз, із самого застосунку")}, status=409)
        if yes:
            async with (await pools.user(user_id())).acquire() as con, con.transaction():
                code = await oauth.allow(con, it)
                await audit(con, of_app(it.client_id, it.name) + tr("connected", "підключено"))
        return web.json_response({"to": oauth.back(it, code=code) if yes else oauth.back(it, error="access_denied")})

    def of_app(client_id: str, name: str) -> str:
        return tr(f'app {oauth.host_of(client_id)} ("{name}"): ', f'застосунок {oauth.host_of(client_id)} ("{name}"): ')

    async def subscriptions() -> dict[int, list[dict]]:
        """What each app is told of now (events.py), by its core.app_grants.id."""
        rows = await (await pools.user(user_id())).fetch(
            "SELECT e.grant_id, e.url, e.chat_id, e.expires_at, e.error, g.client_id FROM core.app_events e JOIN core.app_grants g ON g.id = e.grant_id "
            "WHERE e.verified_at IS NOT NULL AND e.expires_at > now() ORDER BY e.created_at, e.id")
        accs, waking = await mine() if rows else [], []
        for a in accs:
            for r in await (await pools.get(a)).fetch(
                    "SELECT w.chat_id, coalesce(nullif(d.title, ''), w.title) AS title, d.username FROM wake_chats w JOIN chats c ON c.id = w.chat_id AND c.enabled "
                    f"LEFT JOIN dialogs d ON d.id = w.chat_id WHERE {schema.visible('w.chat_id')} ORDER BY 2, 1"):
                waking.append((r["chat_id"], {"title": shown(r["title"]) or r["username"] or str(r["chat_id"]), "account": a.title if len(accs) > 1 else None}))
        out: dict[int, list[dict]] = {}
        for r in rows:
            host = oauth.hook_host(r["url"])
            out.setdefault(r["grant_id"], []).append({
                "all": r["chat_id"] is None, "chats": [chat for n, chat in waking if r["chat_id"] in (None, n)],
                "host": None if host == oauth.host_of(r["client_id"]) else host, "until": r["expires_at"].isoformat(), "error": courier.told(r["error"])})
        return out

    async def apps(_request: web.Request):
        rows = await (await pools.user(user_id())).fetch(   # one that has not come for its tokens, or not for so long that they are over, is not connected
            "SELECT id, client_id, name, created_at, used_at FROM core.app_grants WHERE resource = $1 AND used_at > now() - $2::interval "
            "ORDER BY created_at DESC, id DESC", oauth.RESOURCE, oauth.REFRESH) if cfg.mcp_origin else []
        told = await subscriptions() if rows else {}
        return web.json_response({"on": bool(cfg.mcp_origin), "url": oauth.RESOURCE, "apps": [
            {"id": r["id"], "host": oauth.host_of(r["client_id"]), "name": r["name"], "connected_at": r["created_at"].isoformat(),
             "used_at": r["used_at"].isoformat(), "subscriptions": told.get(r["id"], [])} for r in rows]})

    async def revoke(request: web.Request):
        async with (await pools.user(user_id())).acquire() as con, con.transaction():
            r = await con.fetchrow("DELETE FROM core.app_grants WHERE id = $1 RETURNING client_id, name", int(request.match_info["id"]))
            if r is None:
                return web.json_response({"error": tr("this app is not connected any more, reload the page",
                                                      "цей застосунок уже не підключено, онови сторінку")}, status=404)
            await audit(con, of_app(r["client_id"], r["name"]) + tr("revoked", "відкликано"))
        return web.json_response({"ok": True})

    async def note_start(account_id: int | None) -> None:
        if accs := await mine():
            again = next((tr(f' for the account "{plain(a.title)[:60]}"', f' в акаунт "{plain(a.title)[:60]}"') for a in accs if a.id == account_id), "")
            await audit(await pools.get(accs[0]), tr(f"a sign-in to Telegram was started{again}", f"почато вхід у Telegram{again}"))

    async def connect(request: web.Request):
        """One step of signing in to Telegram, passed on to the connector. Of the body only what the step takes goes
        there, and nothing of it is logged."""
        step = request.match_info["step"]
        if step not in CONNECT:
            raise web.HTTPNotFound(reason=BAD)
        try:
            b = await request.json()
            if not isinstance(b, dict):
                raise ValueError
            if step == "start":
                body = {"user_id": user_id(), "account_id": b.get("account_id")}
                good = body["account_id"] is None or type(body["account_id"]) is int
            else:
                body = {k: b[k] for k in (("id", "value") if step in ("phone", "code", "password") else ("id",))}
                good = all(isinstance(v, str) and 0 < len(v) <= 256 for v in body.values())
        except (ValueError, KeyError):
            good = False
        if not good:
            raise web.HTTPBadRequest(reason=BAD)
        if step == "start" and body["account_id"] is not None and body["account_id"] not in {a.id for a in await mine()}:
            return web.json_response({"error": tr("there is no such account", "такого акаунта немає")}, status=404)
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=CONNECT_SEC, connect=5)) as http, \
                    http.post(f"{connector_url}/{step}", json=body, allow_redirects=False,
                              headers={"X-Connector-Token": connector_token}) as r:
                status, answer = r.status, await r.json(content_type=None)
            if status not in (200, 400, 404, 409) or not isinstance(answer, dict):
                raise ValueError(f"status {status}")
        except (aiohttp.ClientError, OSError, TimeoutError, ValueError) as e:   # the type only: its text may quote the answer
            log.warning("%s: %s", request.path, f"status {status}" if type(e) is ValueError else type(e).__name__)
            return web.json_response({"error": NO_CONNECTOR}, status=503)
        if step == "start" and status == 200:
            try:   # whatever happens to the note, the page must get the id: nobody else has it
                await asyncio.wait_for(note_start(body["account_id"]), AUDIT_SEC)
            except Exception as e:  # noqa: BLE001
                log.warning("a sign-in is not in the audit: %s", type(e).__name__)
        return web.json_response(answer, status=status)

    async def close_pools(_app):
        await pools.close()

    app = web.Application(middlewares=[gate], client_max_size=65536)   # the numbers of 3000 chats; 40 urgent words of 60 letters are 5 KB
    app.on_cleanup.append(close_pools)
    app.add_routes([web.get(p, page) for p in pages])
    app.add_routes([web.get("/healthz", page), web.get("/api/status", status), web.get("/api/chats", chats),
                    web.post("/api/chats/{id:-?[0-9]{1,18}}", switch), web.post("/api/chats/{id:-?[0-9]{1,18}}/purge", purge),
                    web.post("/api/chats/{id:-?[0-9]{1,18}}/close", close), web.post("/api/sight/chats", put_sight_chats),
                    web.post("/api/sight", put_sight), web.post("/api/sight/folder", put_sight_folder), web.get("/api/sight/opens", opens),
                    web.get("/api/people", people), web.post("/api/people", person),
                    web.post("/api/groups", group), web.post("/api/groups/{id:[0-9]{1,9}}", group),
                    web.post("/api/groups/{id:[0-9]{1,9}}/{step:merge|delete}", group),
                    web.post("/api/chats/{id:-?[0-9]{1,18}}/direct", allow), web.post("/api/chats/{id:-?[0-9]{1,18}}/wake", wake), web.post("/api/writes", put_writes),
                    web.get("/api/agent", agent), web.post("/api/requests/{id:[0-9]{1,18}}", answer),
                    web.get("/api/requests/{id:[0-9]{1,18}}/file", file),
                    web.post("/api/journal/{id:[0-9]{1,18}}/undo", undo),
                    web.get("/api/decisions", decisions), web.post("/api/decisions/{id:[0-9]{1,9}}", decision),
                    web.get("/api/settings", get_settings), web.post("/api/settings", put_settings),
                    web.post("/api/keys", put_key), web.get("/api/accounts", get_accounts),
                    web.get("/api/apps", apps), web.post("/api/apps/ask", ask), web.post("/api/apps/answer", answer_app),
                    web.post("/api/apps/{id:[0-9]{1,9}}/revoke", revoke),
                    web.post("/api/accounts/{id:[0-9]{1,9}}", put_account), web.post("/api/connect/{step}", connect)])
    return app


async def run_admin() -> None:
    emails = names(os.environ.get("ADMIN_EMAILS", ""))
    if not emails:
        log.warning("ADMIN_EMAILS is empty: nobody can enter")
    if not cfg.connector_token:
        log.warning("CONNECTOR_TOKEN is empty or still the one of .env.example: accounts cannot be connected")
    runner = web.AppRunner(build_app(emails, os.environ["ADMIN_ORIGIN"].strip().rstrip("/").lower(),
                                     os.environ.get("CONNECTOR_URL", "").rstrip("/"), cfg.connector_token, os.environ.get("GATEWAY_IP", "")), access_log=None)
    await runner.setup()
    await web.TCPSite(runner, os.environ["ADMIN_BIND"], 8080).start()
    log.info("panel on %s:8080", os.environ["ADMIN_BIND"])
    await asyncio.Event().wait()
