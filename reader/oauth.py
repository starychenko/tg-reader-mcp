# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Connecting an app by OAuth 2.1, as the MCP specification of 2026-07-28 has it: ChatGPT, Claude and others come without MCP_TOKEN, and the
owner allows each of them in the panel. Off until MCP_ORIGIN is set; the light edition has none of it.

The app is known by the address of a document it keeps on its own site (Client ID Metadata Document): the courier reads it, nothing is
registered here. The panel (admin.py) checks what is asked, shows it to the owner and gives a code; the MCP server changes the code for tokens.
What an app gets is what the holder of MCP_TOKEN has: every level, closed chat and confirmation is the same for it."""
import asyncio
import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode

import asyncpg
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from . import journal
from .config import cfg
from .lang import tr
from .permits import plain

RESOURCE = cfg.mcp_origin + "/mcp"     # what the owner gives to the app; compared letter for letter, as the issuer is
AUTHORIZE = "/oauth/authorize"         # a page of the panel
CODE, ACCESS, REFRESH = timedelta(minutes=2), timedelta(hours=1), timedelta(days=60)
AGAIN = 60      # seconds: a token of one use that comes twice within them is a lost answer or two workers, later it is a copy
LOOK = 1        # seconds between two looks for tokens that are not known here yet
EVENT = "telegram.message.created"   # what wakes an app: events.py offers it, the courier posts it
CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")
# a site by its name in small Latin letters: neither a number nor one of our own containers. What follows the host begins with / or ?, so that
# nobody can read another host in it than the one shown
SITE = r"https://((?:[a-z0-9-]+\.)+[a-z][a-z0-9-]*)"
CLIENT_ID = re.compile(SITE + r'(?::443)?/(?!(?:[^?]*/)?\.\.?(?:[/?]|$))[!"$-~]+')
# where an app wants to hear of new messages (events.py)
HOOK = re.compile(SITE + r'(?::443)?(?:[/?][!"$-~]*)?')
# or a program on the computer of the owner, at any port (RFC 8252)
REDIRECT = re.compile(rf"(?:{SITE}|http://(localhost|127\.0\.0\.1|\[::1\]))" + r'(:\d{1,5})?((?:[/?][!"$-~]*)?)')


class Wrong(Exception):
    """What an app asks cannot be allowed: why, in words for the owner. It is shown in the panel, nobody is sent back with it."""


@dataclass(frozen=True)
class Ask:
    client_id: str
    name: str            # the app's own word: never shown without its host
    redirect_uri: str
    redirect_host: str
    loopback: bool
    challenge: str
    state: str | None


def resource_metadata() -> dict:
    return {"resource": RESOURCE, "authorization_servers": [cfg.mcp_origin], "bearer_methods_supported": ["header"]}


def server_metadata() -> dict:
    return {"issuer": cfg.mcp_origin, "authorization_endpoint": cfg.admin_origin + AUTHORIZE,
            "token_endpoint": cfg.mcp_origin + "/oauth/token", "revocation_endpoint": cfg.mcp_origin + "/oauth/revoke",
            "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"],
            "revocation_endpoint_auth_methods_supported": ["none"], "client_id_metadata_document_supported": True,
            "authorization_response_iss_parameter_supported": True}


def _fields(text: str) -> dict[str, str] | None:
    """None: something is there twice, and two readers could take different ones."""
    pairs = parse_qsl(text)
    return dict(pairs) if len(dict(pairs)) == len(pairs) else None


def host_of(client_id: str) -> str:
    m = CLIENT_ID.fullmatch(client_id) if len(client_id) <= 2000 else None
    if not m:
        raise Wrong(tr("the app must name itself by an address like https://app.example.com/client.json",
                       "застосунок має назвати себе адресою на зразок https://app.example.com/client.json"))
    return m[1]


def hook_host(url: str) -> str | None:
    """None: nothing is posted to such an address, wherever it leads."""
    m = HOOK.fullmatch(url) if len(url) <= 2000 else None
    return m and m[1]


def client_of(query: str) -> str:
    """The address of the app's document. Wrong: what it asks is not worth going there."""
    q = _fields(query)
    if q is None:
        raise Wrong(tr("the app names one thing twice", "застосунок назвав одне й те саме двічі"))
    if q.get("response_type") != "code" or q.get("code_challenge_method") != "S256" or not CHALLENGE.fullmatch(q.get("code_challenge", "")):
        raise Wrong(tr("the app does not ask as the MCP specification requires (code, PKCE with S256)",
                       "застосунок просить не так, як вимагає специфікація MCP (code, PKCE з S256)"))
    if q.get("resource") != RESOURCE:
        raise Wrong(tr(f"the app must be given exactly this address: {RESOURCE}", f"застосунку треба дати саме таку адресу: {RESOURCE}"))
    if "redirect_uri" not in q or len(q.get("state", "")) > 4096:
        raise Wrong(tr("the app has not said where to answer, or wants too much carried back",
                       "застосунок не сказав, куди відповідати, або просить передати назад забагато"))
    host_of(q.get("client_id", ""))
    return q["client_id"]


def asked(query: str, document: str) -> Ask:
    """document: what the app says of itself at the address client_of() has given."""
    client_id, q = client_of(query), _fields(query)
    try:
        says = json.loads(document)
        name, redirects = plain(says["client_name"])[:60], says["redirect_uris"]
        if says["client_id"] != client_id or not name or not isinstance(redirects, list):
            raise ValueError
    except (ValueError, KeyError, TypeError, RecursionError):
        raise Wrong(tr("what the app says of itself does not fit its address", "те, що застосунок каже про себе, не відповідає його адресі")) from None
    to = REDIRECT.fullmatch(q["redirect_uri"])
    if not to or not any(q["redirect_uri"] == known or to[2] and _portless(known) == _portless(q["redirect_uri"]) for known in redirects):
        raise Wrong(tr("the app wants the answer at an address it has not named as its own", "застосунок хоче відповідь на адресу, якої не назвав своєю"))
    return Ask(client_id, name, q["redirect_uri"], to[1] or to[2], bool(to[2]), q["code_challenge"], q.get("state"))


def _portless(uri) -> tuple | None:
    m = REDIRECT.fullmatch(uri) if isinstance(uri, str) else None
    return m and (m[2], m[4])


def back(ask: Ask, **answer: str) -> str:
    """Where the browser of the owner goes with the answer."""
    more = answer | ({"state": ask.state} if ask.state else {}) | {"iss": cfg.mcp_origin}
    return ask.redirect_uri + ("&" if "?" in ask.redirect_uri else "?") + urlencode(more)


def utc(at: datetime) -> str:
    """For the apps: no part of a second."""
    return f"{at.astimezone(timezone.utc):%Y-%m-%dT%H:%M:%SZ}"


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


async def allow(con, ask: Ask) -> str:
    """The owner has said yes: the code for the app. What it had before by the same address and host is over."""
    code = secrets.token_urlsafe(32)
    await con.execute("DELETE FROM core.app_grants WHERE client_id = $1 AND redirect_host = $2", ask.client_id, ask.redirect_host)
    grant = await con.fetchval("INSERT INTO core.app_grants (client_id, name, redirect_host, resource) VALUES ($1, $2, $3, $4) RETURNING id",
                               ask.client_id, ask.name, ask.redirect_host, RESOURCE)
    await con.execute("INSERT INTO core.app_tokens (hash, grant_id, redirect_uri, challenge, expires_at) VALUES ($1, $2, $3, $4, now() + make_interval(secs => $5))",
                      _hash(code), grant, ask.redirect_uri, ask.challenge, CODE.total_seconds())
    return code


async def take(con, token: str, kind: str):
    """A code or a refresh token works once. None: it does not work, any more or at all."""
    # the grant first, as the owner's own revoking does: of two that come at once one waits here
    row = await con.fetchrow("SELECT g.id, g.client_id, g.name, g.redirect_host, t.redirect_uri, t.challenge FROM core.app_tokens t "
                             "JOIN core.app_grants g ON g.id = t.grant_id WHERE t.hash = $1 AND t.kind = $2 AND t.expires_at > now() "
                             "AND g.resource = $3 FOR UPDATE OF g", _hash(token), kind, RESOURCE)
    if row is None or await con.fetchval("UPDATE core.app_tokens SET used_at = now() WHERE hash = $1 AND used_at IS NULL RETURNING true", _hash(token)):
        return row
    app = f'{host_of(row["client_id"])} ("{row["name"]}")'
    if await con.fetchval("SELECT used_at > now() - make_interval(secs => $2) FROM core.app_tokens WHERE hash = $1", _hash(token), AGAIN):
        await journal.told(con, tr(f"app {app}: the same key came twice within a minute, the second one got nothing. If the app keeps working, it is an "
                                   "answer lost on the way; if it asks to be connected again, revoke it in the panel first",
                                   f"застосунок {app}: той самий ключ прийшов двічі за хвилину, другий раз не дав нічого. Якщо застосунок працює далі, "
                                   "це загублена відповідь; якщо просить підключити його знову, спершу відклич його в адмінці"))
    else:
        await con.execute("DELETE FROM core.app_grants WHERE id = $1", row["id"])
        await journal.told(con, tr(f"app {app} is cut off: its old key was used again, so somebody may have a copy. Connect it again if you need it",
                                   f"застосунок {app} відключено: його старий ключ використали ще раз, тож у когось може бути копія. "
                                   "Якщо він потрібен, підключи його заново"))
    return None


async def issue(con, grant: int) -> dict:
    """A new pair. What is over goes away here too: nobody else would delete it."""
    out = {}
    for kind, prefix, lives in (("access", "tga_", ACCESS), ("refresh", "tgr_", REFRESH)):
        out[kind] = prefix + secrets.token_urlsafe(32)
        await con.execute("INSERT INTO core.app_tokens (hash, grant_id, kind, expires_at) VALUES ($1, $2, $3, now() + make_interval(secs => $4))",
                          _hash(out[kind]), grant, kind, lives.total_seconds())   # days would be an hour longer or shorter over a change of the clocks
    _keep([_hash(out["access"])])   # the app comes with it at once
    await con.execute("UPDATE core.app_grants SET used_at = now() WHERE id = $1", grant)
    await con.execute("DELETE FROM core.app_tokens WHERE grant_id = $1 AND expires_at <= now()", grant)
    await con.execute("DELETE FROM core.app_grants g WHERE NOT EXISTS (SELECT 1 FROM core.app_tokens WHERE grant_id = g.id AND expires_at > now())")
    return {"access_token": out["access"], "token_type": "Bearer", "expires_in": int(ACCESS.total_seconds()), "refresh_token": out["refresh"]}


_known: dict[bytes, float] = {}   # hashes of the access tokens there are, each with the time after which it is surely over
_looked = float("-inf")
_one = asyncio.Lock()


def _keep(keys: list[bytes]) -> None:
    """The only place where _known grows, so what is over goes away here. The rest stays, also what the database has not told of: a token
    given at this very moment is not there yet."""
    now = time.monotonic()
    for key in [k for k, over in _known.items() if over <= now]:
        del _known[key]
    _known.update(dict.fromkeys(keys, now + ACCESS.total_seconds()))


async def _ours(con, key: bytes) -> bool:
    """Whether it may be a token of ours. Anybody can make up one after another, and /mcp has no limit of requests: all of them together
    cost the database one query in LOOK seconds, and take one connection of those the agents work through."""
    global _looked
    if key in _known:
        return True
    async with _one:
        if key not in _known and time.monotonic() - _looked >= LOOK:   # those given by the process before this one
            _keep([r["hash"] for r in await con.fetch(
                "SELECT t.hash FROM core.app_tokens t JOIN core.app_grants g ON g.id = t.grant_id WHERE t.kind = 'access' AND t.expires_at > now() AND g.resource = $1", RESOURCE)])
            _looked = time.monotonic()   # not if the database is away: then nobody is refused
    return key in _known


async def app_of(con, token: str) -> int | None:
    """Which app has this access token, by its core.app_grants.id. None: nobody has it, or it is over, or it is of another address of ours."""
    key = _hash(token)
    if not token.startswith("tga_") or not await _ours(con, key):
        return None
    row = await con.fetchrow("SELECT g.id, g.used_at < now() - interval '5 minutes' AS stale FROM core.app_tokens t JOIN core.app_grants g ON g.id = t.grant_id "
                             "WHERE t.hash = $1 AND t.kind = 'access' AND t.expires_at > now() AND g.resource = $2", key, RESOURCE)
    if row is None:
        _known.pop(key, None)
        return None
    if row["stale"]:
        await con.execute("UPDATE core.app_grants SET used_at = now() WHERE id = $1", row["id"])
    return row["id"]


def _no(error: str, status: int = 400) -> Response:
    return JSONResponse({"error": error}, status_code=status, headers={"Cache-Control": "no-store"})


def routes(db):
    """What the MCP server answers without a key: (path, method, handler). db: gives the tables of the owner, for the journal."""
    def says(what: dict):
        async def answer(_request: Request) -> Response:
            return JSONResponse(what)
        return answer

    def form(answer):
        async def read(request: Request) -> Response:
            try:
                fields = _fields((await request.body()).decode())
            except ValueError:
                fields = None
            if fields is None or request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
                return _no("invalid_request")
            try:
                async with (await db()).acquire() as con, con.transaction():
                    return await answer(con, fields)
            except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError):
                return _no("temporarily_unavailable", 503)   # not invalid_grant: the app would ask the owner to connect it again
        return read

    async def token(con, f: dict[str, str]) -> Response:
        kind, given = {"authorization_code": ("code", "code"), "refresh_token": ("refresh", "refresh_token")}.get(f.get("grant_type"), (None, ""))
        if not kind:
            return _no("unsupported_grant_type" if "grant_type" in f else "invalid_request")
        if given not in f:
            return _no("invalid_request")
        if f.get("resource", RESOURCE) != RESOURCE:
            return _no("invalid_target")
        row = await take(con, f[given], kind)
        if row is None:
            return _no("invalid_grant")
        if kind == "code":   # OAuth 2.1 leaves redirect_uri out here, the older clients repeat it
            proof = base64.urlsafe_b64encode(_hash(f.get("code_verifier", ""))).decode().rstrip("=")
            fits = f.get("client_id") == row["client_id"] and f.get("redirect_uri", row["redirect_uri"]) == row["redirect_uri"] \
                and hmac.compare_digest(proof, row["challenge"])
        else:
            fits = f.get("client_id", row["client_id"]) == row["client_id"]
        if not fits:
            await con.execute("DELETE FROM core.app_grants WHERE id = $1", row["id"])   # it came to somebody else: there is no second try
            return _no("invalid_grant")
        return JSONResponse(await issue(con, row["id"]), headers={"Cache-Control": "no-store"})

    async def revoke(con, f: dict[str, str]) -> Response:
        await con.execute("DELETE FROM core.app_grants WHERE id = (SELECT grant_id FROM core.app_tokens WHERE hash = $1)", _hash(f.get("token", "")))
        return Response(headers={"Cache-Control": "no-store"})   # whatever it was: whoever asks learns nothing of it

    well_known = "/.well-known/oauth-"
    return [(well_known + "protected-resource", "GET", says(resource_metadata())), (well_known + "protected-resource/mcp", "GET", says(resource_metadata())),
            (well_known + "authorization-server", "GET", says(server_metadata())),
            ("/oauth/token", "POST", form(token)), ("/oauth/revoke", "POST", form(revoke))]
