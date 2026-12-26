# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The way out for the services that have none (container "courier"). It brings what an app that asks to be connected says of itself, from the
address it names (oauth.py): the panel leaves the address in core.app_clients and takes the answer from there. And it tells the apps that
asked for it that there is a new message (events.py): where it is, never what is in it, which this one cannot read.

Each address is a stranger's word: it may lead into our own network, or to an answer without an end. So there is nothing here worth taking, only
public addresses are gone to, by their names, and a little is read."""
import asyncio
import base64
import hmac
import ipaddress
import json
import logging
import secrets
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import aiohttp
import asyncpg
from aiohttp.abc import AbstractResolver
from aiohttp.resolver import ThreadedResolver
from yarl import URL

from . import oauth, schema
from .config import cfg
from .lang import tr

log = logging.getLogger("courier")
SECONDS = 10           # for all of it: the panel waits a little longer (admin.py)
DOCUMENT = 64 * 1024
ECHO = 8 * 1024        # of an answer to a challenge
AT_ONCE = 10           # events of one account posted together
NAMES = 48             # looked up at once, each in a thread: fewer than the container may have (pids_limit)
AGAIN = (10, 30, 120, 600)   # seconds until an event that was not taken is posted once more; after the last time it is given up


class PublicOnly(AbstractResolver):
    """aiohttp connects to the very addresses it gets here and asks nobody again, so a name cannot lead elsewhere a moment later."""

    def __init__(self) -> None:
        self.names = ThreadedResolver()

    async def resolve(self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET) -> list:
        found = await self.names.resolve(host, port, socket.AF_INET)
        addresses = [ipaddress.ip_address(a["host"]) for a in found]
        if not addresses or any(not a.is_global or a.is_multicast for a in addresses):   # to Python multicast is global
            raise OSError("not a public address")
        return found

    async def close(self) -> None:
        await self.names.close()


def _outside() -> aiohttp.ClientSession:
    # no compression: the limit is of what comes; no cookies, no proxy of the environment
    return aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=PublicOnly(), family=socket.AF_INET, use_dns_cache=False),
                                 timeout=aiohttp.ClientTimeout(total=SECONDS), auto_decompress=False,
                                 headers={"Accept": "application/json", "Accept-Encoding": "identity", "User-Agent": "tg-reader-mcp"})


# ---------- who an app is ----------
async def fetch(url: str) -> str:
    """oauth.Wrong: why there is no document, in words for the owner."""
    host = oauth.host_of(url)   # the panel has looked at it too, but it is this one that goes there
    async with _outside() as web:
        body = b""
        try:
            async with web.get(url, allow_redirects=False) as answer:
                if answer.status != 200:
                    raise oauth.Wrong(tr(f"the site {host} answers with the code {answer.status}", f"сайт {host} відповідає кодом {answer.status}"))
                async for part in answer.content.iter_any():
                    body += part
                    if len(body) > DOCUMENT:
                        raise oauth.Wrong(tr(f"the site {host} answers with something too long", f"сайт {host} відповідає чимось задовгим"))
        except (aiohttp.ClientError, TimeoutError, OSError, ValueError):   # ValueError: a name no site can have, with 64 letters between two dots
            raise oauth.Wrong(tr(f"the site {host} does not answer", f"сайт {host} не відповідає")) from None
    try:
        text = body.decode("utf-8")
        json.loads(text)   # what it says is read by oauth.asked()
    except (ValueError, RecursionError):
        raise oauth.Wrong(tr(f"the site {host} answers with something that is not JSON", f"сайт {host} відповідає чимось, що не є JSON")) from None
    return text


async def answer(pool, client_id: str) -> None:
    document, error = None, ""
    try:
        document = await fetch(client_id)
    except oauth.Wrong as e:
        error = str(e)
    log.info("a document of an app: %s", "read" if document else "not read")   # no word of the stranger's: deploy.sh takes some for a failure
    await pool.execute("UPDATE core.app_clients SET document = $2, error = $3 WHERE client_id = $1", client_id, document, error)


async def documents(pool) -> None:
    asked = await pool.fetch("SELECT client_id FROM core.app_clients WHERE document IS NULL AND error = '' "
                             "AND asked_at > now() - interval '1 minute'")   # of an older one nobody waits for the answer
    await asyncio.gather(*(answer(pool, r["client_id"]) for r in asked))


# ---------- events ----------
class Failed(Exception):
    """In one word, as SEP-3415 names them: this is all that the app and the owner hear of what an address answers."""


def told(why: str) -> str:
    """The word for the owner."""
    return {"": "", "timeout": tr("the site does not answer in time", "сайт не відповідає вчасно"),
            "tls_error": tr("there is no safe connection to the site", "немає захищеного зʼєднання із сайтом"),
            "connection_refused": tr("the site does not answer", "сайт не відповідає"),
            "http_4xx": tr("the site does not take the events (4xx)", "сайт не приймає подій (4xx)"),
            "http_5xx": tr("the site has an error of its own (5xx)", "на сайті помилка (5xx)")}.get(
        why, tr("the site answers something wrong", "сайт відповідає щось не те"))


def _signed(secret: str, message_id: str, sub_id: str, body: bytes) -> dict[str, str]:
    """As Standard Webhooks has it."""
    at = str(int(time.time()))
    key = base64.b64decode(secret.removeprefix("whsec_"))
    signature = base64.b64encode(hmac.digest(key, f"{message_id}.{at}.".encode() + body, "sha256")).decode()
    return {"Content-Type": "application/json", "webhook-id": message_id, "webhook-timestamp": at, "webhook-signature": f"v1,{signature}",
            "X-MCP-Subscription-Id": sub_id}


async def post(r, sub_id: str, message_id: str, what: dict, read: int = 0) -> tuple[int, bytes]:
    """The code of the answer, and the answer when its end comes within read bytes. r: the url and the secret of the subscription. Failed: there is none."""
    if not oauth.hook_host(r["url"]):   # the server has looked at it too, but it is this one that goes there
        raise Failed("connection_refused")
    body, said = json.dumps(what, separators=(",", ":")).encode(), b""
    try:
        async with _outside() as web, web.post(URL(r["url"], encoded=True), data=body, headers=_signed(r["secret"], message_id, sub_id, body),
                                               allow_redirects=False) as answer:
            while read and (part := await answer.content.readany()):
                said += part
                if len(said) > read:
                    return answer.status, b""
            return answer.status, said
    except TimeoutError:
        raise Failed("timeout") from None
    except aiohttp.ClientSSLError:
        raise Failed("tls_error") from None
    except (aiohttp.ClientError, OSError, ValueError):   # ValueError: as in fetch()
        raise Failed("connection_refused") from None


async def challenge(pool, r) -> None:
    """Whether the address wants what will be posted there: it has to repeat a word nobody else has heard."""
    word, why = secrets.token_urlsafe(32), "challenge_failed"
    try:
        status, said = await post(r, r["id"], "msg_verification_" + secrets.token_hex(16), {"type": "verification", "challenge": word}, ECHO)
        if status >= 400:
            why = f"http_{status // 100}xx"
        elif status < 300 and hmac.compare_digest(str(json.loads(said)["challenge"]).encode(), word.encode()):
            why = ""
    except Failed as e:
        why = str(e)
    except (ValueError, KeyError, TypeError, RecursionError):
        pass
    await pool.execute("UPDATE core.app_events SET verified_at = CASE WHEN $2 = '' THEN now() END, error = $2 WHERE id = $1 AND verified_at IS NULL", r["id"], why)


async def challenges(pool) -> None:
    # known: to the same app the address has said yes within a day, so it is not asked about every chat anew
    asked = await pool.fetch(
        "WITH known AS (UPDATE core.app_events e SET verified_at = o.verified_at FROM core.app_events o WHERE o.grant_id = e.grant_id AND o.url = e.url "
        "AND o.verified_at > now() - interval '1 day' AND e.verified_at IS NULL RETURNING e.id) "
        "SELECT id, url, secret FROM core.app_events WHERE verified_at IS NULL AND error = '' AND created_at > now() - interval '1 minute' AND id NOT IN (SELECT id FROM known)")
    await asyncio.gather(*(challenge(pool, r) for r in asked))


# a subscription that is alive, of an app that still has access: $2 is the address of the server today
LIVE = "core.app_events e JOIN core.app_grants g ON g.id = e.grant_id AND g.resource = $2 AND e.verified_at IS NOT NULL AND e.expires_at > now()"
# There is no mark of what has been looked at: the last hour is read again and again, by the index of the time, and a stop shorter than that
# loses nothing. History that is read in, and an edit, are no news. date_trunc: Telegram tells the time in whole seconds, as in wake_messages.
# NOT EXISTS: many times cheaper than to have each row refused. OFFSET 0: each is looked up by the index. As a join it goes by the statistics,
# which know nothing of the last hour, and compares every row with every other one
NEW = f"""INSERT INTO core.app_deliveries (sub_id, account_id, chat_id, msg_id, at)
SELECT e.id, $1::int, m.chat_id, m.msg_id, m.date FROM {LIVE} JOIN {{acc}}.wake_messages m ON e.chat_id IS NULL OR e.chat_id = m.chat_id
WHERE m.date >= date_trunc('second', e.created_at) AND m.date > now() - interval '1 hour' AND NOT EXISTS (
    SELECT 1 FROM core.app_deliveries d WHERE d.sub_id = e.id AND d.account_id = $1 AND d.chat_id = m.chat_id AND d.msg_id = m.msg_id OFFSET 0)
ON CONFLICT DO NOTHING"""
# One of each subscription first, the oldest message of it, and so on: an address that is out of order does not hold up the others. Which of them
# first is left to chance: with more of them than go at once, the same ones would come first every time.
# wake_messages once more: the owner may have closed the chat since. Two hours: the last try is long over by then, and it bounds what is read.
# LATERAL with a LIMIT: as OFFSET 0 above. With thousands waiting a plain join took longer than a statement may
DUE = f"""SELECT q.* FROM (
    SELECT d.*, e.url, e.secret, row_number() OVER (PARTITION BY d.sub_id ORDER BY d.tries, d.next_at, d.at, d.msg_id) AS turn, random() AS luck
    FROM core.app_deliveries d JOIN {LIVE} ON e.id = d.sub_id WHERE d.account_id = $1 AND d.done_at IS NULL AND d.next_at <= now()) q
CROSS JOIN LATERAL (
    SELECT FROM {{acc}}.wake_messages m WHERE m.chat_id = q.chat_id AND m.msg_id = q.msg_id AND m.date > now() - interval '2 hours' LIMIT 1) still
ORDER BY q.turn, q.luck LIMIT {AT_ONCE}"""


async def deliver(pool, r) -> bool:
    """Whether it was taken."""
    at = oauth.utc(r["at"])
    event = {"eventId": r["id"], "name": oauth.EVENT, "timestamp": at, "cursor": None,
             "data": {"account": r["account_id"], "chat_id": r["chat_id"], "message_id": r["msg_id"], "time": at}}
    status, why = 0, ""
    try:
        status, _ = await post(r, r["sub_id"], r["id"], event)
        if not 200 <= status < 300 and status != 410:   # 410: it has it, or does not want this one
            why = f"http_{status // 100}xx"
    except Failed as e:
        why = str(e)
    if why and status != 413 and r["tries"] < len(AGAIN):
        await pool.execute("UPDATE core.app_deliveries SET tries = tries + 1, next_at = now() + $2::interval WHERE id = $1", r["id"], timedelta(seconds=AGAIN[r["tries"]]))
        return False
    await pool.execute("UPDATE core.app_deliveries SET tries = tries + 1, done_at = now() WHERE id = $1", r["id"])
    await pool.execute("UPDATE core.app_events SET error = $2 WHERE id = $1 AND error <> $2", r["sub_id"], why)
    return not why


async def deliveries(pool) -> bool:
    """Whether there may be more at once."""
    if not await pool.fetchval("SELECT EXISTS (SELECT 1 FROM core.app_events)"):
        return False
    due = []
    for a in await pool.fetch("SELECT id FROM core.accounts WHERE enabled ORDER BY id"):
        acc = schema.schema_name("account", a["id"])
        await pool.execute(NEW.format(acc=acc), a["id"], oauth.RESOURCE)
        due.append(await pool.fetch(DUE.format(acc=acc), a["id"], oauth.RESOURCE))
    if taken := await asyncio.gather(*(deliver(pool, r) for rows in due for r in rows)):
        log.info("events: %d taken, %d not", sum(taken), len(taken) - sum(taken))   # why not is said in the panel: deploy.sh takes some words for a failure
    return any(len(rows) == AT_ONCE for rows in due)


async def tidy(pool) -> None:
    """What nobody will ask for: after a day, and a subscription that was given up while it was being made."""
    await pool.execute("DELETE FROM core.app_deliveries WHERE created_at < now() - interval '1 day'")
    await pool.execute("DELETE FROM core.app_events WHERE expires_at < now() - interval '1 day' OR verified_at IS NULL AND created_at < now() - interval '1 minute'")


# ---------- the service ----------
async def _again(job, pool, every: float) -> None:
    while True:
        try:
            if not await job(pool):
                await asyncio.sleep(every)
        except asyncpg.InvalidPasswordError:   # also for a moment at the first start: see min_size=0 below
            log.warning("courier_app cannot log in: is COURIER_DB_PASSWORD set for the collector and the courier?")
            await asyncio.sleep(max(every, 10))
        except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as e:
            log.warning("the database is away (%s)", type(e).__name__)
            await asyncio.sleep(max(every, 10))


async def run_courier(every: float = 1) -> None:
    if not cfg.mcp_origin:
        log.info("MCP_ORIGIN is empty: nothing to do")
        await asyncio.Event().wait()
    # a name whose servers are silent keeps its thread for longer than an address is waited for. By itself there would be a few more of them than
    # processors: one app could take them all, or more than the container lets it have
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(NAMES))
    # min_size=0: the collector creates the role and sets its password, maybe later than this starts. One connection, never held while an address
    # is asked; each job goes its own way, so that a slow address does not hold up the others
    async with asyncpg.create_pool(cfg.courier_db_url, min_size=0, max_size=1) as pool:
        log.info("courier up")
        await asyncio.gather(*(_again(job, pool, every * n) for job, n in ((documents, 1), (challenges, 1), (deliveries, 5), (tidy, 60))))
