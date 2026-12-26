# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The reading of Telegram inside the program: the collector and the indexer of the server, as long as this copy of the
program is the one that holds the connection (owner.py). Imported only then: Telethon takes a second and 50 MB."""
import asyncio
import contextlib
import json
import logging
import os
import runpy
import time
from pathlib import Path

from telethon import utils
from telethon.tl.functions.updates import GetStateRequest
from telethon.tl.types import InputPeerChannel, InputPeerChat, InputPeerSelf, InputPeerUser, PeerChannel, PeerChat

from .. import ahead, config, settings
from ..collect import FLOOD, LOST, NO_LOGIN_ALERT, Collector, NotYet, extend_backfill, make_client, person_name, without_login
from ..common import raise_alert, set_state
from ..config import SERVICE_CHATS, cfg
from ..indexer import index_forever
from ..internal import serve_internal
from ..writes import Writer
from . import home, owner, store
from .db import Pool

log = logging.getLogger("lite.reading")
LIST = 40.0       # for the list of chats: 1700 of them take 4 s, and up to half a minute when it is read again and again
LOOK = 3          # seconds between two looks at what was changed
SETTLE = 1.0      # after taking the lock: Telegram may not know yet that the last owner is gone
LEAVE = 1.0       # to say goodbye to Telegram; an AI client waits for us no longer than two seconds


class Reader(Collector):
    """The collector of a program that is started and closed many times a day, and that nobody waits a night for."""
    caught_up = False

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.listed = asyncio.Event()        # Telegram has answered, with the list of chats or with an error
        self.read = False                    # with the list
        self.known: dict[int, object] = {}   # as it was the last time

    async def recall(self) -> None:
        said = json.loads(await self.pool.fetchval("SELECT value FROM state WHERE key = 'peers'") or "{}")
        self.known = {int(chat_id): peer_of(int(chat_id), key) for chat_id, key in said.items()}

    async def sync_dialogs(self) -> None:
        try:
            await super().sync_dialogs()
        except Exception:   # nobody waits in vain. Not when the connection is being closed: nobody is answered any more
            self.listed.set()
            raise
        self.read = True
        self.listed.set()
        await set_state(self.pool, "peers", json.dumps({
            chat_id: None if isinstance(p, InputPeerSelf) else getattr(p, "access_hash", 0) for chat_id, p in self.all_peers.items()}))

    async def in_doubt(self) -> bool:
        """A group closed to the agent may have become a supergroup while nobody looked, and only the list tells that the two
        are one. So may one that the owner has closed by a number not known here."""
        return any(isinstance(self.known.get(c), InputPeerChat | None) for c in await self.closed() - SERVICE_CHATS)

    async def dialog(self, chat_id: int | None = None):
        """What is known since the last time is read at once, Telegram takes up to half a minute to give the list. A new chat
        waits for it, and where a closed one is in doubt so do a basic group, a @name and a search everywhere."""
        if self.read:
            return self.all_peers.get(chat_id)
        peer = self.known.get(chat_id)
        if peer is not None and not isinstance(peer, InputPeerChat) or (peer or chat_id is None) and not await self.in_doubt():
            return peer
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.listed.wait(), LIST)
        if not self.read and (not self.listed.is_set() or await self.in_doubt()):
            raise NotYet
        return (self.all_peers or self.known).get(chat_id)

    async def beat(self) -> bool:
        """After a silence, the sleep of the computer for one, nothing that came meanwhile is in the archive yet."""
        if silent := await super().beat():
            self.caught_up = False
            await set_state(self.pool, "caught_up", "")
        return silent

    async def poll_chats(self) -> bool:
        if not self.all_peers:   # Telegram has not given the list of chats: none was read, whatever the pass says
            return await super().poll_chats()
        if not self.caught_up:   # the new messages of every chat first: a look at the old ones takes seconds a chat
            self.may_look_back = False
            try:
                if not await super().poll_chats():
                    return False
            finally:
                self.may_look_back = True
            self.caught_up = True
            await set_state(self.pool, "caught_up", "yes")
            if not self.to_reread and not await self.unfinished():
                return True
        return await super().poll_chats()

    async def pause(self, seconds: int) -> None:
        """Between two passes over all the chats the history of those that need it is read further, without a pause.
        What an agent or a command has changed waits for seconds, not for the end of it."""
        until, history = time.monotonic() + seconds, self.caught_up
        while time.monotonic() < until and not await self.to_look_again():
            if await self.beat():
                return
            chat_id = next((c for c in await self.unfinished() if c in self.peers and c not in self.failing), None) if history else None
            if chat_id is None:
                await asyncio.sleep(min(LOOK, max(until - time.monotonic(), 0)))
                continue
            try:
                await self.read_back(chat_id, self.peers[chat_id])
            except LOST:
                raise
            except Exception as e:  # noqa: BLE001 - Telegram asks to wait, for one: the next pass meets it too, and says so
                log.warning("history: %r", e)
                history = False

    async def tell_unreadable(self, through: bool) -> None:
        """For the bot, which empties the alert once it is delivered. The agent sees the same in "problems"."""

    async def sync_activity(self) -> None:
        """For the panel alone."""

    async def cleanup(self) -> None:
        await super().cleanup()
        # as in notify.send_audit()
        await self.pool.execute("DELETE FROM audit WHERE at < now() - interval '90 days' AND NOT coalesce(ref, '') = ANY($1::text[])", [r["ref"] for r in await ahead.found(self.pool)])
        kept = {r["media_path"] for r in await self.pool.fetch("SELECT media_path FROM messages WHERE media_path IS NOT NULL")}
        await asyncio.to_thread(sweep, Path(cfg.media_dir), kept)


def peer_of(chat_id: int, key: int | None):
    """key: the access hash, None for the chat with oneself."""
    if key is None:
        return InputPeerSelf()
    number, kind = utils.resolve_id(chat_id)
    return InputPeerChat(number) if kind is PeerChat else InputPeerChannel(number, key) if kind is PeerChannel else InputPeerUser(number, key)


def sweep(folder: Path, kept: set[str]) -> None:
    """Files no message has any more: on Windows one that is open somewhere cannot be deleted with its message."""
    old = time.time() - 3600   # one being downloaded is not in the database yet
    for path in folder.rglob("*"):
        try:
            if path.is_file() and path.relative_to(folder).as_posix() not in kept and path.stat().st_mtime < old:
                path.unlink()
        except OSError as e:
            log.warning("a file that is no longer needed stays: %s", type(e).__name__)


async def _signed_in(made: int, still) -> None:
    """Until somebody signs in again (the file of the session is another one), or this copy is not the owner any more."""
    while home.session_made() == made and still():
        await asyncio.sleep(1)


async def _first_of(*jobs) -> None:
    """Until one of them ends; the others are ended with it. Raises what ended it."""
    tasks = [asyncio.ensure_future(j) for j in jobs]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in sorted(done, key=lambda t: not isinstance(t.exception(), LOST)):   # a lost login says more than its consequences
            t.result()
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def take_settings() -> None:
    """settings.env as it is now: this copy may be older than the first sign-in, or than a change of what is kept and for how
    long. The language and the time zone stay: they are in the descriptions the client has already read."""
    home.load()
    try:
        now = runpy.run_path(config.__file__)["cfg"]
    except ValueError as e:
        log.error("the last settings stay: %s", e)
        return
    settings.DEFAULTS.update({k: getattr(now, k) for k in settings.DEFAULTS})
    cfg.tg_api_id, cfg.tg_api_hash = now.tg_api_id, now.tg_api_hash


async def connected(pool: Pool, made: int, still) -> None:
    """One connection, until it ends or the session is replaced."""
    take_settings()
    client = make_client(home.read(home.SESSION))
    try:
        await client.connect()
        if not await client.is_user_authorized():
            await client(GetStateRequest())   # says why
        me = await client.get_me()
        await set_state(pool, "me", json.dumps({"id": me.id, "name": person_name(me), "username": me.username}, ensure_ascii=False))
        await set_state(pool, "caught_up", "")
        # however short it was: edits and deletions made while nobody listened are looked for, as after any silence
        await pool.execute("UPDATE state SET updated_at = updated_at - interval '1 hour' WHERE key = 'heartbeat'")
        await set_state(pool, "session", "ok")
        await pool.execute("UPDATE state SET value = '' WHERE key = 'alert:collector'")
        log.info("connected to Telegram")
        await settings.load(pool)
        await extend_backfill(pool)
        col = Reader(pool, client, me.id)
        await col.recall()
        col.register()
        port, writer = asyncio.get_running_loop().create_future(), Writer(col, me.id, 1)

        async def announce() -> None:
            with owner.announced(await port, cfg.internal_token):
                await asyncio.Event().wait()
        await _first_of(col.poll_loop(), col.media_loop(), serve_internal(col, me.id, 1, 1, port, writer), writer.run(), announce(),
                        writer.until_disconnected(), _signed_in(made, still))
    finally:
        try:
            await asyncio.wait_for(client.disconnect(), LEAVE)
        except Exception as e:  # noqa: BLE001
            log.warning("disconnect: %s", type(e).__name__)


async def telegram(pool: Pool, still) -> None:
    """Connected again and again, for as long as this copy of the program is the owner."""
    await asyncio.sleep(SETTLE)
    delay = 5.0
    while still():
        started, made = time.monotonic(), home.session_made()
        try:
            if made:
                await connected(pool, made, still)
                delay = 5.0
                continue   # signed in again
            lost = True
        except LOST as e:
            log.error("not signed in: %s", type(e).__name__)
            lost = True
        except FLOOD as e:
            lost, delay = False, min(e.seconds + 1.0, 900.0)
            log.warning("Telegram asks to wait %s s", e.seconds)
        except Exception as e:  # noqa: BLE001 - no network, for one: the archive is there all the same
            lost = False
            delay = 5.0 if time.monotonic() - started > 300 else min(delay * 2, 300.0)
            log.warning("the connection to Telegram ended: %r", e)
        if lost:
            await set_state(pool, "session", "revoked" if made else "none")
            await raise_alert(pool, NO_LOGIN_ALERT)
            while home.session_made() == made and still():
                await _first_of(_signed_in(made, still), without_login(pool))
        else:
            await _first_of(_signed_in(made, still), asyncio.sleep(delay))


async def own(pool: Pool, still) -> None:
    """still(): this copy is the owner, asked before every connection."""
    os.makedirs(cfg.media_dir, exist_ok=True)
    await _first_of(telegram(pool, still), index_forever(store.Pools(pool)))
