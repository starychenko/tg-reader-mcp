# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The way out for the services that have none (container "courier"): what an app that asks to be connected says of itself, from the address
it names (reader/oauth.py). The panel leaves the address in core.app_clients and takes the answer from there.

The address is a stranger's word: it may lead into our own network, or to an answer without an end. So there is nothing here worth taking, only
public addresses are gone to, by their names, and a little is read."""
import asyncio
import ipaddress
import json
import logging
import socket

import aiohttp
import asyncpg
from aiohttp.abc import AbstractResolver
from aiohttp.resolver import ThreadedResolver

from . import oauth
from .config import cfg
from .lang import tr

log = logging.getLogger("courier")
SECONDS = 10           # for all of it: the panel waits a little longer (admin.py)
DOCUMENT = 64 * 1024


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


async def fetch(url: str) -> str:
    """oauth.Wrong: why there is no document, in words for the owner."""
    host = oauth.host_of(url)   # the panel has looked at it too, but it is this one that goes there
    # no compression: the limit is of what comes; no cookies, no redirects, no proxy of the environment
    async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=PublicOnly(), family=socket.AF_INET, use_dns_cache=False),
                                     timeout=aiohttp.ClientTimeout(total=SECONDS), auto_decompress=False,
                                     headers={"Accept": "application/json", "Accept-Encoding": "identity", "User-Agent": "tg-reader-mcp"}) as web:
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


async def run_courier(every: float = 1) -> None:
    if not cfg.mcp_origin:
        log.info("MCP_ORIGIN is empty: nothing to do")
        await asyncio.Event().wait()
    # min_size=0: the collector creates the role and sets its password, maybe later than this starts
    pool = await asyncpg.create_pool(cfg.courier_db_url, min_size=0, max_size=1)
    log.info("courier up")
    while True:
        try:
            asked = await pool.fetch("SELECT client_id FROM core.app_clients WHERE document IS NULL AND error = '' "
                                     "AND asked_at > now() - interval '1 minute'")   # of an older one nobody waits for the answer
            await asyncio.gather(*(answer(pool, r["client_id"]) for r in asked))
            await asyncio.sleep(every)
        except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as e:
            log.warning("the database is away (%s)", type(e).__name__)
            await asyncio.sleep(max(every, 10))
