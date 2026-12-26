# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The program: the tools for the agent in front, over stdio or HTTP, the reading of Telegram behind (reading.py)."""
import asyncio
import contextlib
import importlib
import logging
import os
import signal
import socket
import sys

import uvicorn

from .. import mcp_server, scope
from ..common import setup_logging
from . import home, owner, store
from .db import Pool

log = logging.getLogger("lite")
AGAIN = 3.0        # seconds between two looks at the lock


async def behind(pool: Pool) -> None:
    """read() until the program is updated: a window of the client left open would go on with the old one, in a database made for
    the new one. The program ends then, and the client starts the new one."""
    reading = asyncio.ensure_future(read(pool))
    try:
        while not reading.done():
            with contextlib.suppress(Exception):   # the file may be gone: read() says so
                if await pool.fetchval("PRAGMA user_version") > store.VERSION:
                    log.error("the database is of a newer version of the program by now: start it again")
                    return
            await asyncio.wait({reading}, timeout=AGAIN)
    finally:
        reading.cancel()
        await asyncio.wait({reading}, timeout=1.5)


async def read(pool: Pool) -> None:
    """No trouble of it ends the tools. It ends by itself only when the folder was deleted under it: what the program has
    open is then a database that the owner did not want any more, and a lock that no other copy sees."""
    made = home.which()
    while home.which() == made:
        lock = None
        try:
            if (lock := owner.take(home.LOCK)) is not None:
                owner.forget()   # the last one may have been killed, and its port taken by another program
                # in a thread: an AI client is waiting for the first answers meanwhile
                reading = await asyncio.to_thread(importlib.import_module, ".reading", __package__)
                await reading.own(pool, lambda: home.which() == made and owner.ours(lock))
        except Exception:  # noqa: BLE001
            log.exception("the reading of Telegram")
        finally:
            if lock is not None:
                os.close(lock)   # last of all: the next owner connects at once
        await asyncio.sleep(AGAIN)
    log.error("%s was deleted or replaced while the program was running: start it again", home.HOME)


class Http(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):
        yield   # they are ours


def http() -> Http:
    # host: for one of this computer the library checks Host and Origin itself, against pages in a browser
    app = mcp_server.mcp.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, json_response=True, host="127.0.0.1")
    app.add_middleware(mcp_server.BearerAuth)
    return Http(uvicorn.Config(app, log_level="warning", proxy_headers=False, timeout_graceful_shutdown=1))


async def main(door: socket.socket | None = None) -> None:
    """door: where to listen for HTTP; without it stdio. Leaves through os._exit: the thread that reads stdin cannot be told to stop."""
    setup_logging()
    logging.getLogger("mcp.server.mcpserver.server").setLevel(logging.WARNING)   # quotes messages, as in mcp_server.main()
    pool = await store.open_db(home.DATABASE)
    scope.pools = store.Pools(pool)
    loop, stop = asyncio.get_running_loop(), asyncio.Event()
    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: loop.call_soon_threadsafe(stop.set))
    server = http() if door else None
    front = asyncio.ensure_future(server.serve(sockets=[door]) if server else mcp_server.mcp.run_stdio_async())
    reading, told = asyncio.ensure_future(behind(pool)), asyncio.ensure_future(stop.wait())
    if door:
        print(f"http://127.0.0.1:{door.getsockname()[1]}/mcp", file=sys.stderr)
    await asyncio.wait({front, told, reading}, return_when=asyncio.FIRST_COMPLETED)
    failed = front.done() and not front.cancelled() and front.exception()
    if failed:
        log.error("stopped: %r", failed)
    failed = failed or reading.done()
    if server:
        server.should_exit = True
    reading.cancel()
    await asyncio.wait({reading, *({front} if server else ())}, timeout=1.5)
    await asyncio.wait({asyncio.ensure_future(pool.close())}, timeout=0.5)
    logging.shutdown()
    sys.stderr.flush()
    os._exit(1 if failed else 0)
