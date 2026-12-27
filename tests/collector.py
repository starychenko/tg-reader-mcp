"""The collector on a real, EMPTY Postgres named "reader" and a stand-in of Telegram: Telethon's own iterators, events and
types over made-up chats, nothing goes outside.

    DATABASE_URL=postgresql://reader:pw@localhost:5432/reader python tests/collector.py
"""
import asyncio
import contextlib
import copy
import errno
import hashlib
import html
import json
import logging
import os
import re
import shutil
import signal
import socket
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import asyncpg
import httpx
import telethon.tl.types as T
from telethon import errors, events, utils
from telethon.sessions import StringSession
from telethon.tl import functions
from telethon.tl.functions.messages import GetHistoryRequest

from reader import ahead, collect, common, confirm, crypto, digest, internal, journal, notify, outgoing, permits, recognizer, schema, settings, sight, writes
from reader.config import SERVICE_CHATS, cfg

NOW = datetime.now(timezone.utc).replace(microsecond=0)
# the owner, a private chat, a basic group, two supergroups
ME, OLENA, GROUP, TEAM, OTHER = 111, 222, -900, -1000000000500, -1000000000600
DB = None


def message(chat: int, mid: int, text: str = "", *, days: float = 0, media=None, edited=None, **more) -> T.Message:
    return T.Message(id=mid, peer_id=utils.get_peer(chat), date=NOW - timedelta(days=days, minutes=-mid / 1000), message=text,
                     media=media, edit_date=edited, from_id=T.PeerUser(OLENA), **more)


def photo(size: int, id: int = 0):
    return T.MessageMediaPhoto(photo=T.Photo(id=id or size, access_hash=1, file_reference=b"", date=NOW, dc_id=2,
                                             sizes=[T.PhotoSize("y", 100, 100, size)]))


def doc(size: int, name: str = "ціни.csv", id: int = 0):
    return T.MessageMediaDocument(document=T.Document(id=id or size, access_hash=1, file_reference=b"", date=NOW, dc_id=2, size=size,
                                                      mime_type="text/csv", attributes=[T.DocumentAttributeFilename(name)]))


def peer(chat: int):
    pid, cls = utils.resolve_id(chat)
    return T.InputPeerSelf() if chat == ME else {T.PeerUser: lambda: T.InputPeerUser(pid, 1), T.PeerChat: lambda: T.InputPeerChat(pid),
                                                 T.PeerChannel: lambda: T.InputPeerChannel(pid, 1)}[cls]()


def in_topic(topic: int, to: int = 0, **more) -> dict:
    """For message(): in this topic of a forum, and an answer to that message of it."""
    return {"reply_to": T.MessageReplyHeader(forum_topic=True, reply_to_msg_id=to or topic, reply_to_top_id=topic if to else None, **more)}


def topic_of(m) -> int:
    h = m.reply_to
    return (h.reply_to_top_id or h.reply_to_msg_id) if h and h.forum_topic else 1


def topic(id: int, title: str, **more) -> T.ForumTopic:
    return T.ForumTopic(**{"id": id, "date": NOW, "peer": T.PeerChannel(500), "title": title, "icon_color": 0, "top_message": id,
                           "read_inbox_max_id": 0, "read_outbox_max_id": 0, "unread_count": 0, "unread_mentions_count": 0, "unread_reactions_count": 0,
                           "unread_poll_votes_count": 0, "from_id": T.PeerUser(OLENA), "notify_settings": T.PeerNotifySettings(), **more})


class Telegram(collect.ReadOnlyClient):
    """What Telethon asks the server is answered from self.chats: marked id -> its messages."""

    def __init__(self):
        super().__init__(StringSession(""), 1, "x")
        self.chats: dict[int, list] = {}
        self.dialogs: list[int] = []       # chats in the list of dialogs
        self.entities = {OLENA: T.User(id=OLENA, first_name="Олена", access_hash=1),
                         ME: T.User(id=ME, first_name="Я", access_hash=1, is_self=True),
                         GROUP: T.Chat(id=900, title="Група", photo=T.ChatPhotoEmpty(), participants_count=3, date=NOW, version=1),
                         **{c: T.Channel(id=utils.resolve_id(c)[0], title=title, photo=T.ChatPhotoEmpty(), access_hash=1, megagroup=True,
                                         date=NOW - timedelta(days=900)) for c, title in ((TEAM, "Команда"), (OTHER, "Сусіди"))}}
        self.filters: list = []
        self.topics: dict[int, list] = {}  # of the forums
        self.page = 100                    # topics in an answer: the server may give fewer than asked for
        self.unread: dict[int, dict] = {}  # chat -> what its dialog has besides the usual
        self.fail = lambda name, request: None      # an exception to answer with instead
        self.on_download = None                     # awaited before a file is written
        self.mute = None                            # until when all the chats are muted
        self.asked: list[str] = []
        self.wrote: list = []              # the requests that change something
        self.random: dict[int, int] = {}   # random_id -> the message it made
        self.parts: dict[int, dict] = {}   # of the files being sent
        self.files: dict[int, bytes] = {}  # those that have gone: message -> the whole of it
        self.queue: dict[int, list] = {}   # chat -> its scheduled messages, with numbers of their own

    async def __call__(self, request, ordered=False, flood_sleep_threshold=None):
        name = collect.request_name(request)
        assert not collect.costs(request), name
        if not collect.request_allowed(name, False):
            assert collect.write_allowed(request), name
            self.wrote.append(request)
        self.asked.append(name)
        if e := self.fail(name, request):
            raise e
        return self.heard(getattr(self, name.replace(".", "_"))(request))

    def _id(self, p) -> int:
        return ME if isinstance(p, T.InputPeerSelf) else utils.get_peer_id(p)

    def _of(self, p) -> list:
        return sorted(self.chats.get(self._id(p), []), key=lambda m: -m.id)

    def _answer(self, cls, messages, **more):
        people = [e for e in self.entities.values() if isinstance(e, T.User)]
        return cls(messages=messages, users=people, chats=[e for e in self.entities.values() if e not in people], **more)

    def messages_GetHistoryRequest(self, r):
        ms = self._of(r.peer)
        start = next((i for i, m in enumerate(ms) if (m.id < r.offset_id if r.offset_id else m.date < r.offset_date)), len(ms)) if r.offset_id or r.offset_date else 0
        start += r.add_offset
        return self._answer(T.messages.MessagesSlice, ms[max(start, 0):max(start + r.limit, 0)], count=len(ms), topics=[])

    @staticmethod
    def _is(kind, m) -> bool:
        return isinstance(kind, T.InputMessagesFilterEmpty) or isinstance(m.media, {
            T.InputMessagesFilterDocument: T.MessageMediaDocument, T.InputMessagesFilterPhotos: T.MessageMediaPhoto}.get(type(kind), ()))

    def messages_SearchRequest(self, r):
        # for General, the first topic, there may come matches of the others; without words the date is not looked at
        ms = [m for m in self._of(r.peer) if r.q in (m.message or "") and self._is(r.filter, m) and (not r.offset_id or m.id < r.offset_id)
              and (not r.max_date or not r.q or m.date < r.max_date) and (r.top_msg_id in (None, 1) or topic_of(m) == r.top_msg_id)]
        return self._answer(T.messages.MessagesSlice, ms[:r.limit], count=len(ms), topics=[])

    def messages_GetRepliesRequest(self, r):
        ms = [m for m in self._of(r.peer) if topic_of(m) == r.msg_id and
              (m.id < r.offset_id if r.offset_id else not r.offset_date or m.date < r.offset_date)]
        return self._answer(T.messages.MessagesSlice, ms[:r.limit], count=len(ms), topics=[])

    def messages_GetForumTopicsRequest(self, r):
        rows = self.topics.get(utils.get_peer_id(r.peer))
        if rows is None:
            raise errors.ChannelForumMissingError(r)
        have = {m.id: m for m in self._of(r.peer)}

        def last(t) -> tuple:   # the order is by the last messages, not by the days the topics were made
            return getattr(have.get(t.top_message), "date", NOW - timedelta(days=3000)), t.top_message, t.id
        page = sorted((t for t in rows if not r.offset_topic or last(t) < (r.offset_date, r.offset_id, r.offset_topic)), key=last, reverse=True)
        page = page[:min(r.limit, self.page)]
        return T.messages.ForumTopics(count=len(rows), topics=page, messages=[have.get(t.top_message) or message(self._id(r.peer), t.top_message, days=3000)
                                                                              for t in page], chats=[], users=[], pts=1)

    def messages_SearchGlobalRequest(self, r):
        ms = sorted((m for c in self.chats for m in self.chats[c] if r.q in (m.message or "") and self._is(r.filter, m)), key=lambda m: m.date, reverse=True)
        at = next((i + 1 for i, m in enumerate(ms) if r.offset_id == m.id), 0)
        return self._answer(T.messages.MessagesSlice, ms[at:at + r.limit], count=len(ms), next_rate=1, topics=[])

    def _by_id(self, messages, ids):
        have, ids = {m.id: m for m in messages}, [getattr(i, "id", i) for i in ids]
        return self._answer(T.messages.Messages, [have.get(i) or T.MessageEmpty(i, None) for i in ids], topics=[])

    def channels_GetMessagesRequest(self, r):
        return self._by_id(self._of(r.channel), r.id)

    def messages_GetMessagesRequest(self, r):   # outside channels the numbers are one row for the whole account
        return self._by_id([m for chat, ms in self.chats.items() if chat > -1000000000000 for m in ms], r.id)

    def messages_GetDialogFiltersRequest(self, r):
        return T.messages.DialogFilters(filters=copy.deepcopy(self.filters))

    def _dialogs(self, cls, chats, **more):
        rows = [T.Dialog(**{"peer": utils.get_peer(c), "top_message": max([m.id for m in self.chats.get(c, [])] or [0]), "read_inbox_max_id": 0,
                            "read_outbox_max_id": 0, "unread_count": 0, "unread_mentions_count": 0, "unread_reactions_count": 0,
                            "unread_poll_votes_count": 0, "notify_settings": T.PeerNotifySettings(mute_until=self.mute),
                            **copy.deepcopy(self.unread.get(c, {}))}) for c in chats]
        return self._answer(cls, [max(self.chats[c], key=lambda m: m.id) for c in chats if self.chats.get(c)], dialogs=rows, **more)

    def messages_GetDialogsRequest(self, r):
        at = 0 if isinstance(r.offset_peer, T.InputPeerEmpty) else self.dialogs.index(self._id(r.offset_peer)) + 1
        return self._dialogs(T.messages.DialogsSlice, self.dialogs[at:at + r.limit], count=len(self.dialogs))

    def messages_GetPeerDialogsRequest(self, r):
        for p in r.peers:   # one chat that cannot be read, and the whole request is refused
            if e := self.fail("", p):
                raise e
        return self._dialogs(T.messages.PeerDialogs, [self._id(p.peer) for p in r.peers], state=self.updates_GetStateRequest(None))

    def updates_GetStateRequest(self, r):
        return T.updates.State(pts=1, qts=0, date=NOW, seq=1, unread_count=0)

    def channels_GetChannelsRequest(self, r):   # by its number alone: one not met before
        raise errors.ChannelInvalidError(r)

    def users_GetUsersRequest(self, r):
        return [self.entities[ME]]

    # ---------- writing ----------
    def _put(self, chat: int, text: str, random_id: int, **more) -> int:
        if random_id in self.random:
            raise errors.RandomIdDuplicateError(None)
        mid = self.random[random_id] = max([m.id for ms in self.chats.values() for m in ms] or [0]) + 1
        self.chats.setdefault(chat, []).append(T.Message(id=mid, peer_id=utils.get_peer(chat), date=datetime.now(timezone.utc).replace(microsecond=0),
                                                         message=text, out=True, from_id=T.PeerUser(ME), **more))
        return mid

    @staticmethod
    def _page(r):
        """The page an address leads to, which Telegram opens and shows under the message unless it is told not to."""
        return None if r.no_webpage or "://" not in r.message else T.MessageMediaWebPage(T.WebPageEmpty(id=1))

    @staticmethod
    def _come(entities) -> list:
        """The entities as they come, from what was sent."""
        return [T.MessageEntityMentionName(e.offset, e.length, e.user_id.user_id) if isinstance(e, T.InputMessageEntityMentionName) else e for e in entities or ()]

    @staticmethod
    def _header(r):
        """What a message answers and the topic it is in, as they come."""
        return r.reply_to and T.MessageReplyHeader(reply_to_msg_id=r.reply_to.reply_to_msg_id, reply_to_top_id=r.reply_to.top_msg_id, forum_topic=bool(r.reply_to.top_msg_id))

    def _updates(self, *updates):
        return T.Updates(updates=list(updates), users=[], chats=[], date=NOW, seq=1)

    def _later(self, r, **more):
        """Scheduled: from 5 on, as the messages of the chats here, so that one number is in both places."""
        if r.random_id in self.random:
            raise errors.RandomIdDuplicateError(r)
        there = self.queue.setdefault(self._id(r.peer), [])
        n = self.random[r.random_id] = max([m.id for m in there] or [4]) + 1
        there.append(T.Message(id=n, peer_id=utils.get_peer(self._id(r.peer)), date=r.schedule_date, message=r.message, out=True, from_id=T.PeerUser(ME),
                               entities=self._come(r.entities), reply_to=self._header(r), **more))
        return self._updates(T.UpdateMessageID(id=n, random_id=r.random_id), T.UpdateNewScheduledMessage(copy.deepcopy(there[-1])))

    def messages_GetScheduledHistoryRequest(self, r):
        return self._answer(T.messages.Messages, copy.deepcopy(self.queue.get(self._id(r.peer), [])), topics=[])

    def messages_DeleteScheduledMessagesRequest(self, r):
        there = self.queue[self._id(r.peer)]
        there[:] = [m for m in there if m.id not in r.id]
        return self._updates()

    def due(self, chat: int, n: int) -> None:
        """Its time has come: it goes as an ordinary message, with another number."""
        m = next(m for m in self.queue[chat] if m.id == n)
        self.queue[chat].remove(m)
        self._put(chat, m.message, -n)

    def messages_SendMessageRequest(self, r):
        if r.schedule_date:
            return self._later(r)
        mid = self._put(self._id(r.peer), r.message, r.random_id, media=self._page(r), entities=self._come(r.entities), reply_to=self._header(r))
        if self._id(r.peer) == OLENA:   # in private Telegram answers in short
            return T.UpdateShortSentMessage(id=mid, pts=1, pts_count=1, date=NOW, out=True)
        return self._updates(T.UpdateMessageID(id=mid, random_id=r.random_id))

    def upload_SaveFilePartRequest(self, r):
        assert len(r.bytes) <= 512 * 1024, len(r.bytes)
        self.parts.setdefault(r.file_id, {})[r.file_part] = r.bytes
        return True

    def messages_SendMediaRequest(self, r):
        file = r.media.file
        data = b"".join(self.parts[file.id][i] for i in range(file.parts))
        assert hashlib.md5(data).hexdigest() == file.md5_checksum
        media = photo(len(data)) if isinstance(r.media, T.InputMediaUploadedPhoto) else doc(len(data), r.media.attributes[0].file_name)
        if r.schedule_date:
            return self._later(r, media=media)
        mid = self._put(self._id(r.peer), r.message, r.random_id, media=media, entities=self._come(r.entities), reply_to=self._header(r))
        self.files[mid] = data
        return self._updates(T.UpdateMessageID(id=mid, random_id=r.random_id))

    def messages_ForwardMessagesRequest(self, r):
        text = next(m.message for m in self._of(r.from_peer) if m.id == r.id[0])
        fwd = T.MessageFwdHeader(date=NOW, from_id=T.PeerUser(OLENA))
        return self._updates(T.UpdateMessageID(id=self._put(self._id(r.to_peer), text, r.random_id[0], fwd_from=fwd), random_id=r.random_id[0]))

    def messages_EditMessageRequest(self, r):
        m = next((m for m in (self.queue.get(self._id(r.peer), []) if r.schedule_date else self._of(r.peer)) if m.id == r.id), None)
        if m is None:
            raise errors.MessageIdInvalidError(r)
        if (m.message, m.entities or [], r.schedule_date) == (r.message, self._come(r.entities), r.schedule_date and m.date):
            raise errors.MessageNotModifiedError(r)
        m.date, m.schedule_repeat_period = r.schedule_date or m.date, r.schedule_repeat_period
        m.message, m.entities, m.edit_date = r.message, self._come(r.entities), datetime.now(timezone.utc).replace(microsecond=0)
        m.invert_media = r.invert_media
        if m.media is None or isinstance(m.media, T.MessageMediaWebPage):
            m.media = self._page(r)
        return self._updates()

    def messages_DeleteMessagesRequest(self, r):
        for ms in (ms for chat, ms in self.chats.items() if chat > -1000000000000):
            ms[:] = [m for m in ms if m.id not in r.id]
        return T.messages.AffectedMessages(pts=1, pts_count=1)

    def channels_DeleteMessagesRequest(self, r):
        chat = self._id(r.channel)
        self.chats[chat] = [m for m in self.chats[chat] if m.id not in r.id]
        return T.messages.AffectedMessages(pts=1, pts_count=1)

    def messages_SendReactionRequest(self, r):
        m = next(m for m in self._of(r.peer) if m.id == r.msg_id)
        m.reactions = T.MessageReactions(results=[T.ReactionCount(reaction=x, count=1, chosen_order=i) for i, x in enumerate(r.reaction)])
        return self._updates()

    def messages_ReadHistoryRequest(self, r):
        self.unread[self._id(r.peer)] = {}
        return T.messages.AffectedMessages(pts=1, pts_count=1)

    def channels_ReadHistoryRequest(self, r):
        self.unread[self._id(r.channel)] = {}
        return True

    def messages_ReadDiscussionRequest(self, r):
        next(t for t in self.topics[self._id(r.peer)] if t.id == r.msg_id).unread_count = 0
        return True

    def messages_SaveDraftRequest(self, r):
        draft = T.DraftMessage(message=r.message, date=NOW, reply_to=r.reply_to, no_webpage=r.no_webpage, entities=self._come(r.entities) or None, media=r.media) \
            if r.message or r.media or getattr(r.reply_to, "reply_to_msg_id", 0) not in (0, None, getattr(r.reply_to, "top_msg_id", None)) else T.DraftMessageEmpty()
        if r.reply_to and r.reply_to.top_msg_id:
            next(t for t in self.topics[self._id(r.peer)] if t.id == r.reply_to.top_msg_id).draft = draft
        else:
            self.unread.setdefault(self._id(r.peer), {})["draft"] = draft
        return True

    def folders_EditPeerFoldersRequest(self, r):
        for p in r.folder_peers:
            self.unread.setdefault(self._id(p.peer), {})["folder_id"] = p.folder_id or None
        return self._updates()

    def account_UpdateNotifySettingsRequest(self, r):
        until = r.settings.mute_until
        until = datetime.fromtimestamp(0, timezone.utc) if until == 0 else until   # so the library reads a zero
        self.unread.setdefault(self._id(r.peer.peer), {})["notify_settings"] = T.PeerNotifySettings(
            mute_until=until, silent=r.settings.silent, show_previews=r.settings.show_previews, other_sound=r.settings.sound)
        return True

    def messages_UpdateDialogFilterRequest(self, r):
        if not (r.filter.include_peers or r.filter.pinned_peers or r.filter.groups):
            raise errors.FilterIncludeEmptyError(r)
        self.filters = [r.filter if getattr(f, "id", None) == r.id else f for f in self.filters]
        return True

    async def download_media(self, msg, file=None, **_):
        if self.on_download:
            await self.on_download(msg)
        data = b"x" * msg.file.size
        return data if file is bytes else Path(file).write_bytes(data)

    async def event(self, builder, update) -> None:
        """An update as it comes: the event Telethon makes of it goes to the handler."""
        e = builder.build(update)
        e._set_client(self)
        for handler, kind in [(h, b) for h, b in self.list_event_handlers() if isinstance(b, builder)]:
            await handler(e)

    async def raw(self, update, *people) -> None:
        """An update that is no event of Telethon, with those who came along with it."""
        update._entities = {utils.get_peer_id(e): e for e in people}
        for handler in [h for h, b in self.list_event_handlers() if isinstance(b, events.Raw) and b.filter(update)]:
            await handler(update)

    async def edit(self, new: T.Message, seen: bool = True) -> None:
        """A message changes in Telegram; seen: the collector is there to hear of it."""
        chat = utils.get_peer_id(new.peer_id)
        self.chats[chat] = [new if m.id == new.id else m for m in self.chats[chat]]
        if seen:
            await self.event(events.MessageEdited, (T.UpdateEditChannelMessage if chat < -1000000000000 else T.UpdateEditMessage)(
                message=new, pts=1, pts_count=1))

    async def delete(self, chat: int, *ids: int, seen: bool = True) -> None:
        self.chats[chat] = [m for m in self.chats[chat] if m.id not in ids]
        if seen:
            more = {"channel_id": utils.resolve_id(chat)[0]} if chat < -1000000000000 else {}
            await self.event(events.MessageDeleted, (T.UpdateDeleteChannelMessages if more else T.UpdateDeleteMessages)(
                messages=list(ids), pts=1, pts_count=1, **more))


async def fresh(*saved: int):
    """An empty database, a new Telegram and the collector of account 1 with these chats already being saved."""
    global DB
    if DB is None:
        DB = await common.connect_db()
        cfg.media_root = tempfile.mkdtemp(prefix="tgr-media-")
    cfg.media_dir = tempfile.mkdtemp(dir=cfg.media_root)
    cfg.folders, cfg.backfill_days, cfg.retention_days, cfg.text_retention_days = [], 90, 90, 365
    cfg.media_max_mb, cfg.media_max_gb, cfg.poll_sec = 50, 30, 60
    settings.DEFAULTS |= {k: getattr(cfg, k) for k in settings.DEFAULTS}   # poll_loop loads the settings on every pass
    await DB.execute("TRUNCATE messages, chats, chat_rules, dialogs, people, state, settings, purge_requests, activity, items, audit, "
                     "recognition, recognition_usage, doc_files, doc_rows, alerts_sent, closed_chats, requests, owner_settings, direct_chats, "
                     "chosen_only, chosen_chats, chosen_folders, outgoing")
    tg = Telegram()
    col = collect.Collector(DB, tg, ME)
    col.register()
    for chat in saved:
        await DB.execute("INSERT INTO chats (id, title, kind, enabled) VALUES ($1, $2, $3, true)", chat,
                         utils.get_display_name(tg.entities[chat]), collect.chat_kind(tg.entities[chat]))
        await DB.execute("INSERT INTO chat_rules (chat_id, mode) VALUES ($1, 'include')", chat)
        col.peers[chat] = peer(chat)
        tg.chats[chat] = []
        tg.dialogs.append(chat)
    return tg, col


async def row(chat: int, mid: int, what: str = "*"):
    return await DB.fetchrow(f"SELECT {what} FROM messages WHERE chat_id = $1 AND msg_id = $2", chat, mid)


async def file(chat: int, mid: int) -> Path:
    return Path(cfg.media_dir) / (await row(chat, mid, "media_path"))["media_path"]


async def value(key: str) -> str | None:
    return await DB.fetchval("SELECT value FROM state WHERE key = $1", key)


class Enough(BaseException):
    """Ends an endless loop from inside its sleep."""


@contextlib.contextmanager
def asleep(sleep):
    """Every pause of the collector is sleep(), also the one between two passes, which a change of the folders ends."""
    real = asyncio.sleep

    async def wait_for(what, sec):
        waiter = asyncio.ensure_future(what)
        await real(0)
        if waiter.done():
            return waiter.result()
        waiter.cancel()
        await sleep(sec)
        raise TimeoutError
    with patch.object(asyncio, "sleep", sleep), patch.object(asyncio, "wait_for", wait_for):
        yield


async def until_sleep(loop, times: int = 1) -> list[float]:
    """Run a loop of the collector up to its times-th long pause; returns the pauses. The short ones pass at once."""
    real, pauses = asyncio.sleep, []

    async def sleep(sec, *_):
        if sec >= 10:
            pauses.append(sec)
            if len(pauses) == times:
                raise Enough
        await real(0)
    with asleep(sleep):
        try:
            await loop
        except Enough:
            pass
    return pauses


# ---------- what works and has to stay so ----------
async def which_chats() -> None:
    """The folder and the rules decide; the chat with login codes is never saved, whatever they say."""
    tg, col = await fresh()
    tg.entities[777000] = T.User(id=777000, first_name="Telegram", access_hash=1)
    tg.dialogs = [OLENA, GROUP, TEAM, 777000]
    tg.chats = {c: [message(c, 5, "привіт")] for c in tg.dialogs}
    title = T.TextWithEntities("Робота", [])
    tg.filters = [T.DialogFilter(id=2, title=title, pinned_peers=[], include_peers=[peer(777000)], exclude_peers=[peer(GROUP)], groups=True)]
    cfg.folders = ["робота"]
    await DB.execute("INSERT INTO chat_rules (chat_id, mode) VALUES ($1, 'include'), (777000, 'include')", OLENA)
    await col.sync_dialogs()
    await col.resolve_saved()
    assert set(col.peers) == {OLENA, TEAM}, col.peers
    await DB.execute("INSERT INTO chat_rules (chat_id, mode) VALUES ($1, 'exclude')", TEAM)
    await col.resolve_saved()
    assert set(col.peers) == {OLENA}, col.peers
    # off and on again: read from the last days, not from the old watermark
    await DB.execute("UPDATE chats SET synced_msg_id = 5, backfill_done = true WHERE id = $1", TEAM)
    await DB.execute("DELETE FROM chat_rules WHERE chat_id = $1", TEAM)
    await col.resolve_saved()
    r = await DB.fetchrow("SELECT enabled, synced_msg_id, backfill_done FROM chats WHERE id = $1", TEAM)
    assert tuple(r) == (True, None, False), r


async def closed_chats() -> None:
    """A chat the owner closed to the agent is not saved, whatever the folder and the rules say, and what was saved of it
    can be deleted. Open again, it goes by its old rule."""
    tg, col = await fresh(OLENA)
    title = T.TextWithEntities("Робота", [])
    tg.filters = [T.DialogFilter(id=2, title=title, pinned_peers=[], include_peers=[peer(TEAM)], exclude_peers=[])]
    cfg.folders = ["робота"]
    tg.dialogs = [OLENA, TEAM, OTHER]
    tg.chats = {c: [message(c, 5, "привіт")] for c in tg.dialogs}
    await col.sync_dialogs()
    await col.resolve_saved()
    assert set(col.peers) == {OLENA, TEAM}, col.peers
    await DB.execute("INSERT INTO messages (chat_id, msg_id, date) VALUES ($1, 5, now()), ($2, 5, now())", OLENA, TEAM)
    await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1), ($2)", OLENA, TEAM)
    await DB.execute("INSERT INTO purge_requests (chat_id) VALUES ($1)", OLENA)
    await col.let_go()   # Telegram is away: closing works all the same
    assert await DB.fetchval("SELECT count(*) FROM chats WHERE enabled") == 0
    assert [r[0] for r in await DB.fetch("SELECT chat_id FROM messages")] == [TEAM]
    await DB.execute("UPDATE chats SET enabled = true")
    del col.all_peers[OLENA]   # she has a rule
    await col.resolve_saved()
    assert not col.peers and await DB.fetchval("SELECT count(*) FROM chats WHERE enabled") == 0, col.peers
    assert "rules" not in col.problems, col.problems   # closed is not lost
    await col.sync_dialogs()
    await DB.execute("DELETE FROM closed_chats")
    await col.resolve_saved()
    assert set(col.peers) == {OLENA, TEAM}, col.peers


async def closed_group_grew() -> None:
    """A closed group that becomes a supergroup under another id stays closed, and the owner is told."""
    tg, col = await fresh()
    tg.dialogs, tg.chats = [GROUP], {GROUP: [message(GROUP, 1, "до")], TEAM: [message(TEAM, 1, "після")]}
    title = T.TextWithEntities("Усі", [])
    tg.filters = [T.DialogFilter(id=2, title=title, pinned_peers=[], include_peers=[], exclude_peers=[], groups=True)]
    cfg.folders = ["Усі"]
    await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", GROUP)
    old = tg.entities[GROUP]
    await col.sync_dialogs()
    # from the moment it grows, not from the next look at the dialogs: until then the new id is one nobody has heard of
    grew = T.UpdateNewMessage(T.MessageService(id=2, peer_id=T.PeerChat(900), date=NOW, action=T.MessageActionChatMigrateTo(500)), 1, 1)
    for update in (T.UpdateNewMessage(message(GROUP, 1, "до"), 1, 1), grew):
        assert await col.closed() == SERVICE_CHATS | {GROUP}
        for handler in [h for h, b in tg.list_event_handlers() if isinstance(b, events.Raw) and b.filter(update)]:
            await handler(update)
    assert await col.closed() == SERVICE_CHATS | {GROUP, TEAM} and col.dialogs_at < NOW - timedelta(days=1), col.dialogs_at
    old.deactivated, old.migrated_to = True, T.InputChannel(500, 1)
    tg.dialogs = [GROUP, TEAM]
    await col.sync_dialogs()
    await col.resolve_saved()
    assert not col.peers and {r[0] for r in await DB.fetch("SELECT chat_id FROM closed_chats")} == {GROUP, TEAM}, col.peers
    said = await DB.fetch("SELECT text FROM audit WHERE sent_at IS NULL")
    assert len(said) == 1 and "Група" in said[0][0] and "закрит" in said[0][0], said
    # opened by the owner (the panel does it with both), it is his from now on
    await DB.execute("DELETE FROM closed_chats")
    await col.sync_dialogs()
    await col.resolve_saved()
    assert set(col.peers) == {GROUP, TEAM} and not await DB.fetchval("SELECT count(*) FROM closed_chats"), col.peers
    # the supergroup closed before it was known what it grew from: the old group has the same title and all that was before
    await DB.execute("DELETE FROM state WHERE key LIKE 'migrated:%'")
    await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", TEAM)
    await col.sync_dialogs()
    assert {tuple(r) for r in await DB.fetch("SELECT chat_id, title FROM closed_chats")} == {(GROUP, "Група"), (TEAM, "")}


async def reading() -> None:
    """History in batches down to the border, then only what is new, each message once."""
    tg, col = await fresh(TEAM)
    tg.chats[TEAM] = [message(TEAM, i, f"м{i}", days=200 if i <= 100 else 0, mentioned=i == 950) for i in range(50, 951)]
    n = 0
    for _ in range(6):
        n += await col.catch_up(TEAM, peer(TEAM))
    r = await DB.fetchrow("SELECT count(*) AS n, min(msg_id) AS lo, max(msg_id) AS hi FROM messages")
    chat = await DB.fetchrow("SELECT synced_msg_id, backfill_done FROM chats WHERE id = $1", TEAM)
    assert tuple(r) == (850, 101, 950) and n == 850 and tuple(chat) == (950, True), (r, n, chat)
    assert tg.asked.count("messages.GetHistoryRequest") < 25, tg.asked
    tg.chats[TEAM] += [message(TEAM, 951, "нове"), message(TEAM, 952, "ще")]
    assert await col.catch_up(TEAM, peer(TEAM)) == 2 and await col.catch_up(TEAM, peer(TEAM)) == 0
    assert await DB.fetchval("SELECT synced_msg_id FROM chats WHERE id = $1", TEAM) == 952
    assert (await row(TEAM, 952))["text"] == "ще" and (await row(TEAM, 950))["mentioned"]
    # a chat younger than the border is read to its first message, an empty one is not asked again and again
    for chat, history in ((OLENA, [message(OLENA, i, "м") for i in range(1, 4)]), (GROUP, [])):
        tg, col = await fresh(chat)
        tg.chats[chat] = history
        assert await col.catch_up(chat, peer(chat)) == len(history)
        assert await DB.fetchval("SELECT backfill_done FROM chats"), chat


async def quiet_chats() -> None:
    """Which chats have something new is asked of all of them at once, and only those are read: one request a chat was more
    than Telegram allows, and it made the agent wait."""
    tg, col = await fresh(TEAM, OLENA, GROUP)
    quiet = range(-1000000001150, -1000000001000)
    for c in quiet:
        tg.entities[c] = T.Channel(id=utils.resolve_id(c)[0], title="Тихий", photo=T.ChatPhotoEmpty(), access_hash=1, megagroup=True, date=NOW)
        tg.dialogs.append(c)
        tg.chats[c] = [message(c, 1, "давнє")]
    await DB.executemany("INSERT INTO chat_rules (chat_id, mode) VALUES ($1, 'include')", [(c,) for c in quiet])
    tg.chats |= {TEAM: [message(TEAM, i, "м") for i in range(1, 6)], OLENA: [message(OLENA, i, "м") for i in range(1, 6)]}
    await until_sleep(col.poll_loop())
    assert len(col.peers) == 153 and await DB.fetchval("SELECT count(*) FROM messages") == 160, len(col.peers)

    async def asked() -> tuple[int, int]:
        """By one pass: about many chats at once, and for the history of one."""
        tg.asked.clear()
        assert await col.poll_chats(), col.problems
        return tuple(tg.asked.count(f"messages.{name}Request") for name in ("GetPeerDialogs", "GetHistory"))
    assert await asked() == (2, 0), tg.asked
    tg.chats[TEAM].append(message(TEAM, 6, "нове"))
    assert await asked() == (2, 1) and (await row(TEAM, 6))["text"] == "нове", tg.asked
    # the last one is an event of the chat, which is not stored; then the last ones are deleted, and the number goes back
    tg.chats[TEAM].append(T.MessageService(id=7, peer_id=utils.get_peer(TEAM), date=NOW, action=T.MessageActionPinMessage()))
    assert [await asked(), await asked()] == [(2, 1), (2, 0)], tg.asked
    del tg.chats[TEAM][4:]
    assert await asked() == (2, 0), tg.asked
    tg.chats[TEAM] += [message(TEAM, i, "після") for i in range(8, 258)]
    assert await asked() == (2, 3) and await DB.fetchval("SELECT count(*) FROM messages WHERE text = 'після'") == 250, tg.asked
    # what Telegram speaks of but does not give yet is looked for until it comes; one that comes after the question is not lost
    tg.chats[TEAM].append(message(TEAM, 300, "запізніле"))
    tg._of = lambda p: [m for m in Telegram._of(tg, p) if m.id != 300]
    assert [await asked(), await asked()] == [(2, 1), (2, 1)] and await row(TEAM, 300) is None, tg.asked
    del tg._of
    tg.fail = lambda name, r: tg.chats[TEAM].append(message(TEAM, 301, "слідом")) if name == "messages.GetHistoryRequest" else None
    assert await asked() == (2, 1) and (await row(TEAM, 300))["text"] == "запізніле", tg.asked
    tg.fail = lambda name, r: None
    assert await asked() == (2, 1) and (await row(TEAM, 301))["text"] == "слідом" and await asked() == (2, 0), tg.asked
    # a history that is not read to its end goes on without new messages
    await DB.execute("UPDATE chats SET backfill_done = false, backfill_low = 4 WHERE id = $1", OLENA)
    assert [await asked(), await asked()] == [(2, 1), (2, 0)], tg.asked
    # one that cannot be read: its hundred is read one by one, and from then on it is asked for alone until it can be read
    tg.fail = lambda name, r: errors.ChannelPrivateError(r) if getattr(r, "peer", None) == peer(TEAM) else None
    assert await asked() in ((2, 100), (2, 53)) and list(col.failing) == [TEAM] and not col.failing_again, (tg.asked, col.failing)
    assert await asked() == (2, 1) and col.failing_again == {TEAM}, (tg.asked, col.failing_again)
    tg.fail = lambda name, r: None
    assert [await asked(), await asked()] == [(2, 1), (2, 0)] and not col.failing, (tg.asked, col.failing)
    # the account was put out of a chat, and Telegram says so without refusing
    tg.entities[TEAM] = T.ChannelForbidden(id=500, access_hash=1, title="Команда", megagroup=True)
    tg.fail = lambda name, r: errors.ChannelPrivateError(r) if name == "messages.GetHistoryRequest" else None
    assert await asked() == (2, 1) and list(col.failing) == [TEAM], (tg.asked, col.failing)


async def told_to_wait() -> None:
    """The client itself, past which no request goes: the collector keeps below what Telegram allows, the agent is not held up
    by it and is told of a long wait at once, and every wait is in the log."""
    peers, now, slept, errs = T.InputPeerUser(OLENA, 1), [1000.0], [], []
    tg = collect.make_client(api_id=1, api_hash="x")
    clock = SimpleNamespace(time=lambda: now[0], monotonic=lambda: now[0])

    async def sleep(sec, *_):
        slept.append(sec)
        now[0] += sec

    class Sender:
        def send(self, request, ordered=False):
            done = asyncio.get_running_loop().create_future()
            done.set_exception(errs.pop()) if errs else done.set_result(T.messages.Messages([], [], [], []))
            return done
    tg._sender = Sender()
    history = lambda: tg(GetHistoryRequest(peers, 0, None, 0, 1, 0, 0, 0))   # noqa: E731
    said, level, disabled = [], logging.getLogger("telethon.client.users").level, logging.root.manager.disable
    listener = logging.Handler()
    listener.emit = lambda record: said.append(record.getMessage())
    with patch.object(asyncio, "sleep", sleep), patch.object(collect, "time", clock), patch("telethon.client.users.time", clock):
        at = []
        for _ in range(100):
            await history()
            at.append(now[0])
        assert max(sum(t <= x < t + 30 for x in at) for t in at) <= 40 and max(slept) <= 1, (at, slept)
        slept.clear()
        common.setup_logging()
        logging.disable(logging.NOTSET)
        logging.getLogger("telethon.client.users").addHandler(listener)
        try:
            token = collect.for_agent.set(True)
            for _ in range(100):
                await history()
            assert not slept, slept
            errs.append(errors.FloodWaitError(None, 15))
            await history()
            assert slept == [15], slept
            errs.append(errors.FloodWaitError(None, 28))
            for seconds in (28, 28):   # the second time Telethon answers without asking
                try:
                    await history()
                    raise AssertionError("waited")
                except errors.FloodWaitError as e:
                    assert e.seconds == seconds and slept == [15], (e.seconds, slept)
            collect.for_agent.reset(token)
            await history()   # the collector has time
            assert slept[:2] == [15, 28], slept
        finally:
            logging.getLogger("telethon.client.users").removeHandler(listener)
            logging.getLogger("telethon.client.users").setLevel(level)
            logging.disable(disabled)
    assert [("15s" in x or "28s" in x, "GetHistoryRequest" in x) for x in said] == [(True, True)] * 2, said


async def edits() -> None:
    tg, col = await fresh(TEAM)
    tg.chats[TEAM] = [message(TEAM, 1, "ціна 100", mentioned=True)]
    await col.catch_up(TEAM, peer(TEAM))
    await tg.edit(message(TEAM, 1, "ціна 200", edited=NOW))
    await tg.edit(message(TEAM, 1, "ціна 150", edited=NOW - timedelta(hours=1)))   # came late: an older edit
    assert tuple(await row(TEAM, 1, "text, mentioned")) == ("ціна 200", True)
    await col.save(TEAM, message(TEAM, 1, "ціна 100"))   # a copy fetched before the edit and stored after it
    assert (await row(TEAM, 1))["text"] == "ціна 200"
    tg.chats[OLENA] = [message(OLENA, 7, "не зберігати")]
    await tg.edit(message(OLENA, 7, "чат не зберігається", edited=NOW))
    assert await row(OLENA, 7) is None


async def files() -> None:
    """Downloaded newest first, replaced by an edit, left alone when too big; a deletion takes the words and the file."""
    tg, col = await fresh(TEAM)
    tg.chats[TEAM] = [message(TEAM, 1, "прайс", media=doc(5)), message(TEAM, 2, media=doc(51 * 1024 ** 2))]
    await col.catch_up(TEAM, peer(TEAM))
    # until it is here only the label has its name: search_files counts by it what is still to come
    assert tuple(await row(TEAM, 1, "media_status, media, media_name")) == ("pending", "файл: ціни.csv", None)
    await until_sleep(col.media_loop())
    path = await file(TEAM, 1)
    assert path.read_bytes() == b"xxxxx"
    assert tuple(await row(TEAM, 1, "media_status, media_size, media_name")) == ("stored", 5, "ціни.csv")
    assert (await row(TEAM, 2))["media_status"] == "too_big"
    await tg.edit(message(TEAM, 1, "прайс", media=doc(7), edited=NOW))
    assert not path.exists() and (await row(TEAM, 1))["media_status"] == "pending"
    await until_sleep(col.media_loop())
    path = await file(TEAM, 1)
    assert path.stat().st_size == 7 and (await row(TEAM, 1))["media_status"] == "stored"
    await tg.delete(TEAM, 1)
    assert tuple(await row(TEAM, 1, "deleted, text, media")) == (True, "", None) and not path.exists()


async def progress() -> None:
    """A failure in the middle of many new messages: the next pass goes on from there."""
    tg, col = await fresh(TEAM)
    tg.chats[TEAM] = [message(TEAM, i, "м") for i in range(1, 1001)]
    await DB.execute("UPDATE chats SET synced_msg_id = 100, backfill_done = true")
    marks = []
    for _ in range(3):
        left = iter(range(5))   # requests until Telegram has had enough
        tg.fail = lambda name, r: None if next(left, None) is not None else errors.FloodWaitError(r, 300)
        try:
            await until_sleep(col.catch_up(TEAM, peer(TEAM)))
        except errors.FloodWaitError:
            pass
        marks.append(await DB.fetchval("SELECT synced_msg_id FROM chats"))
    assert marks == [600, 1000, 1000] and await DB.fetchval("SELECT count(*) FROM messages") == 900, marks


async def deeper() -> None:
    """BACKFILL_DAYS raised: read on from where the unbroken part ends, whatever old message was saved on its own."""
    tg, col = await fresh(TEAM)
    tg.chats[TEAM] = [message(TEAM, i, "м", days=300 - i) for i in range(1, 300)]
    await col.catch_up(TEAM, peer(TEAM))
    await tg.edit(message(TEAM, 5, "закріплене", days=295, edited=NOW))
    assert await DB.fetchval("SELECT count(*) FROM messages") in (90, 91)
    await collect.extend_backfill(DB)
    cfg.backfill_days = 365
    await collect.extend_backfill(DB)
    await col.catch_up(TEAM, peer(TEAM))
    assert await DB.fetchval("SELECT count(*) FROM messages") == 299, await DB.fetchval("SELECT count(*) FROM messages")


async def deletions() -> None:
    """Private chats and basic groups do not say which chat a deletion is from, and clearing a chat only for oneself
    looks the same: such messages are hidden, the words and the file stay until their time."""
    tg, col = await fresh(TEAM, OLENA, GROUP, ME)
    tg.chats = {TEAM: [message(TEAM, 50, "той самий номер")], OLENA: [message(OLENA, 50, "передумала", media=doc(4)), message(OLENA, 52, "далі")],
                GROUP: [message(GROUP, 51, "у групі")], ME: [message(ME, 53, "собі")]}
    for chat in tg.chats:
        await col.catch_up(chat, peer(chat))
    await until_sleep(col.media_loop())
    await DB.execute("INSERT INTO items (chat_id, msg_id, kind, text) VALUES ($1, 50, 'task', 'справа')", OLENA)
    await tg.delete(OLENA, 50)
    await tg.delete(GROUP, 51)
    await tg.delete(ME, 53)
    for chat, mid, text in ((OLENA, 50, "передумала"), (GROUP, 51, "у групі"), (ME, 53, "собі")):
        assert tuple(await row(chat, mid, "deleted, text")) == (True, text), chat
    assert (await file(OLENA, 50)).exists()
    assert not (await row(OLENA, 52))["deleted"] and tuple(await row(TEAM, 50, "deleted, text")) == (False, "той самий номер")


async def deletion_takes_all() -> None:
    """In a supergroup the words go for good, and so do those of the links and of the quote and the names of who reacted."""
    tg, col = await fresh(TEAM)
    tg.chats = {TEAM: [message(TEAM, 1, "тут", entities=[T.MessageEntityTextUrl(0, 3, "https://example.com/secret")],
                               reply_to=T.MessageReplyHeader(reply_to_msg_id=9, quote_text="чужі слова"),
                               reactions=T.MessageReactions([T.ReactionCount(T.ReactionEmoji("\U0001f44d"), 1)]))]}
    await col.catch_up(TEAM, peer(TEAM))
    await DB.execute("UPDATE messages SET media_name = 'звільнення.docx'")
    kept = await row(TEAM, 1, "text, links, quote, reactions, media_name")
    assert all(kept), dict(kept)
    await tg.delete(TEAM, 1)
    assert tuple(await row(TEAM, 1, "deleted, text, links, quote, reactions, media_name")) == (True, "", "", None, None, None)


async def new_before_old() -> None:
    """A pass brings the new messages of every chat first, and only then reads the history of those that still need it."""
    tg, col = await fresh(TEAM, OTHER, OLENA)
    tg.chats = {c: [message(c, i, f"т{i}") for i in range(1, 11)] for c in (TEAM, OTHER, OLENA)}
    await col.poll_chats()
    assert await DB.fetchval("SELECT count(*) FROM messages") == 30 and not await DB.fetchval("SELECT count(*) FROM chats WHERE NOT backfill_done")

    async def unread(n: int) -> None:
        for c in tg.chats:
            tg.chats[c].append(message(c, n, f"т{n}"))
        await DB.execute("UPDATE chats SET backfill_done = false, backfill_low = synced_msg_id + 1")
        asked.clear()
    asked, broken = [], []

    def note(name, r):
        if name == "messages.GetHistoryRequest":
            asked.append((utils.get_peer_id(r.peer), "new" if r.add_offset < 0 else "old"))
            if asked[-1] in broken:
                return broken[1]
    tg.fail = note
    await unread(11)
    assert await col.poll_chats()
    assert [kind for _, kind in asked] == ["new"] * 3 + ["old"] * 3, asked
    # the light edition puts the old ones off until it has caught up
    await unread(12)
    col.may_look_back = False
    assert await col.poll_chats() and [kind for _, kind in asked] == ["new"] * 3, asked
    col.may_look_back = True
    # history that cannot be read costs nobody the new messages, and the owner hears of it as of any chat
    broken[:] = [(TEAM, "old"), RuntimeError("нова помилка")]
    for n in (13, 14):
        await unread(n)
        assert await col.poll_chats() and {c for c, kind in asked if kind == "old"} == {TEAM, OTHER, OLENA}, asked
    assert set(col.failing) == col.failing_again == {TEAM} and await DB.fetchval("SELECT count(*) FROM messages WHERE msg_id IN (13, 14)") == 6
    # Telegram asks to wait with the history: the new ones have been read, and nothing says that they are not
    broken[:] = [(TEAM, "old"), errors.FloodWaitError(None, 300)]
    await unread(15)
    assert await col.poll_chats() and asked[-1] == (TEAM, "old") and not col.problems.get("wait"), (asked, col.problems)
    assert await DB.fetchval("SELECT count(*) FROM messages WHERE msg_id = 15") == 3


async def history_in_turns() -> None:
    """The past of many chats takes hours. It gives way to the new messages every POLL_SEC, and to what the owner has changed
    at once; a chat with nothing yet is first, so that all of them grow back evenly."""
    tg, col = await fresh(TEAM, OTHER, OLENA)
    tg.chats = {c: [message(c, i, f"т{i}", days=(1000 - i) / 100) for i in range(1, 1001)] for c in (TEAM, OTHER, OLENA)}

    async def got() -> list[int]:
        return sorted(r["n"] for r in await DB.fetch("SELECT (SELECT count(*) FROM messages m WHERE m.chat_id = c.id) AS n FROM chats c"))
    clock = [0.0]
    with patch.object(collect, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + clock[0])):   # the loop has a clock of its own
        async def slow(chat_id, _peer, was=col.read_back):
            clock[0] += cfg.poll_sec + 1
            return await was(chat_id, _peer)
        with patch.object(col, "read_back", slow):
            for n in ([0, 0, 400], [0, 400, 400], [400, 400, 400], [400, 400, 800]):
                assert await col.poll_chats() and await got() == n, (n, await got())
    # the next pass comes at once after such a one, and after the usual pause when there was nothing old to read
    slept = []

    async def pause(sec):
        slept.append(sec)
        raise Enough
    for spent in (0, 50, 500):
        async def poll_chats(spent=spent):
            col.looked_back = spent
            return True
        with patch.object(col, "poll_chats", poll_chats), patch.object(col, "pause", pause):
            await until_sleep(col.poll_loop())
    assert slept == [cfg.poll_sec, cfg.poll_sec - 50, 1], slept
    # the owner has changed something: seconds, not minutes
    before = sum(await got())
    await DB.execute("SELECT request_rules_refresh()")
    assert await col.poll_chats() and sum(await got()) == before, await got()


async def deletions_in_the_digest() -> None:
    """Hidden from its model too: neither the source of an open item nor a message answered."""
    await deletions()
    await DB.execute("UPDATE messages SET reply_to = 50 WHERE msg_id = 52")
    open_items = await DB.fetch("SELECT * FROM items")
    sent = (await digest.build_input(DB, NOW - timedelta(days=1), NOW + timedelta(days=1), {"id": ME, "name": "Я"}, open_items))[0]
    assert "далі" in sent and "передумала" not in sent, sent


async def deleted_while_off() -> None:
    """A folder "without the muted ones": the owner mutes its chats for a while, and what is deleted meanwhile is not shown
    again when they come back."""
    tg, col = await fresh()
    tg.dialogs, tg.chats = [TEAM, OLENA], {TEAM: [message(TEAM, i, f"т{i}", media=doc(4) if i == 3 else None) for i in range(1, 6)],
                                           OLENA: [message(OLENA, i, f"о{i}") for i in range(11, 16)]}
    tg.filters = [T.DialogFilter(id=2, title=T.TextWithEntities("Робота", []), pinned_peers=[], include_peers=[], exclude_peers=[],
                                 groups=True, contacts=True, non_contacts=True, exclude_muted=True)]
    await DB.execute("INSERT INTO settings (key, value) VALUES ('folders', '[\"Робота\"]')")

    async def passes(muted: bool) -> set[int]:
        tg.mute = NOW + timedelta(hours=8) if muted else None
        await DB.execute("SELECT request_rules_refresh()")
        await until_sleep(col.poll_loop(), 2)
        await until_sleep(col.media_loop())
        return set(col.peers)
    assert await passes(False) == {TEAM, OLENA} and (await file(TEAM, 3)).exists()
    assert await passes(True) == set()
    await tg.delete(TEAM, 3)
    await tg.delete(OLENA, 13)
    await tg.edit(message(TEAM, 4, "т4, нове", edited=NOW))
    assert await passes(False) == {TEAM, OLENA}
    assert tuple(await row(TEAM, 3, "deleted, text")) == (True, "") and not list(Path(cfg.media_dir).rglob("*.csv"))
    assert await hidden(TEAM) == [(3, "")] and await hidden(OLENA) == [(13, "о13")], (await hidden(TEAM), await hidden(OLENA))
    assert (await row(TEAM, 4))["text"] == "т4, нове"


async def deleted_while_reading() -> None:
    """A deletion comes when the message has already come from Telegram and is not stored yet."""
    tg, col = await fresh(TEAM, OLENA)
    tg.chats = {TEAM: [message(TEAM, 1, "а")], OLENA: [message(OLENA, 11, "а")]}
    await col.poll_chats()
    save = col.save

    async def slow(chat_id, msg):
        await save(chat_id, msg)
        if msg.id % 10 == 2:
            await tg.delete(chat_id, msg.id + 1)
    for chat, first, left in ((TEAM, 2, ""), (OLENA, 12, "друге")):
        tg.chats[chat] += [message(chat, first + i, text) for i, text in enumerate(("перше", "друге", "третє"))]
        with patch.object(col, "save", slow):
            await col.poll_chats()
        assert [tuple(r) for r in await DB.fetch("SELECT text, deleted FROM messages WHERE chat_id = $1 AND msg_id >= $2 ORDER BY msg_id",
                                                 chat, first)] == [("перше", False), (left, True), ("третє", False)], chat
    # the same number in a supergroup is another message
    tg.chats[TEAM].append(message(TEAM, 13, "інше"))
    await col.poll_chats()
    assert not (await row(TEAM, 13))["deleted"]


async def edited_and_deleted() -> None:
    """Both in one batch, as a bot does it or after a lost connection: Telethon starts their handlers together, and the
    deletion must not be overtaken by the edit before it."""
    tg, col = await fresh(TEAM, OLENA)
    tg._loop, alive = asyncio.get_running_loop(), True
    tg._mb_entity_cache.set_self_user(ME, False, 1)
    tg.is_connected = lambda: alive
    entities = list(tg.entities.values())
    people = [e for e in entities if isinstance(e, T.User)]
    updates = asyncio.create_task(tg._update_loop())
    for chat, left in ((TEAM, ""), (OLENA, "пароль 123")):
        for i in range(1, 16):
            tg.chats[chat] = [message(chat, i, "обробляю")]
            await col.catch_up(chat, peer(chat))
            edited = message(chat, i, "пароль 123", edited=NOW)
            both = ([T.UpdateEditChannelMessage(edited, 9 + 2 * i, 1), T.UpdateDeleteChannelMessages(500, [i], 10 + 2 * i, 1)] if chat == TEAM
                    else [T.UpdateEditMessage(edited, 9 + 2 * i, 1), T.UpdateDeleteMessages([i], 10 + 2 * i, 1)])
            tg.chats[chat] = []
            tg._updates_queue.put_nowait(T.Updates(both, people, [e for e in entities if e not in people], NOW, 0))
            while not tg._event_handler_tasks:
                await asyncio.sleep(0)
            while tg._event_handler_tasks:
                await col.catch_up(chat, peer(chat))   # a pass over the chats goes on meanwhile
            assert tuple(await row(chat, i, "deleted, text")) == (True, left), (chat, i, await row(chat, i, "deleted, text"))
    alive = False
    updates.cancel()
    await asyncio.wait([updates])


async def heartbeat() -> None:
    """At least once a minute, whatever pause the owner has set and however much there is to read."""
    tg, col = await fresh(TEAM)
    await DB.execute("INSERT INTO settings (key, value) VALUES ('poll_sec', '900')")
    pauses, ages = [], []

    async def sleep(sec, *_):
        if sec >= 10:
            pauses.append(sec)
            ages.append(await DB.fetchval("SELECT value FROM state WHERE key = 'heartbeat' AND updated_at > now() - interval '1 minute'"))
            await DB.execute("UPDATE state SET updated_at = updated_at - make_interval(secs => $1) WHERE key = 'heartbeat'", sec)
            if len(pauses) == 20:
                raise Enough
    with asleep(sleep):
        try:
            await col.poll_loop()
        except Enough:
            pass
    assert max(pauses) <= 60 and all(ages) and tg.asked.count("messages.GetDialogsRequest") == 1, (pauses, ages)
    assert tg.asked.count("messages.GetPeerDialogsRequest") == 2, tg.asked   # two passes in 20 minutes
    assert not col.to_reread   # a long pause is no silence
    beats = []
    with patch.object(col, "beat", lambda: beats.append(1) or asyncio.sleep(0)):
        tg.chats[TEAM] = [message(TEAM, i, "м") for i in range(1, 1001)]
        await DB.execute("UPDATE chats SET synced_msg_id = 1, backfill_done = true")
        await until_sleep(col.catch_up(TEAM, peer(TEAM)))
    assert len(beats) >= 9, beats
    # Telethon gives up on a chat after 12 seconds of failures inside Telegram: every one of them fails, the collector lives
    tg, col = await fresh(TEAM, OLENA, GROUP, OTHER)
    await until_sleep(col.poll_loop())
    ages.clear()

    async def slow(*a, **kw):
        ages.append(await DB.fetchval("SELECT extract(epoch FROM now() - updated_at) FROM state WHERE key = 'heartbeat'"))
        await DB.execute("UPDATE state SET updated_at = updated_at - interval '4 minutes' WHERE key = 'heartbeat'")
        raise ValueError("Request was unsuccessful 6 time(s)")
    with patch.object(col, "read_new", slow):
        await until_sleep(col.poll_loop())
    assert len(ages) == 4 and max(ages) < 60 and len(col.failing) == 4 and not col.to_reread, (ages, col.to_reread)


async def hidden(chat: int) -> list[tuple]:
    return [tuple(r) for r in await DB.fetch("SELECT msg_id, text FROM messages WHERE chat_id = $1 AND deleted ORDER BY 1", chat)]


async def absent(tg: Telegram, ago: timedelta = timedelta(hours=3)) -> collect.Collector:
    """Nobody has listened for so long, and a new process of the collector starts."""
    await DB.execute("UPDATE state SET updated_at = now() - $1::interval WHERE key = 'heartbeat'", ago)
    return collect.Collector(DB, tg, ME)


async def silence() -> None:
    """Edits and deletions come only as they happen: after a time when nobody listened the last messages are read again."""
    tg, col = await fresh(TEAM, OLENA)
    tg.chats = {TEAM: [message(TEAM, i, f"ціна {i}", media=doc(4) if i == 3 else None) for i in range(1, 7)],
                OLENA: [message(OLENA, i, f"особисте {i}") for i in (10, 11, 12)]}
    await until_sleep(col.poll_loop())
    await until_sleep(col.media_loop())

    async def away(ago: timedelta) -> None:
        """The collector stands still; meanwhile messages change."""
        await tg.edit(message(TEAM, 2, "ціна 200", edited=NOW), seen=False)
        await tg.delete(TEAM, 3, 6, seen=False)
        await tg.delete(OLENA, 11, seen=False)
        nonlocal col
        col = await absent(tg, ago)
        tg.asked.clear()
        await until_sleep(col.poll_loop(), 2)
    before = tg.asked.count("messages.GetHistoryRequest")
    await away(timedelta(minutes=3))   # a restart, a deployment: nothing is read twice
    assert (await row(TEAM, 2))["text"] == "ціна 2" and before
    usual = tg.asked.count("messages.GetHistoryRequest")
    tg.chats[TEAM] = [message(TEAM, i, f"ціна {i}") for i in range(1, 7)]
    tg.chats[OLENA] = [message(OLENA, i, f"особисте {i}") for i in (10, 11, 12)]
    await away(timedelta(hours=3))
    assert tg.asked.count("messages.GetHistoryRequest") == usual + 2   # one more for each chat, once
    assert (await row(TEAM, 2))["text"] == "ціна 200"
    assert tuple(await row(TEAM, 3, "deleted, text")) == (True, "") and not list(Path(cfg.media_dir).rglob("*.csv"))
    assert tuple(await row(OLENA, 11, "deleted, text")) == (True, "особисте 11")
    assert [(await row(TEAM, i))["deleted"] for i in (1, 2, 4, 5, 6)] == [False, False, False, False, True]
    # a page may leave out a message that is still there
    page = tg._of(peer(TEAM))
    tg.fail = lambda name, r: setattr(tg, "_of", lambda p: page if name.startswith("channels") else
                                      [m for m in Telegram._of(tg, p) if m.id != 4])
    await away(timedelta(hours=3))
    assert not (await row(TEAM, 4))["deleted"]


async def silence_cut_short() -> None:
    """The process ends before all the chats are read again: the next one reads the rest, however soon it starts."""
    tg, col = await fresh(TEAM, OLENA, GROUP)
    gone = {TEAM: 3, OLENA: 12, GROUP: 22}
    tg.chats = {c: [message(c, i, "м") for i in range(mid - 2, mid + 3)] for c, mid in gone.items()}
    await until_sleep(col.poll_loop())
    for c, mid in gone.items():
        await tg.delete(c, mid, seen=False)

    async def deleted() -> list[bool]:
        return [(await row(c, mid))["deleted"] for c, mid in gone.items()]
    col = await absent(tg)
    tg.fail = lambda name, r: errors.AuthKeyUnregisteredError(r) if name == "messages.GetDialogFiltersRequest" else None
    try:
        await until_sleep(col.poll_loop())   # over before the first chat
    except errors.AuthKeyUnregisteredError:
        pass
    read = set()

    def killed(name, r):
        if name == "messages.GetHistoryRequest":
            read.add(peer_key(r.peer))
        return Enough() if len(read) == 2 else None
    tg.fail = killed
    await until_sleep(collect.Collector(DB, tg, ME).poll_loop())   # over at the second one
    assert sorted(await deleted()) == [False, False, True], await deleted()
    tg.fail = lambda name, r: None
    requests = []
    for _ in range(2):
        tg.asked.clear()
        await until_sleep(collect.Collector(DB, tg, ME).poll_loop())
        requests.append(tg.asked.count("messages.GetHistoryRequest"))
    assert await deleted() == [True] * 3, await deleted()
    assert requests[0] == requests[1] + 2, requests   # only the two that were left, and only once


async def silence_short_chat() -> None:
    """A chat read to its beginning: the first messages may be the deleted ones. They are only hidden, in a supergroup too:
    he may have cleared the history for himself. What Telegram does not show for another reason stays."""
    tg, col = await fresh(TEAM, OTHER, OLENA, GROUP)
    tg.chats = {TEAM: [message(TEAM, i, "м", days=1, media=doc(4)) for i in range(5, 11)],
                OTHER: [message(OTHER, i, "м", days=9) for i in range(1, 6)],
                OLENA: [message(OLENA, i, "м") for i in range(20, 26)], GROUP: [message(GROUP, i, "м") for i in range(30, 36)]}
    await until_sleep(col.poll_loop())
    await until_sleep(col.media_loop())
    await col.save(TEAM, message(TEAM, 1, "давнє", days=100))   # deeper than chats are read
    await tg.delete(TEAM, 5, 6, seen=False)
    await tg.delete(OLENA, 20, seen=False)
    tg.chats[GROUP] = []   # nothing at all: no access looks the same
    # he left and joined again: what was before is hidden from him
    tg.entities[OTHER].date, tg.chats[OTHER] = NOW - timedelta(days=2), [message(OTHER, i, "м", days=1) for i in range(8, 11)]
    await until_sleep(col.poll_loop())
    await tg.delete(OTHER, 8, seen=False)
    await until_sleep((await absent(tg)).poll_loop(), 2)
    assert await hidden(TEAM) == [(5, "м"), (6, "м")] and await hidden(OLENA) == [(20, "м")], (await hidden(TEAM), await hidden(OLENA))
    assert len(list(Path(cfg.media_dir).rglob("*.csv"))) == 6   # the files of the hidden ones are there as well
    assert await hidden(GROUP) == [] and await hidden(OTHER) == [(8, "м")], (await hidden(GROUP), await hidden(OTHER))


async def silence_all_gone() -> None:
    """Not one of the messages known before the silence is left, but newer ones were read: there is access, so those are gone."""
    tg, col = await fresh(TEAM, OTHER, OLENA, GROUP)
    tg.chats = {c: [message(c, i + n, "старе", days=9) for i in range(1, 4)] for n, c in ((0, TEAM), (0, OTHER), (20, OLENA), (30, GROUP))}
    await until_sleep(col.poll_loop())
    tg.entities[OTHER].date = NOW - timedelta(days=2)   # he left and joined again: what was before is hidden from him
    for c, i in ((TEAM, 9), (OTHER, 9), (OLENA, 29)):
        tg.chats[c] = [message(c, i, "нове")]
    # an event of the chat is read as well, though not stored
    tg.chats[GROUP] = [T.MessageService(id=39, peer_id=utils.get_peer(GROUP), date=NOW, action=T.MessageActionPinMessage())]
    await until_sleep((await absent(tg)).poll_loop(), 2)
    assert await hidden(TEAM) == [(i, "старе") for i in (1, 2, 3)] and await hidden(OTHER) == [], (await hidden(TEAM), await hidden(OTHER))
    assert await hidden(OLENA) == [(i, "старе") for i in (21, 22, 23)], await hidden(OLENA)
    assert await hidden(GROUP) == [(i, "старе") for i in (31, 32, 33)], await hidden(GROUP)


async def silence_many_gone() -> None:
    """Hundreds of messages are gone: with a heartbeat between the requests, and what was found is kept when Telegram asks
    to wait in the middle."""
    tg, col = await fresh(OLENA)
    tg.chats[OLENA] = [message(OLENA, i, "м") for i in range(1001, 1006)]
    await DB.execute("INSERT INTO messages (chat_id, msg_id, date, text) SELECT $1, i, now() - interval '30 days', 'м' "
                     "FROM generate_series(1, 950) i", OLENA)
    await until_sleep(col.poll_loop())
    col = await absent(tg)
    asked = []   # requests by number since the last heartbeat

    async def beat():
        asked.append(0)
        return await collect.Collector.beat(col)

    def fail(name, r):
        if name == "messages.GetMessagesRequest":
            asked[-1] += 1
            return errors.FloodWaitError(r, 3000) if sum(asked) > 4 else None
    tg.fail = fail
    found = []
    with patch.object(col, "beat", beat):
        for _ in range(3):
            asked[:] = [0]
            await until_sleep(col.poll_loop())
            assert max(asked) == 1, asked
            found.append(len(await hidden(OLENA)))
    assert found == [400, 800, 950] and await value("reread") == "{}", (found, await value("reread"))


async def silence_meanwhile() -> None:
    """Another silence falls into the second look at a chat: what changed during it is looked for as well, and what is left
    of the first look is not dropped, though the chat has got more new messages than are read again."""
    for chat in (TEAM, OLENA):
        tg, col = await fresh(chat)
        tg.chats[chat] = [message(chat, i, f"ціна {i}", days=1) for i in range(1, 301)]
        await until_sleep(col.poll_loop(), 3)
        await tg.delete(chat, *range(100, 251), seen=False)
        tg.chats[chat] += [message(chat, i, f"ціна {i}") for i in range(301, 451)]
        col, answer, late = await absent(tg), tg.get_messages, []

        async def get_messages(*a, **kw):
            got = await answer(*a, **kw)
            if "ids" in kw and not late:   # a quarter of an hour for the first answer
                late.append(kw["ids"])
                await tg.edit(message(chat, 441, "ціна 200", edited=NOW), seen=False)
                await tg.delete(chat, 440, seen=False)
                await DB.execute("UPDATE state SET updated_at = now() - interval '15 minutes' WHERE key = 'heartbeat'")
            return got
        with patch.object(tg, "get_messages", get_messages):
            await until_sleep(col.poll_loop(), 3)
        assert len(late[0]) == 100, late   # there was more to ask for
        assert (await row(chat, 441))["text"] == "ціна 200", chat
        gone = [mid for mid, _ in await hidden(chat)]
        assert gone == [*range(100, 251), 440], (chat, gone)
        assert await value("reread") == "{}", await value("reread")


async def silence_busy_chat() -> None:
    """After a silence with more new messages than are read again, while Telegram lets nobody ask for messages by number:
    the new ones of every chat come at once, the old ones are looked through later, from where the silence began."""
    tg, col = await fresh(TEAM, OTHER, OLENA)
    for c in (TEAM, OTHER):
        tg.chats[c] = [message(c, i, f"ціна {i}", days=1) for i in range(1, 301)]
    tg.chats[OLENA] = [message(OLENA, 1000, "а")]
    await until_sleep(col.poll_loop())
    for c in (TEAM, OTHER):
        await tg.edit(message(c, 300, "ціна 200", days=1, edited=NOW), seen=False)
        await tg.delete(c, 298, seen=False)
        tg.chats[c] += [message(c, i, "нове") for i in range(301, 451)]
    tg.chats[OLENA].append(message(OLENA, 1001, "нове"))
    col = await absent(tg)
    tg.fail = lambda name, r: errors.FloodWaitError(r, 3000) if name == "channels.GetMessagesRequest" else None
    await until_sleep(col.poll_loop(), 3)
    assert [await row(c, i) is not None for c, i in ((TEAM, 450), (OTHER, 450), (OLENA, 1001))] == [True] * 3, col.problems
    assert await value("problems") == "[]" and not col.failing, (await value("problems"), col.failing)
    assert tg.asked.count("channels.GetMessagesRequest") == 3, tg.asked   # once a pass, not once a chat
    tg.fail = lambda name, r: None
    await until_sleep(col.poll_loop())
    for c in (TEAM, OTHER):
        assert (await row(c, 300))["text"] == "ціна 200" and (await row(c, 298))["deleted"], c
    assert tg.asked.count("channels.GetMessagesRequest") == 5, tg.asked   # one for each of the two: only what may be gone


async def grown_group() -> None:
    """A basic group becomes a supergroup with another id: the owner's rule goes over to it, once."""
    for mode in ("include", "exclude"):
        tg, col = await fresh()
        tg.dialogs, tg.chats = [GROUP], {GROUP: [message(GROUP, 1, "до")]}
        title = T.TextWithEntities("Усі", [])
        tg.filters = [T.DialogFilter(id=2, title=title, pinned_peers=[], include_peers=[], exclude_peers=[], groups=True)]
        cfg.folders = [] if mode == "include" else ["Усі"]
        await DB.execute("INSERT INTO chat_rules (chat_id, mode) VALUES ($1, $2)", GROUP, mode)

        async def synced() -> set[int]:
            await col.sync_dialogs()
            await col.resolve_saved()
            return set(col.peers)
        assert await synced() == ({GROUP} if mode == "include" else set())
        old = tg.entities[GROUP]
        old.deactivated, old.migrated_to = True, T.InputChannel(500, 1)
        tg.dialogs, tg.chats[TEAM] = [GROUP, TEAM], [message(TEAM, 1, "після")]
        assert await synced() == ({GROUP, TEAM} if mode == "include" else set()), (mode, col.peers)
        said = await DB.fetch("SELECT text FROM audit WHERE sent_at IS NULL")
        assert len(said) == 1 and "Група" in said[0][0] and str(TEAM) in said[0][0], said
        assert "не агент" in said[0][0], said   # the bot sends it among the changes the agent made
        # the rule of the new chat is the owner's from now on: taken off in the panel, it does not come back
        await DB.execute("DELETE FROM chat_rules WHERE chat_id = $1", TEAM)
        assert (TEAM in await synced()) == (mode == "exclude") and await DB.fetchval("SELECT count(*) FROM audit") == 1


async def grown_wakes() -> None:
    """A group that wakes connected apps goes on doing so as a supergroup, from the day it was chosen: also by what was written before the
    collector has looked. The dead one wakes nobody any more."""
    tg, col = await fresh(GROUP)
    since = NOW - timedelta(minutes=30)
    await DB.execute("INSERT INTO wake_chats (chat_id, title, at) VALUES ($1, 'Група', $2)", GROUP, since)
    try:
        await col.sync_dialogs()
        assert [tuple(r) for r in await DB.fetch("SELECT chat_id, at FROM wake_chats")] == [(GROUP, since)]
        old = tg.entities[GROUP]
        old.deactivated, old.migrated_to = True, T.InputChannel(500, 1)
        tg.dialogs, tg.chats[TEAM] = [GROUP, TEAM], [message(TEAM, 1, "після", days=0.01)]
        for _ in range(2):
            await col.sync_dialogs()
            await col.resolve_saved()
            assert [tuple(r) for r in await DB.fetch("SELECT * FROM wake_chats")] == [(TEAM, "Група", since)]
        [said] = await DB.fetch("SELECT text FROM audit WHERE sent_at IS NULL")
        assert "Група" in said[0] and "правило" in said[0] and "будить" in said[0], said
        await until_sleep(col.poll_loop())
        assert [tuple(r) for r in await DB.fetch("SELECT chat_id, msg_id FROM wake_messages")] == [(TEAM, 1)]
    finally:
        await DB.execute("DELETE FROM wake_chats")


async def grown_before() -> None:
    """The group had become a supergroup before this version, and the owner turned off the dead one left in the list: that
    was about it alone. A rule older than the supergroup goes over also then."""
    title = T.TextWithEntities("Усі", [])
    for ago, saved in ((timedelta(days=1), True), (timedelta(days=30), False)):
        tg, col = await fresh()
        old = tg.entities[GROUP]
        old.deactivated, old.migrated_to = True, T.InputChannel(500, 1)
        tg.entities[TEAM].date = NOW - timedelta(days=9)
        tg.dialogs, tg.chats = [GROUP, TEAM], {GROUP: [message(GROUP, 1, "до")], TEAM: [message(TEAM, 1, "після")]}
        tg.filters = [T.DialogFilter(id=2, title=title, pinned_peers=[], include_peers=[], exclude_peers=[], groups=True)]
        cfg.folders = ["Усі"]
        await col.sync_dialogs()
        await col.resolve_saved()
        assert set(col.peers) == {GROUP, TEAM}
        await DB.execute("DELETE FROM state WHERE key LIKE 'migrated:%'")   # as an earlier version leaves it
        await DB.execute("INSERT INTO chat_rules (chat_id, mode, created_at) VALUES ($1, 'exclude', $2)", GROUP, NOW - ago)
        for _ in range(2):
            await col.sync_dialogs()
            await col.resolve_saved()
            assert set(col.peers) == ({TEAM} if saved else set()), (ago, col.peers)
        assert await DB.fetchval("SELECT count(*) FROM audit") == (0 if saved else 1) and await value(f"migrated:{GROUP}") == str(TEAM)


async def grown_team() -> None:
    """URGENT_CHATS names a group that became a supergroup, saved by a rule or by its folder: its urgent words still count."""
    async def send(text):
        sent.append(text)
    title = T.TextWithEntities("Усі", [])
    for folders in ([], ["Усі"]):
        (tg, col), sent = await fresh(), []
        tg.filters = [T.DialogFilter(id=2, title=title, pinned_peers=[], include_peers=[], exclude_peers=[], groups=True)]
        await DB.execute("INSERT INTO settings (key, value) VALUES ('folders', $1)", json.dumps(folders))
        if not folders:
            await DB.execute("INSERT INTO chat_rules (chat_id, mode) VALUES ($1, 'include')", GROUP)
        tg.dialogs, tg.chats = [GROUP], {GROUP: [message(GROUP, 1, "терміново, каса стоїть", days=0.03)]}
        with patch.object(notify, "send", send), patch.object(notify, "URGENT_CHATS", [GROUP]):
            async def said() -> list[str]:
                await until_sleep(col.poll_loop())
                sent.clear()
                await notify.send_urgent(DB, await settings.values(DB), NOW - timedelta(days=1), None, [])
                return sent[:]
            assert len(await said()) == 1 and await said() == []
            old = tg.entities[GROUP]
            old.deactivated, old.migrated_to = True, T.InputChannel(500, 1)
            tg.dialogs, tg.chats[TEAM] = [GROUP, TEAM], [message(TEAM, 1, "терміново, каса знову стоїть", days=0.02)]
            tg.dialogs.append(OTHER)
            tg.chats[OTHER] = [message(OTHER, 1, "терміново, але не команда", days=0.02)]
            await DB.execute("SELECT request_rules_refresh()")
            [text] = await said()
            assert "знову" in text and "Команда" in text and "не команда" not in text, text
            assert notify.URGENT_CHATS == [GROUP]


async def alerts() -> list[str]:
    return [r["value"] for r in await DB.fetch("SELECT value FROM state WHERE key LIKE 'alert:collector%' AND value <> ''")]


async def flood() -> None:
    """Telegram asks to wait: nothing is broken and there is nothing for the owner to do."""
    for kind in (errors.FloodWaitError, errors.FloodPremiumWaitError):
        tg, col = await fresh(TEAM, OLENA, GROUP)
        for c in tg.chats:
            tg.chats[c] = [message(c, 5, "нове")]
        tg.fail = lambda name, r: kind(r, 300) if name == "messages.GetHistoryRequest" else None
        pauses = await until_sleep(col.poll_loop(), 3)
        assert pauses == [60] * 3 and tg.asked.count("messages.GetHistoryRequest") == 3, (pauses, tg.asked)   # one a pass
        assert not await alerts() and not col.failing, (await alerts(), col.failing)
        assert "зачекати 5 хв" in await value("problems") and await value("heartbeat")
        tg.fail = lambda name, r: None
        await until_sleep(col.poll_loop())
        assert await value("problems") == "[]" and await DB.fetchval("SELECT count(*) FROM messages") == 3


async def unreadable_chats() -> None:
    """One alert for all of them, after the second pass in a row that failed, and once until they recover."""
    tg, col = await fresh(TEAM, OLENA, GROUP)
    tg.entities[GROUP].title = "Дуже\n" + "д" * 200
    closed = {peer_key(peer(TEAM))}
    tg.fail = lambda name, r: errors.ChannelPrivateError(r) if peer_key(getattr(r, "peer", None)) in closed else None
    await until_sleep(col.poll_loop())
    assert not await alerts()
    # the panel and the agent get the title: the numbers of chats are shown nowhere
    assert json.loads(await value("problems")) == [f'Не можу прочитати чат "Команда" ({TEAM}): ChannelPrivateError'], await value("problems")
    closed.clear()   # it was a hiccup
    await until_sleep(col.poll_loop())
    closed.add(peer_key(peer(TEAM)))
    await until_sleep(col.poll_loop())
    assert not await alerts()
    await until_sleep(col.poll_loop())
    assert await alerts() == [f'Не можу прочитати чат "Команда" ({TEAM}): ChannelPrivateError']
    closed |= {peer_key(peer(OLENA)), peer_key(peer(GROUP))}   # two more in one night, the first is not delivered yet
    await until_sleep(col.poll_loop(), 2)
    [text] = await alerts()
    assert "Команда" in text and "Олена" in text and "Дуже ддд" in text and len(text) < 300 and "\n" not in text, text
    assert json.loads(await value("problems")) == [text], await value("problems")   # word for word: the agent is told once
    await DB.execute("UPDATE state SET value = '' WHERE key LIKE 'alert:collector%'")   # delivered
    await until_sleep(col.poll_loop(), 3)
    assert not await alerts()
    # a message the database cannot take is the fault of its chat
    tg, col = await fresh(TEAM, OLENA)
    tg.chats = {TEAM: [message(TEAM, 1, "\ud83d")], OLENA: [message(OLENA, 2, "б")]}
    await until_sleep(col.poll_loop())
    assert list(col.failing) == [TEAM] and (await row(OLENA, 2))["text"] == "б", col.failing
    # many of them: a message one can read
    col.failing = {i: "ChatAdminRequiredError" for i in range(1, 31)}
    text = await col.unreadable(list(col.failing))
    assert text.endswith("... і ще 20") and len(text) < 1500, text


async def unreadable_again() -> None:
    """The collector and the notifier together: a chat that was well again and fails once more is said again, one that only
    comes and goes is not, and what is over before it is delivered is not said at all."""
    tg, col = await fresh(TEAM, OLENA)
    closed, busy, sent = set(), set(), []   # busy: chats or requests

    def fail(name, r):
        chat = peer_key(getattr(r, "peer", None))
        return errors.ChannelPrivateError(r) if chat in closed else errors.FloodWaitError(r, 3600) if {chat, name} & busy else None
    tg.fail = fail

    async def send(text):
        sent.append(text)

    async def passes(n: int, *failing: int, deliver: bool = True, hours: float = 0) -> list[str]:
        """So many passes with these chats failing, then that much time; what the owner has got."""
        closed.clear()
        closed.update(peer_key(peer(c)) for c in failing)
        sent.clear()
        for _ in range(n):
            await until_sleep(col.poll_loop())
            if deliver:
                await notify.deliver(DB)
        col.well = {c: at - timedelta(hours=hours) for c, at in col.well.items()}
        await DB.execute("UPDATE state SET updated_at = updated_at - make_interval(secs => $1) WHERE key LIKE 'alert:%'", hours * 3600)
        return sent[:]
    with patch.object(digest, "send", send):
        [text] = await passes(3, TEAM)
        assert "Команда" in text
        for _ in range(10):   # on and off: one trouble
            assert await passes(1) == [] and await passes(2, TEAM) == []
        await passes(1, hours=3)
        await passes(1)
        assert await passes(2, TEAM) == [text]   # hours later the same again
        # a restart of the collector while the chat was well
        col = collect.Collector(DB, tg, ME)
        await passes(1, hours=3)
        await passes(1)
        assert await passes(2, TEAM) == [text]
        # one that goes on failing is not said anew because another one is well
        assert len(await passes(2, OLENA)) == 1
        await passes(1, OLENA, hours=3)
        await passes(1, OLENA)
        col = collect.Collector(DB, tg, ME)
        assert await passes(3, OLENA) == []
        # over before it could be delivered, at night for one: the agent is not warned of it either
        await passes(1, hours=13)
        assert await passes(3, TEAM, OLENA, deliver=False) == [] and "Олена" in (await alerts())[0]
        await passes(1, OLENA, deliver=False)
        [text] = await alerts()
        assert "Олена" in text and "Команда" not in text, text
        await passes(1, deliver=False)
        assert not await alerts() and await passes(2) == []
        await passes(2, TEAM, deliver=False)
        col = collect.Collector(DB, tg, ME)   # also when the process that left it is no more
        assert await passes(1, deliver=False) == [] and not await alerts()
        # Telegram asks to wait, for hours: a chat not looked at is not well again, nor is what was said of it over
        await passes(1, hours=13)
        await passes(1)
        assert len(await passes(2, TEAM)) == 1
        await passes(1)
        everyone = {peer_key(peer(c)) for c in (TEAM, OLENA)}
        busy |= everyone
        assert await passes(2, hours=2) == [] == await passes(2)
        busy.clear()
        assert await passes(2, TEAM) == []
        await passes(1, hours=13)
        await passes(2, TEAM, deliver=False)
        left = await alerts()
        busy |= everyone
        await passes(2, deliver=False)
        assert len(left) == 1 and await alerts() == left, (left, await alerts())
        col = collect.Collector(DB, tg, ME)
        await passes(2, deliver=False)
        assert await alerts() == left, await alerts()
        busy.clear()
        await passes(1, deliver=False)
        assert not await alerts()
        # nor is it over for a new process that is refused the list of chats, or has seen the chat fail only once so far
        await passes(2, TEAM, OLENA, deliver=False)
        both = await alerts()
        col = collect.Collector(DB, tg, ME)
        busy.add("messages.GetDialogsRequest")
        await passes(2, deliver=False)
        assert not col.peers and "Олена" in both[0] and await alerts() == both, (both, await alerts())
        busy.clear()
        await passes(1, TEAM, deliver=False)
        assert await alerts() == left, await alerts()
        busy |= everyone
        await passes(2, deliver=False)
        assert await alerts() == left, await alerts()
        busy.clear()
        await passes(1, deliver=False)
        assert not await alerts()
        # one that fails before Telegram stops the pass is said all the same
        busy.add(peer_key(peer(OLENA)))
        await passes(2, TEAM, deliver=False)
        assert await alerts() == left, await alerts()


def peer_key(p):
    return p.to_json() if p is not None else None


async def database_away() -> None:
    """The database restarts: the collector goes on where it was, and no chat is called unreadable for it."""
    for error in (ConnectionResetError(), asyncpg.InterfaceError("pool is closing"), asyncpg.AdminShutdownError("terminating"),
                  asyncpg.CannotConnectNowError("starting up"), asyncpg.ConnectionDoesNotExistError("closed")):
        tg, col = await fresh(TEAM, OLENA)
        tg.chats = {TEAM: [message(TEAM, 1, "а")], OLENA: [message(OLENA, 2, "б")]}
        await until_sleep(col.poll_loop())

        class Away:
            """The pool, with every call failing."""
            def __getattr__(self, name):
                async def fails(*_):
                    raise error
                return fails
        tg.chats[TEAM].append(message(TEAM, 3, "поки бази не було"))
        col.pool = Away()
        assert len(await until_sleep(col.poll_loop(), 3)) == 3   # the loop is alive
        assert len(await until_sleep(col.media_loop(), 3)) == 3
        col.pool = DB
        await until_sleep(col.media_loop())
        await until_sleep(col.poll_loop(), 2)
        assert not col.failing and not await alerts() and await value("problems") == "[]", (error, col.failing, await value("problems"))
        assert (await row(TEAM, 3))["text"] == "поки бази не було"


async def telegram_away() -> None:
    """No connection to Telegram: the agent is told, no chat is called unreadable."""
    tg, col = await fresh(TEAM, OLENA)
    tg.fail = lambda name, r: ConnectionError("Cannot send requests while disconnected")
    await until_sleep(col.poll_loop(), 3)
    assert not col.failing and not await alerts() and "зв'язку" in await value("problems"), await value("problems")
    tg.fail = lambda name, r: None
    await until_sleep(col.poll_loop())
    assert await value("problems") == "[]"


async def asked_in_the_pause() -> None:
    """The owner allows 15 minutes between two passes, and the panel promises him a few minutes for a chat turned off: what
    he asks for ends the pause, and a folder he changes in Telegram ends it at once: what agents see may go by it. One pass for
    it: a request to delete stays for a while after it is done."""
    tg, col = await fresh(TEAM)

    async def pause(ask_at: int | None = None) -> list[float]:
        real, slept = asyncio.sleep, []

        async def sleep(sec, *_):
            slept.append(sec)
            if len(slept) == ask_at:
                await DB.execute("SELECT request_rules_refresh()")
            await real(0)
        with asleep(sleep):
            await col.pause(900)
        return slept
    assert await pause() == [60] * 15
    assert await pause(1) == [60] and await pause(4) == [60]   # the pass has not picked it up: nor does the next pause wait
    await common.set_state(DB, "rules_changed", "")
    assert await pause(4) == [60] * 4
    await common.set_state(DB, "rules_changed", "")
    await DB.execute("INSERT INTO purge_requests (chat_id) VALUES ($1)", OLENA)
    assert await pause() == [60] * 15
    waiting = asyncio.create_task(col.pause(900))
    await asyncio.sleep(0.05)
    assert not waiting.done()
    await tg.raw(T.UpdateDialogFilter(id=2))
    await asyncio.wait_for(waiting, 5)
    assert await pause() == []
    lists = tg.asked.count("messages.GetDialogsRequest")
    await until_sleep(col.poll_loop())
    assert tg.asked.count("messages.GetDialogsRequest") == lists + 1 and await pause() == [60] * 15   # looked at once


async def new_chat_hiccup() -> None:
    """The owner turns a chat on, and the one look at the dialogs for it fails: the next pass looks again."""
    tg, col = await fresh(OLENA)
    await until_sleep(col.poll_loop())
    tg.dialogs, tg.chats[TEAM] = [OLENA, TEAM], [message(TEAM, 1, "а")]
    await DB.execute("INSERT INTO chat_rules (chat_id, mode) VALUES ($1, 'include')", TEAM)
    await common.set_state(DB, "rules_changed", "1")
    bad = iter([errors.ServerError(None, 'RPC_CALL_FAIL')])
    tg.fail = lambda name, r: next(bad, None) if name == "messages.GetDialogFiltersRequest" else None
    await until_sleep(col.poll_loop(), 2)
    assert TEAM in col.peers and (await row(TEAM, 1))["text"] == "а" and await value("problems") == "[]", await value("problems")


async def list_refused() -> None:
    """Telegram does not give the list of chats, for an hour or for good: what the owner turns off, on or asks to delete
    does not wait for it."""
    for error in (errors.FloodWaitError(None, 3600), ValueError("Request was unsuccessful 6 time(s)")):
        tg, col = await fresh(TEAM, OLENA)
        tg.dialogs.append(OTHER)
        tg.chats |= {TEAM: [message(TEAM, 1, "а")], OLENA: [message(OLENA, 11, "б")], OTHER: [message(OTHER, 1, "в")]}
        await until_sleep(col.poll_loop())
        tg.fail = lambda name, r: error if name == "messages.GetDialogsRequest" else None

        async def off(chat: int) -> None:   # as the panel does it
            await DB.execute("INSERT INTO chat_rules (chat_id, mode) VALUES ($1, 'exclude') "
                             "ON CONFLICT (chat_id) DO UPDATE SET mode = 'exclude'", chat)
            await DB.execute("INSERT INTO purge_requests (chat_id) VALUES ($1)", chat)
            await DB.execute("SELECT request_rules_refresh()")

        async def left() -> tuple[set, set]:
            return ({r[0] for r in await DB.fetch("SELECT id FROM chats WHERE enabled")},
                    {r[0] for r in await DB.fetch("SELECT DISTINCT chat_id FROM messages")})
        await off(TEAM)
        await DB.execute("INSERT INTO chat_rules (chat_id, mode) VALUES ($1, 'include')", OTHER)
        for i in (2, 3):
            tg.chats[TEAM].append(message(TEAM, i, "після вимкнення"))
            await until_sleep(col.poll_loop())
        assert await left() == ({OLENA, OTHER}, {OLENA, OTHER}), (error, await left())
        assert "Не оновлюється список чатів" in await value("problems")
        # a new process has no list at all: what can be done without it is
        await off(OTHER)
        await until_sleep(collect.Collector(DB, tg, ME).poll_loop())
        assert await left() == ({OLENA}, {OLENA}), (error, await left())
        assert await DB.fetchval("SELECT synced_msg_id FROM chats WHERE id = $1", OLENA) == 11
        tg.fail = lambda name, r: None
        await until_sleep(col.poll_loop())
        assert await left() == ({OLENA}, {OLENA}) and await value("problems") == "[]", (error, await left())


async def lost_login() -> None:
    """Telegram knows the session no more: every loop ends with it, no chat or file is blamed."""
    for error in (errors.AuthKeyUnregisteredError(None), errors.AuthKeyDuplicatedError(None), errors.AuthKeyNotFound()):
        for name in ("messages.GetHistoryRequest", "messages.GetDialogsRequest", "messages.GetForumTopicsRequest",
                     "channels.GetMessagesRequest", "download", "activity"):
            tg, col = await fresh(TEAM)
            tg.entities[TEAM].forum = name == "messages.GetForumTopicsRequest"
            tg.chats[TEAM] = [message(TEAM, 1, media=doc(5))]
            if name in ("channels.GetMessagesRequest", "download"):
                await col.catch_up(TEAM, peer(TEAM))
            if name == "activity":
                tg.dialogs, tg.chats[OLENA] = [TEAM, OLENA], [message(OLENA, 2, "а")]
                await DB.execute("INSERT INTO chat_rules (chat_id, mode) VALUES ($1, 'exclude')", OLENA)
                tg.fail = lambda n, r: error if getattr(r, "peer", None) == peer(OLENA) else None
            elif name == "download":
                async def fails(_msg):
                    raise error
                tg.on_download = fails
            else:
                tg.fail = lambda n, r: error if n == name else None
            loop = col.media_loop() if name in ("channels.GetMessagesRequest", "download") else col.poll_loop()
            try:
                await until_sleep(loop)
            except type(error):
                pass
            else:
                raise AssertionError(f"{name}: {type(error).__name__} went unnoticed")
            assert not await alerts() and not col.failing


async def replaced_photo() -> None:
    """An edit that brings another photo: the text of the old one goes, the new one is recognized."""
    tg, col = await fresh(TEAM)
    queue = recognizer.Queue(DB, None, "photo", Path(cfg.media_dir))
    c = await settings.values(DB)
    c.img_scope, c.img_on = "all", True
    await DB.execute("INSERT INTO secrets (name, value, hint) VALUES ('anthropic', 'k', '') ON CONFLICT DO NOTHING")

    async def waiting() -> int:
        return await DB.fetchval("SELECT count(*) " + recognizer.JOINED + recognizer.SCOPED + recognizer.TODO, *queue.scope(c))

    async def look(_c, _key, data):
        return recognizer.Result(f"фото на {len(data)}", 0.001)
    with patch.object(recognizer, "look", look):
        for mid, gone in ((1, False), (2, True)):   # 2: the file itself is already removed from the disk
            tg.chats[TEAM] = [message(TEAM, mid, "прайс", media=photo(1000))]
            await col.catch_up(TEAM, peer(TEAM))
            await until_sleep(col.media_loop())
            await queue.step(c)
            assert (await row(TEAM, mid))["recognized"] == "фото на 1000" and await waiting() == 0
            if gone:
                (await file(TEAM, mid)).unlink()
                await DB.execute("UPDATE messages SET media_status = 'evicted', media_path = NULL WHERE msg_id = $1", mid)
            await tg.edit(message(TEAM, mid, "прайс, нова назва", media=photo(1000), edited=NOW - timedelta(minutes=9)))
            assert (await row(TEAM, mid))["recognized"] == "фото на 1000"   # only the words were changed
            await tg.edit(message(TEAM, mid, "прайс", media=photo(2000), edited=NOW))
            assert tuple(await row(TEAM, mid, "recognized, media_status")) == ("", "pending"), await row(TEAM, mid)
            await tg.edit(message(TEAM, mid, "прайс", media=photo(1000), edited=NOW - timedelta(minutes=5)), seen=False)
            await col.save(TEAM, tg._of(peer(TEAM))[0])   # an older edit that came late: the file stays
            assert (await row(TEAM, mid))["media_size"] == 2000
            await tg.edit(message(TEAM, mid, "прайс", media=photo(2000), edited=NOW), seen=False)
            await until_sleep(col.media_loop())
            assert await waiting() == 1
            await queue.step(c)
            assert (await row(TEAM, mid))["recognized"] == "фото на 2000"

    async def slow(_c, _key, data):   # the photo is replaced while the service looks at the old one
        await tg.edit(message(TEAM, 2, "прайс", media=photo(3000), edited=NOW + timedelta(minutes=1)))
        await until_sleep(col.media_loop())
        return recognizer.Result(f"фото на {len(data)}", 0.001)
    await DB.execute("DELETE FROM recognition")
    await DB.execute("UPDATE messages SET deleted = true WHERE msg_id = 1")
    with patch.object(recognizer, "look", slow):
        await queue.step(c)
    assert (await row(TEAM, 2))["recognized"] != "фото на 2000" and await waiting() == 1
    assert await DB.fetchval("SELECT n FROM recognition_usage") == 5   # paid for all the same


async def replaced_meanwhile() -> None:
    """The photo is replaced while the service looks at the old one, up to the moment its words are written: they are not the
    words of the new one, which waits for its turn. Whatever happens to the same photo, its words are paid for and stay."""
    tg, col = await fresh(TEAM)
    queue = recognizer.Queue(DB, None, "photo", Path(cfg.media_dir))
    c = await settings.values(DB)
    c.img_scope, c.img_on = "all", True
    await DB.execute("INSERT INTO secrets (name, value, hint) VALUES ('anthropic', 'k', '') ON CONFLICT DO NOTHING")

    async def look(what) -> tuple:
        """The message after its photo was looked at, with something else going on; how many files of it are paid for."""
        async def slow(*_):
            await what()
            return recognizer.Result("старе фото", 0.001)
        await DB.execute("DELETE FROM messages; DELETE FROM recognition_usage; UPDATE chats SET synced_msg_id = NULL, backfill_done = false")
        tg.chats[TEAM] = [message(TEAM, 1, "прайс", media=photo(1000, id=1))]
        await col.catch_up(TEAM, peer(TEAM))
        await until_sleep(col.media_loop())
        with patch.object(recognizer, "look", slow):
            await queue.step(c)
        return ((await row(TEAM, 1))["recognized"], await DB.fetchval("SELECT count(*) FROM recognition"),
                await DB.fetchval("SELECT sum(n) FROM recognition_usage"))

    async def another() -> None:
        await tg.edit(message(TEAM, 1, "прайс", media=photo(1000, id=2), edited=NOW))

    async def downloaded() -> None:
        await another()
        await until_sleep(col.media_loop())

    async def caption() -> None:
        await tg.edit(message(TEAM, 1, "прайс, нова назва", media=photo(1000, id=1), edited=NOW))

    async def removed() -> None:   # as cleanup and keep_budget do it
        (await file(TEAM, 1)).unlink()
        await DB.execute("UPDATE messages SET media_status = 'expired', media_path = NULL")
    assert await look(another) == ("", 0, 1) and await look(downloaded) == ("", 0, 1)
    assert await look(caption) == ("старе фото", 1, 1) and await look(removed) == ("старе фото", 1, 1)
    assert await look(lambda: tg.delete(TEAM, 1)) == ("", 0, 1)

    # at the last moment: the look is over, only the database is slow
    busy = await asyncpg.connect(os.environ["DATABASE_URL"])
    await busy.execute(f"SET search_path = {schema.search_path(1, 1)}")
    lock = busy.transaction()

    async def slow_database() -> None:
        await lock.start()
        await busy.execute("LOCK TABLE recognition_usage IN SHARE MODE")

        async def late() -> None:
            while not await busy.fetchval("SELECT count(*) FROM pg_locks WHERE NOT granted"):
                await asyncio.sleep(0.01)
            await downloaded()
            await lock.commit()
        nonlocal task
        task = asyncio.create_task(late())
    task = None
    assert await look(slow_database) == ("", 0, 1)
    await task
    await busy.close()


async def replaced_same_size() -> None:
    """Another file of the very same size is another file: Telegram gives it another number. The same one stays, whatever
    size it turned out to be."""
    tg, col = await fresh(TEAM)
    tg.chats[TEAM] = [message(TEAM, 1, "прайс", media=doc(5, id=71)), message(TEAM, 2, media=photo(5, id=72))]
    await col.catch_up(TEAM, peer(TEAM))
    await until_sleep(col.media_loop())
    for mid, new in ((1, doc(5, id=81)), (2, photo(5, id=82))):
        old = await file(TEAM, mid)
        await DB.execute("UPDATE messages SET recognized = 'старе', media_size = 6 WHERE msg_id = $1", mid)
        await DB.execute("INSERT INTO doc_files (chat_id, msg_id, source) VALUES ($1, $2, 'x')", TEAM, mid)
        await tg.edit(message(TEAM, mid, "новий підпис", media=tg.chats[TEAM][mid - 1].media, edited=NOW - timedelta(minutes=5)))
        assert old.exists() and tuple(await row(TEAM, mid, "media_status, recognized")) == ("stored", "старе")
        await tg.edit(message(TEAM, mid, "новий підпис", media=new, edited=NOW))
        assert not old.exists() and tuple(await row(TEAM, mid, "media_status, recognized")) == ("pending", ""), mid
        assert await DB.fetchval("SELECT count(*) FROM doc_files") == 0
        await until_sleep(col.media_loop())
        # the indexer and the MCP know a file they have read by its path and size
        assert (await file(TEAM, mid)).exists() and await file(TEAM, mid) != old
    # stored before the numbers were kept: by kind and size, as it was then; from now on by the number
    await DB.execute("UPDATE messages SET media_id = NULL, recognized = 'старе'")
    old = await file(TEAM, 1)
    await tg.edit(message(TEAM, 1, "ще підпис", media=doc(5, id=81), edited=NOW + timedelta(minutes=1)))
    assert old.exists() and tuple(await row(TEAM, 1, "media_status, recognized, media_id")) == ("stored", "старе", 81)
    await tg.edit(message(TEAM, 1, "ще підпис", media=doc(5, id=91), edited=NOW + timedelta(minutes=2)))
    await tg.edit(message(TEAM, 2, "ще підпис", media=photo(7, id=92), edited=NOW + timedelta(minutes=2)))
    assert await statuses() == {"pending": 2} and not old.exists()
    # only the words are left
    await tg.edit(message(TEAM, 1, "без файла", edited=NOW + timedelta(minutes=3)))
    assert tuple(await row(TEAM, 1, "media_status, media_path, media_id")) == (None, None, None)


async def replaced_big() -> None:
    """A file too big to keep is replaced by a small one."""
    tg, col = await fresh(TEAM)
    tg.chats[TEAM] = [message(TEAM, 1, media=doc(60 * 1024 ** 2))]
    await col.catch_up(TEAM, peer(TEAM))
    assert (await row(TEAM, 1))["media_status"] == "too_big"
    await tg.edit(message(TEAM, 1, media=doc(9), edited=NOW))
    await until_sleep(col.media_loop())
    assert tuple(await row(TEAM, 1, "media_status, media_size")) == ("stored", 9)


async def statuses() -> dict[str, int]:
    return dict(await DB.fetch("SELECT media_status, count(*) FROM messages WHERE media IS NOT NULL GROUP BY 1"))


async def file_trouble() -> None:
    """A full disk, a lost connection or a FloodWait is not the fault of the file: it waits, and the owner's agent is told.
    A file that fails by itself does not hold the others, and has another chance a day later."""
    for trouble, seconds, why in ((OSError(errno.ENOSPC, "No space left on device"), 60, "немає місця"),
                                  (ConnectionError("Cannot send requests while disconnected"), 60, "зв'язку"),
                                  (errors.FloodWaitError(None, 200), 201, "зачекати 4 хв"),
                                  (errors.FloodPremiumWaitError(None, 200), 201, "зачекати 4 хв")):
        for where in ("download", "history"):
            tg, col = await fresh(TEAM)
            tg.chats[TEAM] = [message(TEAM, i, media=doc(10)) for i in range(1, 31)]
            await col.catch_up(TEAM, peer(TEAM))

            async def fails(*_):
                raise trouble
            if where == "download":
                tg.on_download = fails
            else:
                tg.fail = lambda name, r: trouble
            pauses = await until_sleep(col.media_loop(), 5)
            assert pauses == [seconds] * 5 and await statuses() == {"pending": 30}, (trouble, where, pauses, await statuses())
            assert why in col.problems["media"] and not list(Path(cfg.media_dir).rglob("*.part")), col.problems
            tg.on_download, tg.fail = None, lambda name, r: None
            await until_sleep(col.media_loop())
            assert await statuses() == {"stored": 30} and "media" not in col.problems, (trouble, where, await statuses())

    async def broken(msg):
        if msg.id == 30:
            raise OSError(errno.ENAMETOOLONG, "File name too long")
    tg, col = await fresh(TEAM)
    tg.chats[TEAM] = [message(TEAM, i, media=doc(10)) for i in range(1, 31)]
    await col.catch_up(TEAM, peer(TEAM))
    tg.on_download = broken
    await until_sleep(col.media_loop())
    assert await statuses() == {"failed": 1, "stored": 29}
    tg.on_download = None
    await col.cleanup()   # the first one looks at the failed ones, the next ones not before a day has passed
    await until_sleep(col.media_loop())
    assert await statuses() == {"stored": 30}
    await DB.execute("UPDATE messages SET media_status = 'failed', media_tries = 3 WHERE msg_id = 30")
    await col.cleanup()
    assert (await statuses())["failed"] == 1
    await DB.execute("UPDATE state SET updated_at = now() - interval '25 hours' WHERE key LIKE 'media:%'")
    await col.cleanup()
    assert tuple(await row(TEAM, 30, "media_status, media_tries")) == ("pending", 0)


async def seen_once() -> None:
    """A message to be opened once comes without its file when it has been: what is stored of it stays as it is."""
    tg, col = await fresh(TEAM)
    voice, video, round_ = (T.MessageMediaDocument(document=T.Document(
        id=10 + i, access_hash=1, file_reference=b"", date=NOW, dc_id=2, size=10, mime_type="audio/ogg", attributes=[a]), ttl_seconds=2 ** 31 - 1, **{k: True})
        for i, (k, a) in enumerate((("voice", T.DocumentAttributeAudio(3, voice=True)), ("video", T.DocumentAttributeVideo(3, 10, 10)),
                                    ("round", T.DocumentAttributeVideo(3, 10, 10, round_message=True)))))
    tg.chats[TEAM] = [message(TEAM, 1, media=voice), message(TEAM, 2, media=round_), message(TEAM, 3, media=video)]
    await col.catch_up(TEAM, peer(TEAM))
    await until_sleep(col.media_loop())
    await DB.execute("UPDATE messages SET recognized = 'слова' WHERE msg_id = 1")
    what = "media, media_kind, media_status, recognized"
    before = [tuple(await row(TEAM, i, what)) for i in (1, 2, 3)]
    assert [b[2] for b in before] == ["stored", "stored", "skipped"], before
    for media in (voice, video, round_):
        media.document = None
    tg.chats[TEAM] = [message(TEAM, i, media=m) for i, m in ((1, voice), (2, round_), (3, video))]
    for m in tg.chats[TEAM]:
        await col.save(TEAM, m)
    after = [tuple(await row(TEAM, i, what)) for i in (1, 2, 3)]
    assert after == before, after


async def limits_raised() -> None:
    """MEDIA_MAX_MB or RETENTION_DAYS raised: the files left out before are downloaded."""
    tg, col = await fresh(TEAM)
    cfg.media_max_mb, cfg.retention_days, cfg.backfill_days = 10, 30, 365
    tg.chats[TEAM] = [message(TEAM, 1, media=doc(5), days=60), message(TEAM, 2, media=doc(20 * 1024 ** 2)),
                      message(TEAM, 3, media=doc(60 * 1024 ** 2)), message(TEAM, 4, media=doc(5), days=300)]
    await col.catch_up(TEAM, peer(TEAM))
    await col.cleanup()
    assert await statuses() == {"expired": 2, "too_big": 2}
    cfg.media_max_mb, cfg.retention_days = 50, 90
    await col.cleanup()
    await until_sleep(col.media_loop())
    assert [(await row(TEAM, i))["media_status"] for i in (1, 2, 3, 4)] == ["stored", "stored", "too_big", "expired"]
    # the size known here is an old one: asked once, not every hour
    await DB.execute("UPDATE messages SET media_size = 1 WHERE msg_id = 3")
    await col.cleanup()
    await until_sleep(col.media_loop())
    await col.cleanup()
    assert (await row(TEAM, 3))["media_status"] == "too_big"


async def stored_while_cleaning() -> None:
    """A file that is stored while those past their time are being removed is known until it is removed as well."""
    tg, col = await fresh(TEAM)
    await DB.execute("INSERT INTO messages (chat_id, msg_id, date, media_kind, media_status, media_size) "
                     "VALUES ($1, 1, now() - interval '100 days', 'doc', 'pending', 5)", TEAM)
    late = message(TEAM, 1, media=doc(5), days=100)

    class Meanwhile:
        """The pool of the collector; the download ends right after the first answer to the cleanup."""
        first = True

        def __getattr__(self, name):
            return getattr(DB, name)

        async def fetch(self, *args):
            rows = await DB.fetch(*args)
            if self.first:
                self.first = False
                await other.download_one(TEAM, 1, late, await row(TEAM, 1))
            return rows
    other, col.pool = collect.Collector(DB, tg), Meanwhile()
    await col.cleanup()
    left = list((Path(cfg.media_dir) / str(TEAM)).iterdir())
    assert len(left) == 1 and (await row(TEAM, 1))["media_path"] and await file(TEAM, 1) == left[0], (left, await row(TEAM, 1))
    await col.cleanup()
    assert not left[0].exists() and tuple(await row(TEAM, 1, "media_status, media_path")) == ("expired", None)


async def read_anew(tg, col, *messages) -> None:
    """The chat has these messages only, and the collector meets them for the first time."""
    tg.chats[TEAM] = list(messages)
    shutil.rmtree(Path(cfg.media_dir) / str(TEAM), ignore_errors=True)
    await DB.execute("DELETE FROM messages")
    await DB.execute("UPDATE chats SET synced_msg_id = NULL, backfill_done = false")
    await col.catch_up(TEAM, peer(TEAM))


async def changed_while_downloading() -> None:
    tg, col = await fresh(TEAM)
    folder, anew = Path(cfg.media_dir) / str(TEAM), partial(read_anew, tg, col)

    async def once(what):
        """Something happens while the file is being downloaded, only the first time."""
        async def now(_msg):
            tg.on_download = None
            await what
        await anew(message(TEAM, 1, "старий", media=doc(100)))
        tg.on_download = now
        await until_sleep(col.media_loop())
    await once(tg.edit(message(TEAM, 1, "новий", media=doc(250), edited=NOW)))
    assert tuple(await row(TEAM, 1, "text, media_status, media_size")) == ("новий", "stored", 250)
    assert (await file(TEAM, 1)).stat().st_size == 250
    await once(tg.delete(TEAM, 1))
    assert tuple(await row(TEAM, 1, "deleted, media_status, media_path")) == (True, None, None) and not list(folder.iterdir())
    # an edit nobody saw: the row has no date of it, and the file is still taken once
    await anew(message(TEAM, 1, "а", media=doc(100)))
    await tg.edit(message(TEAM, 1, "а", media=doc(100), edited=NOW), seen=False)
    await until_sleep(col.media_loop())
    assert (await row(TEAM, 1))["media_status"] == "stored"
    # two edits within a second have the same date
    await anew(message(TEAM, 1, "а", media=doc(100, id=71), edited=NOW))
    loaded = []

    async def twice(msg):
        loaded.append(msg.media.document.id)
        if len(loaded) == 1:
            await tg.edit(message(TEAM, 1, "а", media=doc(100, id=72), edited=NOW))
    tg.on_download = twice
    await until_sleep(col.media_loop())
    assert loaded == [71, 72] and tuple(await row(TEAM, 1, "media_status, media_id")) == ("stored", 72), loaded
    assert list(folder.iterdir()) == [await file(TEAM, 1)]


async def downloaded_and_changed_at_once() -> None:
    """The download ends while the edit is being stored: both wait for the row, the download is the first in the line."""
    tg, col = await fresh(TEAM)
    folder, anew = Path(cfg.media_dir) / str(TEAM), partial(read_anew, tg, col)
    await anew(message(TEAM, 1, "а", media=doc(100, id=71)))
    busy = await asyncpg.connect(os.environ["DATABASE_URL"])
    await busy.execute(f"SET search_path = {schema.search_path(1, 1)}")
    lock = busy.transaction()
    await lock.start()
    await busy.execute("SELECT 1 FROM messages FOR UPDATE")
    tasks = []
    for what in (until_sleep(col.media_loop()), tg.edit(message(TEAM, 1, "а", media=doc(100, id=72), edited=NOW))):
        tasks.append(asyncio.create_task(what))
        async with asyncio.timeout(20):
            while await busy.fetchval("SELECT count(*) FROM pg_locks WHERE NOT granted") < len(tasks):
                await asyncio.sleep(0.01)
    await lock.commit()
    await busy.close()
    await asyncio.gather(*tasks)
    await until_sleep(col.media_loop())
    assert tuple(await row(TEAM, 1, "media_status, media_id")) == ("stored", 72)
    assert list(folder.iterdir()) == [await file(TEAM, 1)], list(folder.iterdir())
    # the rows of the old file are being replaced by the indexer: neither waits for the other for ever, the edit is not lost
    busy = await asyncpg.connect(os.environ["DATABASE_URL"])
    await busy.execute(f"SET search_path = {schema.search_path(1, 1)}")
    parsed = "INSERT INTO doc_files (chat_id, msg_id, source) VALUES ($1, 1, 'x')"
    await busy.execute(parsed, TEAM)
    async with busy.transaction():
        await busy.execute("DELETE FROM doc_files")
        edit = asyncio.create_task(tg.edit(message(TEAM, 1, "а", media=doc(100, id=73), edited=NOW + timedelta(minutes=1))))
        async with asyncio.timeout(20):
            while not await busy.fetchval("SELECT count(*) FROM pg_locks WHERE NOT granted"):
                await asyncio.sleep(0.01)
        await busy.execute(parsed, TEAM)
    await busy.close()
    await edit
    assert tuple(await row(TEAM, 1, "media_status, media_id")) == ("pending", 73) and not list(folder.iterdir())
    # downloaded anew when there is room again, after an edit nobody saw: what was recognized is still of the old one, and
    # by the number the row keeps this is noticed once the chat is read again
    await anew(message(TEAM, 1, "а", media=photo(100, id=71)), message(TEAM, 2, "б"))
    await until_sleep(col.media_loop())
    (await file(TEAM, 1)).unlink()
    await DB.execute("UPDATE messages SET media_status = 'pending', media_path = NULL, recognized = 'старе' WHERE msg_id = 1")
    await DB.execute("INSERT INTO recognition (chat_id, msg_id, status, model, tries) VALUES ($1, 1, 'done', 'm', 0)", TEAM)
    await tg.edit(message(TEAM, 1, "а", media=photo(100, id=72), edited=NOW), seen=False)
    await until_sleep(col.media_loop())
    col.to_reread = {TEAM: 2}
    await col.reread(TEAM, peer(TEAM))
    assert tuple(await row(TEAM, 1, "media_id, recognized")) == (72, "")
    assert await DB.fetchval("SELECT count(*) FROM recognition") == 0
    await until_sleep(col.media_loop())
    assert (await row(TEAM, 1))["media_status"] == "stored" and list(folder.iterdir()) == [await file(TEAM, 1)]


async def full_disk() -> None:
    """MEDIA_MAX_GB holds: one cleaning is enough, downloading looks at it too, and what has no room is not downloaded."""
    tg, col = await fresh(TEAM)
    cfg.media_max_gb = 1
    mb = 1024 ** 2
    await DB.execute("INSERT INTO messages (chat_id, msg_id, date, media, media_kind, media_status, media_path, media_size) "
                     "SELECT $1, i, now() - make_interval(mins => 9000 - i), 'файл', 'doc', 'stored', i::text, $2 "
                     "FROM generate_series(1, 5000) i", TEAM, mb)
    await col.cleanup()
    left = await DB.fetchval("SELECT sum(media_size) FROM messages WHERE media_status = 'stored'")
    assert 0.85 * 1024 * mb < left <= 0.9 * 1024 * mb, left / mb
    assert await DB.fetchval("SELECT min(msg_id) FROM messages WHERE media_status = 'stored'") > 4000

    got = []

    async def small(msg):   # 40 MB each by the word of Telegram, a few bytes here
        got.append(msg.id)
    tg, col = await fresh(TEAM)
    cfg.media_max_gb = 1
    tg.on_download = small
    tg.chats[TEAM] = [message(TEAM, i, media=doc(40 * mb), days=(100 - i) / 2) for i in range(1, 101)]
    await col.catch_up(TEAM, peer(TEAM))
    most = 0

    async def sizes(msg, file=None, **_):
        nonlocal most
        await small(msg)
        with open(file, "wb") as f:
            f.truncate(40 * mb)
        most = max(most, await DB.fetchval("SELECT coalesce(sum(media_size), 0) FROM messages WHERE media_status = 'stored'"))
    tg.download_media = sizes
    await until_sleep(col.media_loop())
    assert most <= 1.2 * 1024 * mb and len(got) < 40 and got[0] == 100, (most / mb, len(got))
    assert set(await statuses()) == {"stored", "evicted"}, await statuses()
    got.clear()
    cfg.media_max_gb = 2   # more room: the newest of the files left out, as many as fit, each once
    for _ in range(3):
        await col.cleanup()
        await until_sleep(col.media_loop())
    assert await statuses() == {"stored": 46, "evicted": 54} and len(got) == 23, (await statuses(), len(got))
    assert await DB.fetchval("SELECT min(msg_id) FROM messages WHERE media_status = 'stored'") == 55
    cfg.media_max_gb = 30   # room for all, however old
    tg.chats[TEAM].append(message(TEAM, 101, media=doc(5), days=60))
    await col.catch_up(TEAM, peer(TEAM))
    await col.cleanup()
    await until_sleep(col.media_loop())
    assert await statuses() == {"stored": 101} and len(got) == 78, (await statuses(), len(got))


async def asked_once() -> None:
    """The look at MEDIA_MAX_GB falls into the middle of a batch: no chat is asked for messages that are then thrown away."""
    tg, col = await fresh(TEAM, OTHER, OLENA, GROUP)
    for days, (chat, ids) in enumerate({TEAM: (1, 2, 3), OTHER: (1,), OLENA: (5,), GROUP: (6,)}.items()):
        tg.chats[chat] = [message(chat, i, media=doc(40 * 1024 ** 2), days=days) for i in ids]
        await col.catch_up(chat, peer(chat))

    async def sizes(msg, file=None, **_):
        with open(file, "wb") as f:
            f.truncate(msg.file.size)
    tg.download_media = sizes
    tg.asked.clear()
    await until_sleep(col.media_loop())
    assert await statuses() == {"stored": 6} and len(tg.asked) == 4, (await statuses(), tg.asked)


async def one_broken_chat() -> None:
    """A chat that fails does not hold back the others."""
    tg, col = await fresh(TEAM, OLENA)
    tg.chats[OLENA] = [message(OLENA, 1, "б")]
    tg.fail = lambda name, r: ValueError("broken") if getattr(r, "peer", None) == peer(TEAM) else None
    await until_sleep(col.poll_loop())
    assert (await row(OLENA, 1))["text"] == "б" and list(col.failing) == [TEAM], col.failing
    assert await value("heartbeat") and str(TEAM) in await value("problems")


async def room() -> None:
    """Over MEDIA_MAX_GB the oldest files go, down to 90 %."""
    tg, col = await fresh(TEAM)
    await DB.execute("INSERT INTO settings (key, value) VALUES ('media_max_gb', '2')")
    await stored(TEAM, {1: 30, 2: 20, 3: 10}, 2 ** 30)
    await until_sleep(col.poll_loop())
    await col.cleanup()   # an hour later they are not taken back, to go again
    assert [(await row(TEAM, i))["media_status"] for i in (1, 2, 3)] == ["evicted", "evicted", "stored"]
    assert [p.name for p in Path(cfg.media_dir).rglob("*.csv")] == ["3.csv"]


async def asked_to_forget() -> None:
    """A chat turned off "and delete what is saved": its messages and files go, those of the others stay."""
    tg, col = await fresh(TEAM, OLENA)
    await stored(TEAM, {1: 2}, 1)
    await stored(OLENA, {1: 2}, 1)
    await DB.execute("UPDATE chat_rules SET mode = 'exclude' WHERE chat_id = $1", TEAM)
    await DB.execute("INSERT INTO purge_requests (chat_id) VALUES ($1), ($2)", TEAM, OLENA)   # OLENA is on again
    await until_sleep(col.poll_loop())
    assert [r[0] for r in await DB.fetch("SELECT chat_id FROM messages")] == [OLENA]
    assert [p.parent.name for p in Path(cfg.media_dir).rglob("*.csv")] == [str(OLENA)]


async def stored(chat: int, days: dict[int, float], size: int) -> None:
    """Messages with a file on the disk: number -> days old. The size is only written in the database."""
    folder = Path(cfg.media_dir) / str(chat)
    folder.mkdir(exist_ok=True)
    for i in days:
        (folder / f"{i}.csv").write_text("x")
    await DB.executemany("INSERT INTO messages (chat_id, msg_id, date, media, media_kind, media_status, media_path, media_size) "
                         "VALUES ($1, $2, now() - make_interval(hours => $3), 'файл', 'doc', 'stored', $4, $5)",
                         [(chat, i, int(d * 24), f"{chat}/{i}.csv", size) for i, d in days.items()])


# ---------- what a message has besides its words ----------
def words(text: str) -> T.TextWithEntities:
    return T.TextWithEntities(text, [])


def reacted(*counts, recent=(), **more) -> T.MessageReactions:
    """counts: (reaction, how many, whether mine is among them); recent: (who, reaction)."""
    kind = lambda r: T.ReactionEmoji(r) if isinstance(r, str) else r  # noqa: E731
    return T.MessageReactions([T.ReactionCount(kind(r), n, 0 if mine else None) for r, n, mine in counts],
                              recent_reactions=[T.MessagePeerReaction(T.PeerUser(who), NOW, kind(r)) for who, r in recent], **more)


async def both(tg, col, chat: int, msg) -> asyncpg.Record:
    """The message as it is stored. Read live it must be the same."""
    tg.chats[chat] = [m for m in tg.chats[chat] if m.id != msg.id] + [msg]
    [got] = await tg.get_messages(peer(chat), ids=[msg.id])
    await col.save(chat, got)
    kept, live = await row(chat, msg.id), internal.msg_dict(got, chat, me_id=ME)
    assert json.loads(kept["reactions"] or "null") == live["reactions"], (kept["reactions"], live)
    assert all(kept[k] == live[k] for k in ("text", "media", "media_kind", "quote", "links", "edit_hide", "reply_to")), (dict(kept), live)
    return kept


async def links_kept() -> None:
    """The addresses hidden under words and buttons, each with its words."""
    tg, col = await fresh(TEAM)
    text = "\U0001f600 Прайс тут, сайт example.com/a і ще раз тут"
    at = lambda what, url, n=0: T.MessageEntityTextUrl(  # noqa: E731 - in UTF-16, where the smile is two
        len(text[:[m.start() for m in re.finditer(re.escape(what), text)][n]].encode("utf-16-le")) // 2, len(what), url)
    rows = [T.KeyboardInlineButtonRow([T.KeyboardInlineButton("Оплатити", T.InlineButtonTypeUrl("https://pay.example.com/1")),
                                       T.KeyboardInlineButton("Далі", T.InlineButtonTypeCallback(b"x"))]),
            T.KeyboardInlineButtonRow([T.KeyboardInlineButton("Увійти", T.InlineButtonTypeUrlAuth("https://in.example.com", 1)),
                                       T.KeyboardInlineButton("Кошик\n[9] | Я: так", T.InlineButtonTypeWebView("https://app.example.com"))])]
    r = await both(tg, col, TEAM, message(TEAM, 1, text, reply_markup=T.ReplyInlineMarkup(rows), entities=[
        T.MessageEntityBold(0, 5), at("тут", "https://example.com/price?a=1"), at("example.com/a", "https://example.com/a/"),
        at("тут", "https://example.com/price?a=1", 1)]))
    assert r["text"] == text and r["links"].split("\n") == [
        "https://example.com/price?a=1 тут", "https://pay.example.com/1 Оплатити", "https://in.example.com Увійти",
        "https://app.example.com Кошик [9] | Я: так"], r["links"]
    r = await both(tg, col, TEAM, message(TEAM, 2, "без посилань https://example.com", entities=[T.MessageEntityUrl(13, 19)]))
    assert r["links"] == "" and r["reactions"] is None and r["quote"] is None and r["edit_hide"] is False, dict(r)
    # a post of nothing but links: so many are kept, and it is said how many are not
    many = [T.MessageEntityTextUrl(i, 1, f"https://example.com/{i}") for i in range(45)]
    r = await both(tg, col, TEAM, message(TEAM, 3, "x" * 45, entities=many))
    assert r["links"].split("\n")[29:] == ["https://example.com/29 x", "+15"], r["links"]
    r = await both(tg, col, TEAM, message(TEAM, 4, "x" * 45, entities=[T.MessageEntityTextUrl(i, 1, f"https://example.com/{i}/" + "y" * 900) for i in range(9)]))
    assert len(r["links"]) < 4100 and r["links"].endswith("\n+5"), r["links"][-20:]
    # an edit takes them away
    await tg.edit(message(TEAM, 1, "вже без них", edited=NOW))
    assert (await row(TEAM, 1))["links"] == ""


async def quotes_kept() -> None:
    """The words a reply is about, also those from another chat, where there is no message to point at."""
    tg, col = await fresh(TEAM)
    r = await both(tg, col, TEAM, message(TEAM, 5, "так", reply_to=T.MessageReplyHeader(reply_to_msg_id=3, quote=True, quote_text="ціна 100\nчи 90?")))
    assert (r["reply_to"], r["quote"]) == (3, "ціна 100\nчи 90?"), dict(r)
    r = await both(tg, col, TEAM, message(TEAM, 6, "ось", reply_to=T.MessageReplyHeader(
        reply_to_msg_id=3, reply_to_peer_id=T.PeerChannel(600), quote=True, quote_text="з іншого чату")))
    assert (r["reply_to"], r["quote"]) == (None, "з іншого чату"), dict(r)
    r = await both(tg, col, TEAM, message(TEAM, 7, "ось", reply_to=T.MessageReplyHeader(
        reply_to_msg_id=3, quote=True, quote_rich=[T.TextBold(T.TextPlain("жирне")), T.TextPlain(" і ні")])))
    assert r["quote"] == "жирне і ні", dict(r)
    for mid, header in ((8, T.MessageReplyHeader(reply_to_msg_id=3)), (9, T.MessageReplyStoryHeader(T.PeerUser(OLENA), 1))):
        assert (await both(tg, col, TEAM, message(TEAM, mid, "ні", reply_to=header)))["quote"] is None


async def reactions_kept() -> None:
    """Which ones, how many, whether mine is among them, and who, when Telegram says it or there is nobody else."""
    tg, col = await fresh(TEAM, OLENA, ME)
    tg.entities[333] = T.User(id=333, first_name="Іван", access_hash=1)   # he has written nothing here
    of = lambda r: json.loads(r["reactions"])  # noqa: E731
    r = await both(tg, col, TEAM, message(TEAM, 1, "згодні?", reactions=reacted(("\U0001f44d", 3, True), ("\u2764", 1, False), can_see_list=True,
                                          recent=[(333, "\U0001f44d"), (ME, "\U0001f44d"), (333, "\u2764")])))
    ivan = [{"id": 333, "name": "Іван"}]
    assert of(r) == [{"emoji": "\U0001f44d", "count": 3, "mine": True, "by": ivan}, {"emoji": "\u2764", "count": 1, "by": ivan}], of(r)
    # those without a character of their own; a kind from the future is no trouble
    r = await both(tg, col, TEAM, message(TEAM, 2, "пост", reactions=reacted(
        ("\U0001f525", 120, False), (T.ReactionCustomEmoji(1), 4, False), (T.ReactionCustomEmoji(2), 3, True), (T.ReactionPaid(), 50, False),
        (T.ReactionEmpty(), 1, False))))
    assert of(r) == [{"emoji": "\U0001f525", "count": 120}, {"emoji": "custom emoji", "count": 7, "mine": True}, {"emoji": "star", "count": 50}], of(r)
    # two people in a chat: Telegram gives only the numbers there, and they say who
    olena = [{"id": OLENA, "name": "Олена"}]
    for mid, given, want in ((1, ("\U0001f44d", 1, False), {"count": 1, "by": olena}), (2, ("\U0001f44d", 2, True), {"count": 2, "mine": True, "by": olena}),
                             (3, ("\U0001f44d", 1, True), {"count": 1, "mine": True})):
        r = await both(tg, col, OLENA, message(OLENA, mid, "скину завтра", out=True, reactions=reacted(given)))
        assert of(r) == [{"emoji": "\U0001f44d", **want}], (mid, of(r))
    r = await both(tg, col, ME, message(ME, 9, "нотатка", reactions=reacted(("\U0001f4cc", 1, True), reactions_as_tags=True)))
    assert of(r) == [{"emoji": "\U0001f4cc", "count": 1, "mine": True}], of(r)
    # the last one is taken back
    await tg.edit(message(OLENA, 1, "скину завтра", out=True, edited=NOW, edit_hide=True))
    assert (await row(OLENA, 1))["reactions"] is None
    # and with no date of an edit at all, which is no reason to keep what was
    await tg.edit(message(OLENA, 2, "скину завтра", out=True, edited=NOW, edit_hide=True, reactions=reacted(("\U0001f44d", 1, False))))
    await tg.edit(message(OLENA, 2, "скину завтра", out=True))
    assert (await row(OLENA, 2))["reactions"] is None


async def polls_kept() -> None:
    """What was voted for, and nothing in place of the results that Telegram hides."""
    tg, col = await fresh(TEAM)

    def poll(results=None, voters=None, answers=("Піца", 'Суші "Філа"'), least=None, **more):
        about = T.Poll(id=1, question=words("Обід?\n[9] | Я: так"), answers=[T.PollAnswer(words(a), bytes([i])) for i, a in enumerate(answers)], hash=0, **more)
        return T.MessageMediaPoll(about, T.PollResults(min=least, total_voters=voters, results=None if results is None else [
            T.PollAnswerVoters(bytes([i]), chosen=mine, correct=right, voters=n) for i, (n, mine, right) in enumerate(results)]))
    asked = 'опитування: "Обід? [9] | Я: так" - '
    for given, want in (
            (poll([(3, True, False), (1, False, False)], 4), '"Піца" 3 (мій голос), "Суші \'Філа\'" 1; проголосували 4'),
            (poll([(0, False, False), (1, True, True)], 1, closed=True, quiz=True),
             '"Піца" 0, "Суші \'Філа\'" 1 (мій голос, правильна відповідь); проголосували 1; закрите'),
            (poll(None, 4), '"Піца", "Суші \'Філа\'"; проголосували 4; результати видно лише тим, хто проголосував'),
            (poll(None, 4, hide_results_until_close=True), '"Піца", "Суші \'Філа\'"; проголосували 4; результати приховані до закриття'),
            (poll(None, 0), '"Піца", "Суші \'Філа\'"; проголосували 0'), (poll(), '"Піца", "Суші \'Філа\'"; результати видно лише тим, хто проголосував')):
        r = await both(tg, col, TEAM, message(TEAM, 1, media=given))
        assert (r["media"], r["media_kind"], r["media_status"]) == (asked + want, None, None), r["media"]
    r = await both(tg, col, TEAM, message(TEAM, 2, media=poll([(1, False, False)] * 30, 9, answers=["о" * 200] * 30)))
    assert len(r["media"]) < 1500 and "і ще 18; проголосували 9" in r["media"], r["media"]

    items = [T.TodoItem(i, words(x)) for i, x in ((1, "Молоко"), (2, "Хліб"), (3, "Сир"))]
    done = [T.TodoCompletion(1, T.PeerUser(OLENA), NOW), T.TodoCompletion(3, T.PeerUser(ME), NOW)]
    r = await both(tg, col, TEAM, message(TEAM, 3, media=T.MessageMediaToDo(T.TodoList(words("Покупки"), items), done)))
    assert r["media"] == 'список справ: "Покупки" - "Молоко" зроблено ("Олена"), "Хліб", "Сир" зроблено (я); зроблено 2 з 3', r["media"]
    assert r["media_kind"] is None and r["media_status"] is None, dict(r)   # no file
    r = await both(tg, col, TEAM, message(TEAM, 4, media=T.MessageMediaToDo(T.TodoList(words("Покупки"), items[:1]))))
    assert r["media"] == 'список справ: "Покупки" - "Молоко"; зроблено 0 з 1', r["media"]


async def rich_kept() -> None:
    """A message of the kind that has blocks and no text: a line for each block, the addresses among the links."""
    tg, col = await fresh(TEAM)
    plain, cell = T.TextPlain, lambda x: T.PageTableCell(text=T.TextPlain(x) if x else None)

    class Odd:
        """A block Telegram may think of tomorrow."""
        @property
        def text(self):
            raise ValueError("odd")
    link = T.TextUrl(T.TextBold(plain("деталі")), "https://example.com/report", 0)
    blocks = [T.PageBlockTitle(plain("Звіт за тиждень")), T.PageBlockParagraph(T.TextConcat([plain("Продажі зросли, "), link, plain(".")])),
              T.PageBlockDivider(), Odd(), T.PageBlockUnsupported(),
              T.PageBlockList([T.PageListItemText(plain("перше")), T.PageListItemText(plain("друге"), checkbox=True, checked=True),
                               T.PageListItemBlocks([T.PageBlockParagraph(plain("третє")), T.PageBlockParagraph(plain("його кінець"))])]),
              T.PageBlockOrderedList([T.PageListOrderedItemText(plain("раз"), num="1"), T.PageListOrderedItemText(plain("два"))]),
              T.PageBlockTable(plain("Каси"), [T.PageTableRow([cell("Місто"), cell("Сума")]), T.PageTableRow([cell("Львів"), cell("")])]),
              T.PageBlockDetails([T.PageBlockPreformatted(plain("a = 1\nb = 2"), "py")], plain("Код")),
              T.PageBlockPhoto(1, T.PageCaption(plain("Вітрина"), T.TextEmpty())),
              T.PageBlockButtonRow([T.PageButton(plain("Відкрити"), T.InlineButtonTypeUrl("https://example.com/open"))])]
    r = await both(tg, col, TEAM, message(TEAM, 1, rich_message=T.RichMessage(blocks, [], [])))
    assert r["text"].split("\n") == ["Звіт за тиждень", "Продажі зросли, деталі.", "- перше", "- [x] друге", "- третє", "його кінець", "1. раз", "2. два",
                                     "Каси", "Місто | Сума", "Львів | ", "Код", "a = 1", "b = 2", "Вітрина", "Відкрити"], r["text"]
    assert r["links"] == "https://example.com/report деталі\nhttps://example.com/open Відкрити", r["links"]
    r = await both(tg, col, TEAM, message(TEAM, 2, rich_message=T.RichMessage([T.PageBlockTitle(plain("Початок"))], [], [], part=True)))
    assert r["text"] == "Початок\n[це не все повідомлення, решта - в Telegram]", r["text"]
    # one that has its words as before is as it was
    assert (await both(tg, col, TEAM, message(TEAM, 3, "слова", rich_message=T.RichMessage(blocks, [], []))))["text"] == "слова"


async def stored_ago(chat: int) -> None:
    """All of the chat as stored long ago: whatever is news from now on has a later time."""
    await DB.execute("UPDATE messages SET stored_at = now() - interval '1 day' WHERE chat_id = $1", chat)


async def news(chat: int) -> list[int]:
    """What the digest would take for new."""
    return [r[0] for r in await DB.fetch("SELECT msg_id FROM messages WHERE chat_id = $1 AND stored_at > now() - interval '1 hour' ORDER BY msg_id", chat)]


async def reaction_is_no_edit() -> None:
    """Telegram sends a reaction in a group as an edit that is not to be shown: not news, not another file, not a return."""
    tg, col = await fresh(TEAM, OLENA)
    one = lambda **more: message(TEAM, 1, "прайс", media=doc(5), **more)  # noqa: E731
    tg.chats[TEAM] = [one(), message(TEAM, 2, "видалять"), message(TEAM, 3, "зміниться")]
    await col.catch_up(TEAM, peer(TEAM))
    await until_sleep(col.media_loop())
    path = await file(TEAM, 1)
    await stored_ago(TEAM)
    tg.asked.clear()
    await tg.edit(one(edited=NOW, edit_hide=True, reactions=reacted(("\U0001f44d", 1, False), recent=[(OLENA, "\U0001f44d")])))
    r = await row(TEAM, 1)
    assert r["edit_hide"] and r["edited_at"] == NOW and json.loads(r["reactions"])[0]["by"] == [{"id": OLENA, "name": "Олена"}], dict(r)
    await until_sleep(col.media_loop())
    assert not await news(TEAM) and await file(TEAM, 1) == path and path.exists() and not tg.asked, (await news(TEAM), tg.asked)
    await tg.delete(TEAM, 2)
    await tg.event(events.MessageEdited, T.UpdateEditChannelMessage(message(TEAM, 2, "видалять", edited=NOW, edit_hide=True), 1, 1))
    assert (await row(TEAM, 2))["deleted"] and not (await row(TEAM, 2))["text"]
    await tg.edit(message(TEAM, 3, "змінилось", edited=NOW))
    r = await row(TEAM, 3)
    assert await news(TEAM) == [3] and not r["edit_hide"] and r["text"] == "змінилось"
    # one that comes while the file is on its way: it is the same file
    tg.chats[TEAM].append(message(TEAM, 4, media=doc(7)))
    await col.catch_up(TEAM, peer(TEAM))

    async def meanwhile(_msg):
        await tg.edit(message(TEAM, 4, media=doc(7), edited=NOW, edit_hide=True, reactions=reacted(("\U0001f44d", 1, False))))
    tg.on_download = meanwhile
    await until_sleep(col.media_loop())
    assert (await row(TEAM, 4))["media_status"] == "stored" and (await file(TEAM, 4)).exists(), dict(await row(TEAM, 4))


async def reaction_on_its_own() -> None:
    """In supergroups and channels it comes as an update of its own kind, with no message in it."""
    tg, col = await fresh(TEAM, OLENA)
    tg.chats[TEAM] = [message(TEAM, 1, "згодні?"), message(TEAM, 2, "видалять")]
    await col.catch_up(TEAM, peer(TEAM))
    await stored_ago(TEAM)
    await tg.delete(TEAM, 2)
    tg.asked.clear()
    ivan = T.User(id=333, first_name="Іван", access_hash=1)
    of = lambda mid, r, chat=TEAM: T.UpdateMessageReactions(utils.get_peer(chat), mid, r)  # noqa: E731
    await tg.raw(of(1, reacted(("\U0001f44d", 2, True), recent=[(333, "\U0001f44d")])), ivan)
    r = await row(TEAM, 1)
    first = [{"emoji": "\U0001f44d", "count": 2, "mine": True, "by": [{"id": 333, "name": "Іван"}]}]
    assert json.loads(r["reactions"]) == first and r["edited_at"] is None and not r["edit_hide"], dict(r)
    # one for everybody in the chat ("min") does not say which is mine: what was known stays
    await tg.raw(of(1, reacted(("\U0001f44d", 3, False), ("\U0001f525", 1, False), min=True)))
    assert json.loads((await row(TEAM, 1))["reactions"]) == [{"emoji": "\U0001f44d", "count": 3, "mine": True}, {"emoji": "\U0001f525", "count": 1}]
    await tg.raw(of(1, reacted()))
    assert (await row(TEAM, 1))["reactions"] is None
    # of a deleted message, of one not stored and of a chat that is not saved
    for mid, chat in ((2, TEAM), (77, TEAM), (1, OTHER)):
        await tg.raw(of(mid, reacted(("\U0001f44d", 1, False)), chat))
    assert (await row(TEAM, 2))["deleted"] and (await row(TEAM, 2))["reactions"] is None
    assert await DB.fetchval("SELECT count(*) FROM messages") == 2 and not await news(TEAM) and not tg.asked, tg.asked


async def silence_reactions() -> None:
    """Reactions and votes of the time when nobody listened: they are in the answer that is asked for anyway."""
    tg, col = await fresh(TEAM)
    votes = lambda n: T.MessageMediaPoll(T.Poll(id=1, question=words("Обід?"), answers=[T.PollAnswer(words("Так"), b"0")], hash=0),  # noqa: E731
                                         T.PollResults(total_voters=n, results=[T.PollAnswerVoters(b"0", voters=n)]))
    tg.chats[TEAM] = [message(TEAM, 1, "згодні?"), message(TEAM, 2, "було", reactions=reacted(("\U0001f44d", 1, False))), message(TEAM, 3, media=votes(1)),
                      message(TEAM, 4, "без змін")]
    await until_sleep(col.poll_loop())
    await stored_ago(TEAM)
    before = tg.asked.count("messages.GetHistoryRequest")
    await until_sleep((await absent(tg)).poll_loop())
    asked = tg.asked.count("messages.GetHistoryRequest") - before
    for new in (message(TEAM, 1, "згодні?", reactions=reacted(("\U0001f44d", 1, True))), message(TEAM, 2, "було"), message(TEAM, 3, media=votes(5))):
        await tg.edit(new, seen=False)
    before = tg.asked.count("messages.GetHistoryRequest")
    await until_sleep((await absent(tg)).poll_loop())
    assert json.loads((await row(TEAM, 1))["reactions"]) == [{"emoji": "\U0001f44d", "count": 1, "mine": True}]
    assert (await row(TEAM, 2))["reactions"] is None and "проголосували 5" in (await row(TEAM, 3))["media"]
    assert not await news(TEAM) and tg.asked.count("messages.GetHistoryRequest") - before == asked, tg.asked


async def read_once_more() -> None:
    """An archive of an earlier version has no links, quotes and reactions: its history is read again, once, and nothing in
    it becomes news, is downloaded again or comes back."""
    tg, col = await fresh(TEAM, OLENA)
    link = [T.MessageEntityTextUrl(0, 3, "https://example.com")]
    tg.chats[TEAM] = [message(TEAM, i, f"тут {i}", entities=link, days=100 if i <= 10 else 1) for i in range(1, 951)]
    tg.chats[TEAM][940] = message(TEAM, 941, "тут файл", entities=link, media=doc(5), days=1)
    tg.chats[TEAM][941] = message(TEAM, 942, rich_message=T.RichMessage([T.PageBlockTitle(T.TextPlain("Блоки"))], [], []), days=1)
    tg.chats[OLENA] = [message(OLENA, 1, "тут", entities=link)]
    for _ in range(4):
        await until_sleep(col.poll_loop())
    await until_sleep(col.media_loop())
    path = await file(TEAM, 941)
    # as the version before left it
    await DB.execute("UPDATE messages SET links = '', text = CASE WHEN msg_id = 942 THEN '' ELSE text END")
    await DB.execute("DELETE FROM state WHERE key = 'backfill:content'")
    await stored_ago(TEAM)
    await DB.execute("UPDATE chats SET synced_msg_id = 949 WHERE id = $1", TEAM)   # one new message waits
    await DB.execute("DELETE FROM messages WHERE msg_id = 950")
    await tg.delete(TEAM, 930)
    was = await DB.fetchval("SELECT count(*) FROM messages")
    col = collect.Collector(DB, tg, ME)
    await until_sleep(col.poll_loop())
    left = await DB.fetchrow("SELECT synced_msg_id, backfill_low, backfill_done FROM chats WHERE id = $1", TEAM)
    assert left["synced_msg_id"] == 950 and not left["backfill_done"] and 500 < left["backfill_low"] < 600, dict(left)
    tg.asked.clear()
    col = collect.Collector(DB, tg, ME)   # a restart in the middle goes on from where it stopped
    for _ in range(2):
        await until_sleep(col.poll_loop())
    assert await DB.fetchval("SELECT count(*) FROM chats WHERE NOT backfill_done") == 0
    assert tg.asked.count("messages.GetHistoryRequest") < 16, tg.asked
    assert not await DB.fetchval("SELECT count(*) FROM messages WHERE links = '' AND NOT deleted AND msg_id <> 942")
    assert (await row(TEAM, 942))["text"] == "Блоки" and await news(TEAM) == [950], await news(TEAM)
    assert (await row(TEAM, 930))["deleted"] and await DB.fetchval("SELECT count(*) FROM messages") == was + 1
    tg.asked.clear()
    await until_sleep(col.media_loop())
    assert await file(TEAM, 941) == path and path.exists() and not tg.asked, tg.asked
    # once: neither the next pass nor the next start begins it again
    await until_sleep(collect.Collector(DB, tg, ME).poll_loop())
    assert await DB.fetchval("SELECT count(*) FROM chats WHERE NOT backfill_done") == 0


# ---------- the process of one account ----------
async def second_account() -> None:
    async with DB.acquire() as con, con.transaction():
        if not await con.fetchval("SELECT true FROM core.accounts WHERE id = 2"):
            assert await schema.create_account(con, 1, ME, "Я") == 2
    await DB.execute("UPDATE core.accounts SET tg_id = $1 WHERE id = 2", ME)
    await DB.execute("DELETE FROM acc_2.state")
    await DB.execute("TRUNCATE acc_2.messages, acc_2.chat_rules, acc_2.chats, acc_2.dialogs, acc_2.purge_requests CASCADE")


async def process(tg: Telegram, serve=None, session=("session", False)) -> tuple[list, list[float]]:
    """run_collector(2) to its end: what the internal API was given, and the long pauses, which pass at once."""
    real, wait_for, pauses, served, before = asyncio.sleep, asyncio.wait_for, [], [], asyncio.all_tasks()
    media_dir, tg.gone = cfg.media_dir, False

    async def sleep(sec, *_):
        if sec >= 10:
            pauses.append(sec)
        await real(0.01)

    async def internal_api(_col, *ids, **_):
        served.append(ids)
        await (serve() if serve else asyncio.Event().wait())

    async def open_session(*_):
        return session

    async def disconnect():
        tg.gone = True
    tg.disconnect = disconnect
    with (asleep(sleep), patch.object(collect, "make_client", lambda _session: tg),
          patch.object(collect.sessions, "open_session", open_session), patch.object(internal, "serve_internal", internal_api)):
        try:
            await wait_for(collect.run_collector(2), 20)
        except SystemExit as e:
            assert e.code == 1
        else:
            raise AssertionError("the supervisor starts it again only when it ends")
        finally:
            tg.media_dir, cfg.media_dir = cfg.media_dir, media_dir
            left = asyncio.all_tasks() - before   # in the collector they end with the process
            for task in left:
                task.cancel()
            await asyncio.gather(*left, return_exceptions=True)
    return served, pauses


async def signed_in(times: int = 0, error: Exception | None = None) -> Telegram:
    """A Telegram the collector can connect to; it loses the login after the polling has made that many passes."""
    tg, _ = await fresh()
    await second_account()

    async def connect():
        pass

    async def authorized():
        return True

    async def until_disconnected():
        while not times or tg.asked.count("messages.GetPeerDialogsRequest") < times:
            await asyncio.sleep(0)
        raise error
    tg.connect, tg.is_user_authorized, tg.run_until_disconnected = connect, authorized, until_disconnected
    tg.dialogs, tg.chats = [TEAM], {TEAM: [message(TEAM, 1, "прайс", media=doc(5))]}
    await DB.execute("INSERT INTO acc_2.chat_rules (chat_id, mode) VALUES ($1, 'include')", TEAM)
    return tg


async def second(key: str) -> str | None:
    return await DB.fetchval("SELECT value FROM acc_2.state WHERE key = $1", key)


async def second_alerts() -> list[str]:
    return [r[0] for r in await DB.fetch("SELECT value FROM acc_2.state WHERE key LIKE 'alert:collector%' AND value <> ''")]


async def account_process() -> None:
    """Account 2 works in its own tables and folder, hears edits, and tells the internal API whose it is."""
    tg = await signed_in()

    async def stored_file():
        while not await DB.fetchval("SELECT media_path FROM acc_2.messages WHERE msg_id = 1"):
            await asyncio.sleep(0)
        await tg.edit(message(TEAM, 1, "прайс 2", media=doc(5), edited=NOW))
    served, _ = await process(tg, stored_file)
    assert served == [(ME, 2, 1)] and Path(tg.media_dir) == Path(cfg.media_root) / "acc_2", (served, tg.media_dir)
    path = await DB.fetchval("SELECT media_path FROM acc_2.messages WHERE msg_id = 1")
    assert (Path(cfg.media_root) / "acc_2" / path).exists()
    assert await DB.fetchval("SELECT text FROM acc_2.messages") == "прайс 2" and not await DB.fetchval("SELECT count(*) FROM messages")
    assert await second("session") == "ok" and not await second_alerts()


async def foreign_session() -> None:
    """The session is of another Telegram: its chats never get into this archive."""
    tg = await signed_in()
    await DB.execute("UPDATE core.accounts SET tg_id = 999 WHERE id = 2")
    served, pauses = await process(tg)
    assert not served and sum(pauses) == 900 and tg.gone and "messages.GetDialogsRequest" not in tg.asked, (served, pauses, tg.asked)
    assert await second("session") == "revoked" and len(await second_alerts()) == 1


async def login_gone() -> None:
    """Whenever and however the login is lost: one and the same alert, which says what to do for any account, and no loop."""
    texts = set()
    for error in (errors.AuthKeyUnregisteredError(None), errors.AuthKeyNotFound()):
        for when in ("start", "work"):
            tg = await signed_in(2, error)

            async def fails():
                raise error
            if when == "start":
                tg.connect = fails
            served, pauses = await process(tg)
            assert await second("session") == "revoked" and bool(served) == (when == "work") and sum(pauses) >= 900, (error, when, pauses)
            texts.update(await second_alerts())
        tg = await signed_in()
        del tg.is_user_authorized   # Telethon's own
        tg.fail = lambda name, r: error if name == "updates.GetStateRequest" else None
        await process(tg)
        assert await second("session") == "revoked", error
        texts.update(await second_alerts())
    await process(await signed_in(), session=(None, False))
    assert await second("session") == "none"
    texts.update(await second_alerts())
    assert len(texts) == 1, texts
    await process(await signed_in(), session=(None, True))
    assert not await second_alerts()   # one about the key or the file is there already: it names the cause
    [text] = texts
    assert text.startswith("Читач чатів не увійшов у Telegram") and text.endswith('панель, Акаунти, "Увійти знову".'), text
    assert "login" not in text   # that command signs in account 1, whichever account lost its login


async def saved_once() -> None:
    """TEAM as an earlier process of account 2 left it."""
    await DB.execute("INSERT INTO acc_2.chats (id, title, kind, enabled, synced_msg_id) "
                     "VALUES ($1, 'Команда', 'supergroup', true, 1)", TEAM)
    await DB.execute("INSERT INTO acc_2.messages (chat_id, msg_id, date, text) VALUES ($1, 1, now(), 'прайс')", TEAM)


async def turned_off() -> None:
    """The owner turns TEAM of account 2 off and asks to delete what is stored of it."""
    await DB.execute("UPDATE acc_2.chat_rules SET mode = 'exclude' WHERE chat_id = $1", TEAM)
    await DB.execute("INSERT INTO acc_2.purge_requests (chat_id) VALUES ($1)", TEAM)


async def kept() -> tuple[int, int]:
    """Of account 2: how many chats are saved and how many messages are stored."""
    return tuple(await DB.fetchrow("SELECT (SELECT count(*) FROM acc_2.chats WHERE enabled), (SELECT count(*) FROM acc_2.messages)"))


async def without_login() -> None:
    """The login is lost, maybe for good: what the owner turned off or asked to delete goes all the same, and what is past
    its time. Nothing else changes, and no heartbeat says that the chats are read."""
    async def lost(tg):
        tg.fail = lambda name, r: errors.AuthKeyUnregisteredError(r)
        del tg.is_user_authorized
        return "session", False

    async def foreign(_tg):
        await DB.execute("UPDATE core.accounts SET tg_id = 999 WHERE id = 2")
        return "session", False

    async def none(_tg):
        return None, False
    for case in (none, lost, foreign):
        tg = await signed_in()
        async with DB.acquire() as con, con.transaction():
            await con.execute(f"SET LOCAL search_path = {schema.search_path(2, 1)}")
            await con.execute("INSERT INTO settings (key, value) VALUES ('folders', '[\"Робота\"]'), ('text_retention_days', '1825') "
                              "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value")   # .env says 365 days
            # TEAM is turned off, OTHER is not saved any more, OLENA is on again and so is GROUP: their requests are old
            await con.execute("UPDATE chat_rules SET mode = 'exclude' WHERE chat_id = $1", TEAM)
            await con.execute("INSERT INTO chat_rules (chat_id, mode) VALUES ($1, 'include')", OLENA)
            await con.executemany("INSERT INTO dialogs (id, title, kind, folders) VALUES ($1, 'чат', 'user', $2)",
                                  [(TEAM, ["робота"]), (GROUP, ["робота"]), (ME, ["Робота"]), (OTHER, ["Інше"]), (OLENA, [])])
            await con.executemany("INSERT INTO chats (id, title, kind, enabled, synced_msg_id) VALUES ($1, 'чат', 'user', $2, 7)",
                                  [(TEAM, True), (GROUP, False), (ME, True), (OTHER, True), (OLENA, False)])
            await con.executemany("INSERT INTO purge_requests (chat_id) VALUES ($1)", [(TEAM,), (OLENA,), (GROUP,)])
            await con.executemany("INSERT INTO messages (chat_id, msg_id, date, text) VALUES ($1, $2, now() - make_interval(days => $3), 'а')",
                                  [(c, mid, days) for c in (TEAM, GROUP, ME, OTHER, OLENA) for mid, days in ((1, 1000), (2, 5), (3, 1900))])
        folder = Path(cfg.media_root) / "acc_2" / str(TEAM)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "1.csv").write_text("x")
        served, pauses = await process(tg, session=await case(tg))
        assert not served and sum(pauses) == 900 and max(pauses) <= 60, (case, pauses)
        assert {r[0] for r in await DB.fetch("SELECT id FROM acc_2.chats WHERE enabled")} == {ME}, case
        assert {tuple(r) for r in await DB.fetch("SELECT chat_id, msg_id FROM acc_2.messages")} == {
            (c, i) for c in (GROUP, ME, OTHER, OLENA) for i in (1, 2)}, case
        assert not folder.exists() and await DB.fetchval("SELECT synced_msg_id FROM acc_2.chats WHERE id = $1", ME) == 7
        assert await second("session") == ("none" if case is none else "revoked") and await second("heartbeat") is None
        assert len(await second_alerts()) == 1
        await DB.execute("DELETE FROM acc_2.settings")
    # lost at work, and the owner asks when he has read of it: the polling, which has ended with the login, would have done it
    tg = await signed_in()
    tg.fail = lambda name, r: (errors.AuthKeyUnregisteredError(r) if name == "messages.GetPeerDialogsRequest"
                               and tg.asked.count(name) > 5 else None)

    async def told(*alert):
        assert await kept() == (1, 1), await kept()
        await common.raise_alert(*alert)
        await turned_off()
    with patch.object(collect, "raise_alert", told):
        served, _ = await process(tg)
    assert served and await second("session") == "revoked" and await kept() == (0, 0), (served, await kept())


async def busy_start() -> None:
    """Telegram asks to wait, or fails, when the process starts: Telethon calls it "not authorized", but the login is not
    lost and there is nothing for the owner to do. What he asks for is done meanwhile."""
    for error, wait in ((errors.FloodWaitError(None, 330), [60] * 5 + [31]), (errors.FloodPremiumWaitError(None, 330), [60] * 5 + [31]),
                        (errors.FloodWaitError(None, 5000), [60] * 15)):
        tg = await signed_in()
        del tg.is_user_authorized
        await DB.execute("INSERT INTO acc_2.state (key, value) VALUES ('session', 'ok')")
        await saved_once()
        await turned_off()
        tg.fail = lambda name, r: error if name == "updates.GetStateRequest" else None
        served, pauses = await process(tg)
        assert not served and pauses == wait and await second("session") == "ok" and not await second_alerts(), (error, pauses)
        assert await kept() == (0, 0) and await second("heartbeat") is None, (error, await kept())
    tg, once = await signed_in(), iter([errors.ServerError(None, "RPC_CALL_FAIL")])
    del tg.is_user_authorized
    tg.fail = lambda name, r: next(once, None) if name == "updates.GetStateRequest" else None

    async def at_once():
        pass
    served, _ = await process(tg, at_once)
    assert served and await second("session") == "ok" and not await second_alerts()


async def live_reads() -> None:
    """The internal API: what the agent reads straight from Telegram."""
    tg, col = await fresh(ME, OLENA)
    col.all_peers = dict(col.peers) | {777000: T.InputPeerUser(777000, 1)}
    tg.entities[777000] = T.User(id=777000, first_name="Telegram", access_hash=1)
    pinned = T.MessageService(id=3, peer_id=T.PeerUser(OLENA), date=NOW, action=T.MessageActionPinMessage(), from_id=T.PeerUser(OLENA))
    tg.chats = {ME: [message(ME, 1, "пароль від дачі"), message(ME, 2, "прайс", media=doc(9))],
                OLENA: [message(OLENA, 4, "привіт"), pinned], 777000: [message(777000, 9, "код входу 12345")]}
    cfg.internal_token, cfg.internal_bind = "itToken", "127.0.0.1"
    server = asyncio.create_task(internal.serve_internal(col, ME, 1, 1))
    try:
        async with httpx.AsyncClient(timeout=10, base_url="http://127.0.0.1:8081") as http:
            async def ask(path: str, token: bytes = b"itToken", **body):
                return await http.post(path, json=body, headers=[(b"X-Internal-Token", token), (b"X-User-Id", b"1"), (b"X-Account-Id", b"1")])
            for _ in range(100):
                try:
                    await http.get("/")
                    break
                except httpx.ConnectError:
                    await asyncio.sleep(0.05)

            async def got(path: str, **body) -> list[tuple]:
                r = await ask(path, **body)
                assert r.status_code == 200, (path, body, r.text)
                return [(m["chat_id"], m["msg_id"], m["text"], m["media"]) for m in r.json().get("messages", [r.json().get("message")])]
            # the owner's chat with himself
            assert await got("/history", chat=ME) == [(ME, 2, "прайс", "файл: ціни.csv"), (ME, 1, "пароль від дачі", None)]
            assert await got("/search", chat=ME, query="дачі") == [(ME, 1, "пароль від дачі", None)]
            assert await got("/message", chat=ME, msg_id=1) == [(ME, 1, "пароль від дачі", None)]
            assert (await ask("/media", chat=ME, msg_id=2)).content == b"x" * 9
            # by his own @name it is the same chat, and in both every filter and page is of it
            tg.entities[ME].username = "my_name"
            tg.contacts_ResolveUsernameRequest = lambda r: T.contacts.ResolvedPeer(peer=T.PeerUser(ME), users=[tg.entities[ME]], chats=[])
            tg.chats[ME] = [message(ME, i, f"пароль {i}", days=4 - i, media=doc(9) if i == 2 else None) for i in (1, 2, 3)]
            tg.unread[ME] = {"unread_count": 1, "read_inbox_max_id": 2}   # a reminder that has come
            word, second = {"query": "пароль"}, {"since": (NOW - timedelta(days=2.5)).isoformat(), "until": (NOW - timedelta(days=1.5)).isoformat()}
            for chat in (ME, "@my_name"):
                for path, body, ids in (("/history", {}, [3, 2, 1]), ("/history", {"limit": 1, "before_msg_id": 3}, [2]), ("/history", second, [2]),
                                        ("/history", {"topic": 1}, [3, 2, 1]), ("/search", word, [3, 2, 1]), ("/search", word | second, [2]),
                                        ("/search", word | {"limit": 1, "before_msg_id": 3}, [2]), ("/search", {"query": "", "media": "file"}, [2]),
                                        ("/search", word | {"topic": 1}, [3, 2, 1]), ("/search", word | second | {"topic": 1, "media": "file"}, [2]),
                                        ("/message", {"msg_id": 2, "quote": 9}, [2])):
                    assert [x[:2] for x in await got(path, chat=chat, **body)] == [(ME, i) for i in ids], (chat, path, body)
                r = await ask("/topics", chat=chat)
                assert (r.status_code, r.json()) == (200, {"topics": []}), r.text
                [one] = (await ask("/unread", chat=chat)).json()["chats"]
                assert (one["chat_id"], [m["msg_id"] for m in one["messages"]]) == (ME, [3]), one
                r = await ask("/media", chat=chat, msg_id=2)
                assert r.content == b"x" * 9 and r.headers["X-Chat-Id"] == str(ME), r.headers
            # login codes stay closed on every way in
            for path in ("/history", "/search", "/message", "/media"):
                r = await ask(path, chat=777000, query="код", msg_id=9)
                assert r.status_code == 403 and "12345" not in r.text, (path, r.text)
            # so does a chat the owner closed, by its id, by its @username and by the number of a message asked in another chat
            tg.entities[OTHER].username = "sklad"
            tg.contacts_ResolveUsernameRequest = lambda r: T.contacts.ResolvedPeer(peer=peer(OTHER), users=[], chats=[tg.entities[OTHER]])
            tg.chats[OTHER] = [message(OTHER, 7, "код сейфа 98765", media=doc(9))]
            tg.chats[GROUP] = [message(GROUP, 70, "код сейфа 98765", media=doc(9))]
            col.all_peers |= {OTHER: peer(OTHER), GROUP: peer(GROUP)}
            assert await got("/message", chat=OTHER, msg_id=7) and await got("/message", chat="@sklad", msg_id=7)
            await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1), ($2)", OTHER, GROUP)
            for path in ("/history", "/search", "/message", "/media"):
                for chat, mid in ((OTHER, 7), (str(OTHER), 7), ("@sklad", 7), (GROUP, 70)):
                    r = await ask(path, chat=chat, query="код", msg_id=mid)
                    assert r.status_code == 403 and "98765" not in r.text and "закрив" in r.json()["error"], (path, chat, r.text)
            # one closed while Telegram answers is not given either
            await DB.execute("DELETE FROM closed_chats")
            r = await ask("/media", chat="@sklad", msg_id=7)
            assert r.content == b"x" * 9 and r.headers["X-Chat-Id"] == str(OTHER), r.headers   # which chat it was: for the cache of the server
            real, asked = Telegram.__call__, []

            async def closing(self, request, *a, **k):
                res = await real(self, request, *a, **k)
                asked.append(type(request).__name__)
                await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1) ON CONFLICT DO NOTHING", OTHER)
                return res
            with patch.object(Telegram, "__call__", closing):
                for path, body in (("/history", {"chat": OTHER}), ("/search", {"chat": OTHER, "query": "код"}), ("/search", {"query": "сейфа"}),
                                   ("/message", {"chat": OTHER, "msg_id": 7}), ("/media", {"chat": OTHER, "msg_id": 7})):
                    r = await ask(path, **body)
                    assert r.status_code == 409 and "98765" not in r.text and "повтори" in r.json()["error"] and asked, (path, r.text)
                    await DB.execute("DELETE FROM closed_chats")
                    asked.clear()
            await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1), ($2)", OTHER, GROUP)
            for path in ("/message", "/media"):
                r = await ask(path, chat=OLENA, msg_id=70)
                assert r.status_code == 404 and "98765" not in r.text, (path, r.text)
            assert await got("/search", query="сейфа") == []
            # when the list of closed chats cannot be read, nothing is
            await DB.execute("ALTER TABLE closed_chats RENAME TO closed_away")
            for path, body in (("/history", {"chat": OLENA}), ("/search", {"query": "сейфа"})):
                r = await ask(path, **body)
                assert r.status_code == 502 and "98765" not in r.text, (path, r.text)
            await DB.execute("ALTER TABLE closed_away RENAME TO closed_chats")
            await DB.execute("DELETE FROM closed_chats")
            del tg.chats[OTHER], tg.chats[GROUP]
            # an event of the chat is not an empty message
            assert await got("/history", chat=OLENA) == [(OLENA, 4, "привіт", None), (OLENA, 3, "", "подія чату")]
            # a page of a search over all chats is full, whatever was left out of it: the next one is offered by its length
            tg.chats[OLENA] = [message(OLENA, i, "код товару", days=i / 10000) for i in range(1000, 1400)]
            tg.chats[777000] = [message(777000, 5000 + i, "код входу", days=0.1005 + i / 10000) for i in range(20)]
            page = await got("/search", query="код", limit=30)
            assert len(page) == 30 and {p[0] for p in page} == {OLENA}, page
            assert len(await got("/search", query="код", limit=200)) == 200
            assert len(await got("/search", query="код", limit=30, since=(NOW - timedelta(days=0.101)).isoformat())) < 30
            # a flood wait: how long, and by a status after which another account of the user is tried
            for kind in (errors.FloodWaitError, errors.FloodPremiumWaitError):
                tg.fail = lambda name, r: kind(r, 1800)
                r = await ask("/history", chat=OLENA)
                assert (r.status_code, r.json()) == (502, {"error": "просить зачекати 30 хв, повтори запит після цього"}), r.text
            tg.fail = lambda name, r: errors.FloodWaitError(r, 28)
            assert "зачекати 28 с, повтори" in (await ask("/history", chat=OLENA)).json()["error"]
            tg.fail = lambda name, r: None
            for token in ("ключ".encode(), b"\xff\xfe", b"", b"itToken2"):
                r = await ask("/history", token, chat=OLENA)
                assert (r.status_code, r.json()) == (401, {"error": "unauthorized"}), (token, r.status_code)
    finally:
        server.cancel()
        await asyncio.wait([server])


@contextlib.asynccontextmanager
async def served(col):
    """The internal API over this collector: ask(path, **body)."""
    cfg.internal_token, cfg.internal_bind = "itToken", "127.0.0.1"
    ready = asyncio.get_running_loop().create_future()
    server = asyncio.create_task(internal.serve_internal(col, ME, 1, 1, ready, writes.Writer(col, ME, 1)))
    try:
        async with httpx.AsyncClient(timeout=20, base_url=f"http://127.0.0.1:{await ready}",
                                     headers={"X-Internal-Token": "itToken", "X-User-Id": "1", "X-Account-Id": "1"}) as http:
            yield lambda path, **body: http.post(path, json=body)
    finally:
        server.cancel()
        await asyncio.wait([server])


async def public_search() -> None:
    """All of Telegram: what is not among the owner's chats is found and told apart by its size and its last posts. A chat he has closed is
    not in it, and nothing costs him a star."""
    tg, col = await fresh(OLENA)
    LIGHT, EMPTY, TALK, PRIVATE, BOT, MAN = -1000000000701, -1000000000702, -1000000000703, -1000000000704, 705, 706
    channel = dict(photo=T.ChatPhotoEmpty(), access_hash=1, date=NOW)
    who = {LIGHT: T.Channel(id=701, title="Світло Львів", username="svitlo_lviv", broadcast=True, participants_count=12345, verified=True, **channel),
           EMPTY: T.Channel(id=702, title="Світло 24", usernames=[T.Username("old", active=False), T.Username("svitlo24", active=True)], broadcast=True, scam=True, **channel),
           TALK: T.Channel(id=703, title="Світло: чат", username="svitlo_chat", megagroup=True, participants_count=40, **channel),
           PRIVATE: T.Channel(id=704, title="Світло для своїх", username="svoi", megagroup=True, **channel),
           BOT: T.User(id=BOT, first_name="Світло бот", username="svitlo_bot", bot=True, bot_active_users=900, bot_has_main_app=True, access_hash=1),
           MAN: T.User(id=MAN, first_name="Світлана", username="svitlana", phone="380670000000", access_hash=1)}
    tg.entities |= who
    tg.chats |= {LIGHT: [message(LIGHT, i, f"графік {i}", days=30.5 - i) for i in range(1, 31)], EMPTY: [message(EMPTY, 1, "Ставки тут", days=400)],
                 TALK: [message(TALK, 5, "", media=photo(3)), message(TALK, 4, "дали світло")]}
    col.all_peers = {OLENA: peer(OLENA), TALK: peer(TALK)}
    asked = []

    def found(r):
        asked.append(r)
        mine, ids = [TALK], [LIGHT, EMPTY, PRIVATE, BOT, MAN]
        if r.broadcasts:
            mine, ids = [], [LIGHT, EMPTY]
        return T.contacts.Found(my_results=[utils.get_peer(c) for c in mine], results=[utils.get_peer(c) for c in ids],
                                chats=[who[c] for c in (LIGHT, EMPTY, TALK, PRIVATE)], users=[who[BOT], who[MAN]])
    tg.contacts_SearchRequest = found
    tg.fail = lambda name, r: errors.ChannelPrivateError(r) if name == "messages.GetHistoryRequest" and utils.get_peer_id(r.peer) == PRIVATE else None
    async with served(col) as ask:
        async def chats(**body) -> dict[int, dict]:
            with patch.object(internal, "FOUND_TTL", 0, create=True):   # what is known of a chat for some minutes is checked apart
                r = await ask("/public", **{"what": "chats", "query": "світло", "limit": 10, **body})
            assert r.status_code == 200 and "380670000000" not in r.text, r.text
            return {c["id"]: c for c in r.json()["chats"]}
        got = await chats()
        # people are given only when they are asked for
        assert list(got) == [LIGHT, EMPTY, PRIVATE, BOT, TALK], got
        one = got[LIGHT]
        assert (one["title"], one["username"], one["kind"], one["members"], one["marks"], one["mine"]) == ("Світло Львів", "svitlo_lviv", "channel", 12345, ["verified"], False), one
        assert one["last"] == tg.chats[LIGHT][-1].date.isoformat() and (one["week"], one["more"], one["text"]) == (7, False, "графік 30"), one
        assert (got[EMPTY]["username"], got[EMPTY]["marks"], got[EMPTY]["week"], got[EMPTY]["text"]) == ("svitlo24", ["scam"], 0, "Ставки тут"), got[EMPTY]
        # the words come from the last post that has any
        assert got[TALK]["mine"] and got[TALK]["kind"] == "supergroup" and (got[TALK]["week"], got[TALK]["text"]) == (2, "дали світло"), got[TALK]
        assert "last" not in got[PRIVATE] and got[PRIVATE]["unseen"], got[PRIVATE]
        assert (got[BOT]["members"], got[BOT]["marks"]) == (900, ["app"]) and "last" not in got[BOT], got[BOT]
        for kind, ids in (("channel", [LIGHT, EMPTY]), ("group", [PRIVATE, TALK]), ("bot", [BOT]), ("person", [MAN])):
            assert list(await chats(kind=kind)) == ids, kind
        assert asked[-4].broadcasts and asked[-2].bots and not (asked[-1].broadcasts or asked[-1].bots)
        assert list(await chats(limit=1)) == [LIGHT]
        # what is not a post tells nothing of whether anybody writes there: a channel made yesterday and still empty, a group people only come to
        event = dict(peer_id=T.PeerChannel(702), date=NOW - timedelta(hours=2))
        tg.chats[EMPTY] = [T.MessageService(id=1, action=T.MessageActionChannelCreate("x"), **event), T.MessageService(id=2, action=T.MessageActionChatEditTitle("y"), **event)]
        joined = [T.MessageService(id=i, action=T.MessageActionChatJoinedByLink(1), peer_id=T.PeerChannel(703), date=NOW - timedelta(hours=1)) for i in range(10, 90)]
        was, tg.chats[TALK] = tg.chats[TALK], [message(TALK, 1, "давно", days=300), *joined]
        got = await chats()
        assert (got[EMPTY]["last"], got[EMPTY]["week"], got[EMPTY]["text"], got[EMPTY]["looked"]) == (None, 0, "", None), got[EMPTY]
        assert (got[TALK]["last"], got[TALK]["week"], got[TALK]["looked"]) == (None, 0, 50), got[TALK]
        # a busy group: what was looked at ends within the week, so there are more posts than were seen
        tg.chats[TALK] = [T.MessageService(id=i, action=T.MessageActionChatJoinedByLink(1), peer_id=T.PeerChannel(703), date=NOW - timedelta(hours=200 - i)) if i % 11
                          else message(TALK, i, "живий", days=(200 - i) / 24) for i in range(40, 200)]
        got = await chats()
        assert 0 < got[TALK]["week"] < 20 and got[TALK]["more"] and not got[TALK]["looked"], got[TALK]
        tg.chats[TALK] = [*was, *joined[:30]]
        assert ((await chats())[TALK]["week"], (await chats())[TALK]["text"]) == (2, "дали світло")
        # looked at twice in some minutes, a channel is read once: these histories are of the same few that Telegram allows the collector
        tg.asked.clear()
        for _ in range(2):
            assert (await ask("/public", what="chats", query="світло", limit=10, kind="channel")).status_code == 200
        assert tg.asked.count("messages.GetHistoryRequest") == 2 and tg.paced > 0, tg.asked
        # 20 posts a week and more: Telegram is asked for no more than that
        tg.chats[LIGHT] = [message(LIGHT, i, "графік", days=i / 100) for i in range(1, 31)]
        assert ((await chats(kind="channel"))[LIGHT]["week"], (await chats(kind="channel"))[LIGHT]["more"]) == (20, True)
        await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1), ($2)", LIGHT, TALK)
        assert list(await chats()) == [EMPTY, PRIVATE, BOT]
        # channels like this one, by who reads them
        tg.contacts_ResolveUsernameRequest = lambda r: T.contacts.ResolvedPeer(peer=peer_of[r.username], users=[], chats=list(who.values())[:4])
        peer_of = {"svitlo24": T.PeerChannel(702), "svitlo_lviv": T.PeerChannel(701), "svitlo_chat": T.PeerChannel(703)}
        tg.channels_GetChannelsRequest = lambda r: T.messages.Chats([who[-1000000000000 - c.channel_id] for c in r.id])
        tg.channels_GetChannelRecommendationsRequest = lambda r: T.messages.ChatsSlice(count=60, chats=[who[LIGHT], who[EMPTY]])
        r = (await ask("/public", what="similar", query="@svitlo24", limit=10)).json()
        assert [c["id"] for c in r["chats"]] == [EMPTY] and (r["more"], r["unnamed"]) == (0, 58), r
        r = await ask("/public", what="similar", query="@svitlo_lviv", limit=10)
        assert r.status_code == 403 and "закрив" in r.json()["error"], r.text
        await DB.execute("DELETE FROM closed_chats")
        r = await ask("/public", what="similar", query="@svitlo_chat", limit=10)
        assert r.status_code == 400 and "лише для каналу" in r.json()["error"], r.text

        # posts of channels nobody here has joined: only while they are free
        flood = dict(total_daily=10, remains=3, stars_amount=10)
        tg.channels_CheckSearchPostsFloodRequest = lambda r: T.SearchPostsFlood(**flood)

        def posts(r):
            asked.append(r)
            tg_posts = [T.Message(id=8, peer_id=T.PeerChannel(701), date=NOW, message="Світла не буде", views=1500, post=True),
                        T.Message(id=9, peer_id=T.PeerChannel(702), date=NOW, message="Казино", views=3, post=True)]
            return T.messages.MessagesSlice(count=found_there[0], messages=tg_posts, chats=list(who.values())[:4], users=[], topics=[], search_flood=T.SearchPostsFlood(**{**flood, "remains": 2}))
        tg.channels_SearchPostsRequest, found_there = posts, [2]
        r = (await ask("/public", what="posts", query="відключення світла", limit=10)).json()
        assert [(m["chat_id"], m["msg_id"], m["chat"], m["username"], m["views"], m["text"]) for m in r["messages"]] == \
            [(LIGHT, 8, "Світло Львів", "svitlo_lviv", 1500, "Світла не буде"), (EMPTY, 9, "Світло 24", "svitlo24", 3, "Казино")] and r["left"] == 2, r
        assert (asked[-1].query, asked[-1].hashtag, asked[-1].allow_paid_stars) == ("відключення світла", None, None) and not r["more"]
        found_there[0] = 700
        assert (await ask("/public", what="posts", query="відключення світла", limit=10)).json()["more"]
        await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", LIGHT)
        assert [m["msg_id"] for m in (await ask("/public", what="posts", query="#світло", limit=10)).json()["messages"]] == [9]
        assert (asked[-1].query, asked[-1].hashtag) == (None, "світло")
        for q, tag in (("#8березня", "8березня"), ("#a_b", "a_b"), ("#2027", None), ("#два слова", None), ("#", None), ("#हिन्दी", "हिन्दी"), ("#нови\u0438\u0306", "нови\u0438\u0306")):
            await ask("/public", what="posts", query=q, limit=10)
            assert (asked[-1].query, asked[-1].hashtag) == (None if tag else q, tag), q
        n = len(asked)
        flood |= dict(remains=0, wait_till=int(NOW.timestamp()) + 3600)
        r = await ask("/public", what="posts", query="відключення", limit=10)
        assert r.status_code == 402 and "10 на добу" in r.json()["error"] and "Платного" in r.json()["error"] and len(asked) == n, r.text
        flood |= dict(query_is_free=True)
        assert (await ask("/public", what="posts", query="відключення", limit=10)).status_code == 200
        for error, status, words in ((errors.PremiumAccountRequiredError, 402, "Premium"), (errors.QueryTooShortError, 400, "закороткий"), (errors.SearchQueryEmptyError, 400, "закороткий")):
            tg.fail = lambda name, r: error(r) if name in ("channels.SearchPostsRequest", "contacts.SearchRequest") else None
            r = await ask("/public", what="posts", query="відключення", limit=10)
            assert (r.status_code, words in r.json()["error"]) == (status, True), r.text
        # one channel that keeps us waiting does not cost the answer, and is not taken for a closed one
        tg.fail = lambda name, r: errors.FloodWaitError(r, 1800) if name == "messages.GetHistoryRequest" else None
        assert "30 хв" in (await chats())[EMPTY]["unseen"]
        tg.fail = lambda name, r: errors.ChannelPrivateError(r) if name == "messages.GetHistoryRequest" else None
        assert (await chats())[EMPTY]["unseen"] is True
        assert not tg.wrote


async def chosen_live() -> None:
    """The owner lets agents see only chosen chats: of the others nothing is given or asked for, whatever comes to the internal API. What the
    collector takes for hidden and what the views of the archive leave out are the same chats."""
    tg, col = await fresh()
    title = T.TextWithEntities
    tg.dialogs, away = [ME, OLENA, TEAM, OTHER, GROUP], timedelta(hours=1)
    tg.filters = [T.DialogFilter(id=2, title=title("Робота", []), pinned_peers=[], include_peers=[peer(OTHER)], exclude_peers=[])]
    tg.entities[OTHER].username, tg.entities[OLENA].username = "sklad", "olena"
    who = {"sklad": OTHER, "olena": OLENA}
    tg.contacts_ResolveUsernameRequest = lambda r: T.contacts.ResolvedPeer(
        peer=utils.get_peer(who[r.username]), users=[tg.entities[OLENA]], chats=[tg.entities[OTHER]])
    tg.chats = {c: [message(c, i + n, f"звіт {n} {c}", days=d, media=doc(9) if n else None) for n in (0, 1)]
                for c, i, d in ((ME, 10, 5), (OLENA, 20, 0), (TEAM, 30, 1), (OTHER, 40, 2), (GROUP, 50, 0))}
    tg.unread = {c: {"unread_count": n, "read_inbox_max_id": 1} for c, n in ((OLENA, 2), (TEAM, 2), (OTHER, 2), (GROUP, 2))}
    await col.sync_dialogs()
    sent = []

    def heard(name, r):
        if p := getattr(r, "peer", None) or getattr(r, "channel", None):
            sent.append(utils.get_peer_id(p))
    tg.fail = heard

    async def agree(*seen: int) -> None:
        """The one who talks with Telegram and the views of the archive."""
        s = await col.sight()
        assert {c for c in tg.dialogs if s.sees(c)} == {r["id"] for r in await DB.fetch("SELECT id FROM v_dialogs")} == set(seen), (s, seen)
    await agree(*tg.dialogs)
    await sight.folder(DB, "робота", True)
    await sight.choose(DB, [TEAM], "Команда", True)
    await agree(*tg.dialogs)   # chosen, while the mode is off: nothing changes
    await sight.only(DB, True)
    await agree(TEAM, OTHER)
    async with served(col) as ask:
        async def found(**body) -> tuple[list[int], int]:
            r = await ask("/search", query="звіт", **body)
            assert r.status_code == 200, r.text
            return [m["msg_id"] for m in r.json()["messages"]], r.json().get("left")
        for chat in (OLENA, str(OLENA), "@olena", GROUP, ME):
            for path in ("/history", "/search", "/message", "/media", "/topics", "/unread"):
                sent.clear()
                r = await ask(path, chat=chat, query="звіт", msg_id=20)
                assert r.status_code == 403 and "вибрані чати" in r.json()["error"] and not sent, (path, chat, r.text, sent)
        assert (await ask("/history", chat="@sklad")).status_code == (await ask("/history", chat=TEAM)).status_code == 200
        # everywhere: one chosen chat after another, the others are not even asked for
        sent.clear()
        tg.asked.clear()
        assert await found() == ([31, 30, 41, 40], 0) and set(sent) == {TEAM, OTHER} and "messages.SearchGlobalRequest" not in tg.asked, (sent, tg.asked)
        assert await found(media="file") == ([31, 41], 0) and await found(limit=1) == ([31], 0)
        assert await found(since=(NOW - timedelta(days=1) - away).isoformat()) == ([31, 30], 0)
        assert await found(until=(NOW - timedelta(days=1) - away).isoformat()) == ([41, 40], 0)
        with patch.object(internal, "IN_TURN", 1):
            assert await found() == ([31, 30], 1)   # the one with the latest messages; that there is another is said
        for error, status in ((errors.ChannelPrivateError(None), 200), (errors.FloodWaitError(None, 300), None)):
            tg.fail = lambda name, r, error=error: error if name == "messages.SearchRequest" and utils.get_peer_id(r.peer) == TEAM else None
            if status:
                assert await found() == ([41, 40], 1), "one of them does not cost the answer"
            else:
                assert (await ask("/search", query="звіт")).status_code != 200
        tg.fail = heard
        # unread: what is hidden is not counted either
        r = (await ask("/unread")).json()
        assert {c["chat_id"] for c in r["chats"]} == {TEAM, OTHER} and not r["rest"]["chats"] and not r["muted"]["chats"] and not r["marked"], r
        # all of Telegram is not searched
        sent.clear()
        tg.asked.clear()
        for what in ("chats", "posts", "similar"):
            r = await ask("/public", what=what, query="@sklad", limit=10)
            assert r.status_code == 403 and "вибрані чати" in r.json()["error"] and not tg.asked, r.text
        # hidden while Telegram answers: not given. The owner shows one more: nothing to be afraid of
        real = Telegram.__call__
        for before, change, status in ((None, lambda: sight.choose(DB, [TEAM], "", False), 409), (None, lambda: sight.folder(DB, "РОБОТА", False), 409),
                                       (lambda: sight.only(DB, False), lambda: sight.only(DB, True), 409), (None, lambda: sight.choose(DB, [GROUP], "", True), 200),
                                       (None, lambda: sight.only(DB, False), 200)):
            await sight.only(DB, True)
            await sight.choose(DB, [TEAM], "", True)
            await sight.folder(DB, "Робота", True)
            if before:
                await before()

            async def changing(self, request, *a, **k):
                await change()
                return await real(self, request, *a, **k)
            with patch.object(Telegram, "__call__", changing):
                r = await ask("/history", chat=TEAM)
            assert r.status_code == status and (status == 200 or "звіт" not in r.text), r.text
        await sight.only(DB, True)
        await sight.choose(DB, [GROUP], "", False)
        # when it cannot be read what is chosen, nothing is given
        await DB.execute("ALTER TABLE chosen_only RENAME TO chosen_away")
        r = await ask("/history", chat=TEAM)
        assert r.status_code == 502 and "звіт" not in r.text, r.text
        await DB.execute("ALTER TABLE chosen_away RENAME TO chosen_only")

    # the owner takes a chat out of the folder in Telegram: a pass over many chats is not waited for, the next one looks at the folders first
    await agree(TEAM, OTHER)
    tg.filters[0].include_peers = [peer(GROUP)]
    await tg.raw(T.UpdateDialogFilter(id=2, filter=tg.filters[0]))
    col.peers = {TEAM: peer(TEAM)}
    tg.asked.clear()
    assert await col.poll_chats() is False and "messages.GetHistoryRequest" not in tg.asked, tg.asked
    await DB.execute("INSERT INTO chat_rules (chat_id, mode) VALUES ($1, 'include')", OLENA)
    await until_sleep(col.poll_loop())
    await agree(TEAM, GROUP)
    # it is about what agents see: a hidden chat is saved as before, for the owner's digest and alerts
    assert set(col.peers) == {OLENA} and await row(OLENA, 20) and not await DB.fetch("SELECT id FROM open_chats")
    # closed is above it; a group and what it became are one chat; Telegram's own chat is never seen
    await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", TEAM)
    await agree(GROUP)
    assert "закрив" in (await col.sight()).why(TEAM)
    await DB.execute("DELETE FROM closed_chats")
    await DB.execute("INSERT INTO state (key, value) VALUES ($1, $2)", f"migrated:{GROUP}", str(OTHER))
    await agree(TEAM, GROUP, OTHER)
    await DB.execute("DELETE FROM state WHERE key LIKE 'migrated:%'")
    await sight.choose(DB, [777000], "", True)
    assert "службові" in (await col.sight()).why(777000)
    await sight.folder(DB, "робота", False)
    await agree(TEAM)
    await sight.only(DB, False)
    await agree(*tg.dialogs)


async def media_search() -> None:
    """Only photos, only files: in a chat, in a topic and everywhere, with words or without them."""
    tg, col = await fresh(OLENA)
    col.all_peers = {c: peer(c) for c in (OLENA, TEAM)}
    tg.topics[TEAM] = [topic(1, "General"), topic(7, "Ціни")]
    tg.chats |= {OLENA: [message(OLENA, 1, "ціни"), message(OLENA, 2, "ціни", media=doc(9)), message(OLENA, 3, "", media=photo(3))],
                 TEAM: [message(TEAM, 4, "ціни", media=doc(9), **in_topic(7)), message(TEAM, 5, "ціни", **in_topic(7))]}
    async with served(col) as ask:
        for body, ids in (({"chat": OLENA, "query": "ціни", "media": "file"}, [2]), ({"chat": OLENA, "query": "", "media": "photo"}, [3]),
                          ({"query": "ціни", "media": "file"}, [4, 2]), ({"chat": TEAM, "topic": 7, "query": "", "media": "file"}, [4]), ({"chat": OLENA, "query": "ціни"}, [2, 1])):
            r = await ask("/search", **body)
            assert r.status_code == 200 and [m["msg_id"] for m in r.json()["messages"]] == ids, (body, r.text)
        assert (await ask("/search", chat=OLENA, query="", media="stars")).status_code == 400
        # up to a day, without words: Telegram itself would forget the day
        tg.chats[TEAM] = [message(TEAM, i, "", days=20 - i, media=doc(9), **in_topic(7)) for i in range(1, 16)]
        for body in ({"topic": 7}, {}):
            for days, ids in ((12.5, [7, 6]), (30, [])):
                r = await ask("/search", chat=TEAM, query="", media="file", limit=2, until=(NOW - timedelta(days=days)).isoformat(), **body)
                assert r.status_code == 200 and [m["msg_id"] for m in r.json()["messages"]] == ids, (body, days, r.text)


async def one_topic() -> None:
    """One topic of a forum, read and searched live: all of it, the answers inside it too, and nothing of the other topics."""
    tg, col = await fresh(OLENA)
    col.all_peers = {c: peer(c) for c in (OLENA, TEAM, OTHER, GROUP, 777000)}
    tg.topics[TEAM] = [topic(1, "General"), topic(7, "Ціни"), topic(8, "Склад")]
    tg.chats[TEAM] = [
        message(TEAM, 10, "ціна загальна"), message(TEAM, 11, "ціна перша", **in_topic(7)), message(TEAM, 12, "ціна складу", **in_topic(8)),
        message(TEAM, 13, "ціна у відповідь", **in_topic(7, 11)),
        message(TEAM, 14, "ціна про інший чат", **in_topic(7, 5000, reply_to_peer_id=T.PeerChannel(600))),
        message(TEAM, 15, "ціна у відповідь на загальну", reply_to=T.MessageReplyHeader(reply_to_msg_id=10))]
    async with served(col) as ask:
        async def got(path: str, **body) -> list[tuple]:
            r = await ask(path, chat=TEAM, **body)
            assert r.status_code == 200, (path, body, r.text)
            return [(m["msg_id"], m["reply_to"], m["topic_id"], m.get("topic")) for m in r.json()["messages"]]
        of_7, of_1 = [(14, None, 7, "Ціни"), (13, 11, 7, "Ціни"), (11, None, 7, "Ціни")], [(15, 10, None, None), (10, None, None, None)]
        for path, body in (("/history", {}), ("/search", {"query": "ціна"})):
            assert await got(path, topic=7, **body) == of_7 and await got(path, topic=1, **body) == of_1, path
            assert await got(path, topic=7, before_msg_id=13, **body) == of_7[2:] and await got(path, topic=7, limit=1, **body) == of_7[:1], path
            assert await got(path, topic=7, until=message(TEAM, 13).date.isoformat(), **body) == of_7[2:], path
            assert await got(path, topic=7, since=message(TEAM, 13).date.isoformat(), **body) == of_7[:2], path
        assert await got("/search", topic=7, query="відповідь") == of_7[1:2]
        # the names: of all the topics at once, for a while; those of a saved chat the server has in its table
        assert tg.asked.count("messages.GetForumTopicsRequest") == 1, tg.asked
        assert (await ask("/message", chat=TEAM, msg_id=12)).json()["message"]["topic"] == "Склад"
        found = (await ask("/search", query="ціна")).json()["messages"]
        assert {m["msg_id"]: m.get("topic") for m in found} == {10: None, 11: "Ціни", 12: "Склад", 13: "Ціни", 14: "Ціни", 15: None}, found
        assert sorted((await ask("/topics", chat=TEAM)).json()["topics"]) == [[1, "General"], [7, "Ціни"], [8, "Склад"]]
        for chat in (OTHER, GROUP, OLENA):   # no forums
            assert (await ask("/topics", chat=chat)).json()["topics"] == [], chat
        # a refusal to tell the names does not cost the messages
        async with served(col) as anew:
            tg.fail = lambda name, r: errors.FloodWaitError(r, 300) if name == "messages.GetForumTopicsRequest" else None
            assert [m.get("topic") for m in (await anew("/history", chat=TEAM, topic=7)).json()["messages"]] == [None] * 3
            tg.fail = lambda name, r: None
        # page after page nothing is lost and nothing comes twice
        tg.chats[TEAM] += [message(TEAM, i, "товар", **in_topic(7 + i % 2, *((11,) if i % 3 else ()))) for i in range(100, 700)]
        for path, body in (("/history", {}), ("/search", {"query": "товар"})):
            seen, before = [], None
            while page := await got(path, topic=8, limit=130, before_msg_id=before, **body):
                seen += [m[0] for m in page]
                before = seen[-1]
            assert [i for i in seen if i >= 100] == list(range(699, 100, -2)), (path, seen)
        # among a thousand matches of other topics the search in General stops, and says where
        tg.chats[TEAM] += [message(TEAM, i, "ціна", **in_topic(7)) for i in range(1000, 2500)]
        r = (await ask("/search", chat=TEAM, topic=1, query="ціна")).json()
        assert not r["messages"] and r["stopped_at"] == 1500, r
        r = (await ask("/search", chat=TEAM, topic=1, query="ціна", before_msg_id=1500)).json()
        assert [m["msg_id"] for m in r["messages"]] == [15, 10] and not r.get("stopped_at"), r
        # a closed chat has no topics for the agent either, and one closed while Telegram answers is not told of
        await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", TEAM)
        for path in ("/topics", "/history", "/search"):
            r = await ask(path, chat=TEAM, topic=7, query="ціна")
            assert r.status_code == 403 and "Ціни" not in r.text and "ціна" not in r.text, (path, r.text)
            assert (await ask(path, chat=777000, topic=1, query="ціна")).status_code == 403
        await DB.execute("DELETE FROM closed_chats")
        real = Telegram.__call__

        async def closing(self, request, *a, **k):
            res = await real(self, request, *a, **k)
            await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1) ON CONFLICT DO NOTHING", TEAM)
            return res
        with patch.object(Telegram, "__call__", closing):
            for path in ("/topics", "/history", "/search"):
                r = await ask(path, chat=TEAM, topic=7, query="ціна")
                assert r.status_code == 409 and "Ціни" not in r.text and "ціна" not in r.text, (path, r.text)
                await DB.execute("DELETE FROM closed_chats")
    # a saved forum: the same reply to another chat keeps its topic in the archive
    tg, col = await fresh(TEAM)
    tg.chats[TEAM] = [message(TEAM, 14, "ціна", **in_topic(7, 5000, reply_to_peer_id=T.PeerChannel(600)))]
    await col.catch_up(TEAM, peer(TEAM))
    assert tuple(await row(TEAM, 14, "reply_to, topic_id")) == (None, 7), await row(TEAM, 14)


async def unread_everywhere() -> None:
    """What the owner has not read: people, bots, groups with a mention, groups, channels, the latest first; what is muted, in
    the archive or did not fit is counted, what is closed is not there at all, and nothing is marked as read."""
    tg, col = await fresh()
    ivan, bot, news, muted, archived, safe, marked = 444, 333, -1000000000700, -1000000000800, -1000000000900, -1000000001000, -1000000001100
    tg.entities |= {ivan: T.User(id=ivan, first_name="Іван", access_hash=1), bot: T.User(id=bot, first_name="Бот", access_hash=1, bot=True),
                    **{c: T.Channel(id=utils.resolve_id(c)[0], title=title, photo=T.ChatPhotoEmpty(), access_hash=1, megagroup=c != news, date=NOW)
                       for c, title in ((news, "Новини"), (muted, "Тиха"), (archived, "Архів"), (safe, "Сейф"), (marked, "Позначена"))}}
    days = {ivan: 0.5, OLENA: 1, bot: 0, GROUP: 3, TEAM: 0.1, OTHER: 2, news: 0, muted: 0, archived: 0, safe: 0, marked: 0}
    first = {ivan: 100, bot: 200, GROUP: 300}   # outside channels the numbers are one row for the whole account
    tg.dialogs = [ME, *days]
    tg.chats = {ME: [], **{c: [message(c, first.get(c, 0) + i, f"слово {i}", days=d) for i in range(1, 31)] for c, d in days.items()}}
    tg.chats[GROUP].append(T.MessageService(id=331, peer_id=utils.get_peer(GROUP), date=NOW - timedelta(days=3), action=T.MessageActionPinMessage()))
    tg.chats[OTHER] = [message(OTHER, i, "м", days=2, **(in_topic((7, 8, 9)[i % 3]) if i > 10 else {})) for i in range(1, 101)]
    quiet = T.PeerNotifySettings(mute_until=NOW + timedelta(days=900))
    tg.unread = {c: {"unread_count": n, "read_inbox_max_id": first.get(c, 0) + 30 - n} for c, n in
                 ((ivan, 1), (OLENA, 20), (bot, 1), (TEAM, 3), (news, 30), (muted, 7), (archived, 2), (safe, 5))}
    tg.unread[GROUP] = {"unread_count": 2, "read_inbox_max_id": 329, "unread_mentions_count": 1}
    tg.unread[OTHER] = {"unread_count": 72, "read_inbox_max_id": 8}
    tg.unread[muted] |= {"notify_settings": quiet, "unread_mentions_count": 1}
    tg.unread[archived]["folder_id"] = 1
    tg.unread[marked] = {"unread_mark": True}
    tg.unread[TEAM]["notify_settings"] = T.PeerNotifySettings(mute_until=NOW - timedelta(days=1))   # it is over
    tg.topics[OTHER] = [topic(1, "General", unread_count=2, read_inbox_max_id=8, top_message=10),
                        topic(7, "Ціни", unread_count=30, read_inbox_max_id=12, top_message=99),
                        topic(8, "Склад", unread_count=30, read_inbox_max_id=12, top_message=100, notify_settings=quiet),
                        topic(9, "Прочитана", read_inbox_max_id=98, top_message=98), topic(10, "Опт", unread_count=10, top_message=50)]
    tg.entities[OTHER].forum = True
    await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", safe)
    async with served(col) as ask:
        async def unread(**body) -> tuple[dict, dict]:
            tg.asked.clear()
            r = await ask("/unread", **body)
            assert r.status_code == 200 and "Сейф" not in r.text and str(safe) not in r.text, r.text
            return r.json(), {c["chat_id"]: c for c in r.json()["chats"]}
        ids = lambda c: [m["msg_id"] for m in c["messages"]]   # noqa: E731
        r, chats = await unread(limit=10)
        assert list(chats) == [ivan, OLENA, bot, GROUP, TEAM, OTHER, news], list(chats)
        assert [(c["title"], c["kind"], c["unread"], c["mentions"]) for c in list(chats.values())[1:5]] == [
            ("Олена", "user", 20, 0), ("Бот", "bot", 1, 0), ("Група", "group", 2, 1), ("Команда", "supergroup", 3, 0)], chats
        assert ids(chats[OLENA]) == list(range(21, 31)) and chats[OLENA]["earlier"] == 10 and chats[news]["earlier"] == 20, chats[OLENA]
        assert ids(chats[ivan]) == [130] and not chats[ivan]["earlier"] and ids(chats[TEAM]) == [28, 29, 30], chats[ivan]
        assert [(m["text"], m["media"]) for m in chats[GROUP]["messages"]] == [("слово 30", None), ("", "подія чату")], chats[GROUP]
        # a forum by its topics, the latest first; a muted one is only counted
        shown = [(t["id"], t["title"], t["unread"], ids(t), t["earlier"]) for t in chats[OTHER]["topics"]]
        assert shown == [(7, "Ціни", 30, [93, 96, 99], 27), (10, "Опт", 10, [], 0), (1, "General", 2, [9, 10], 0)], shown
        assert chats[OTHER]["rest"] == [[8, "Склад", 30]], chats[OTHER]
        assert r["muted"] == {"chats": 2, "messages": 9, "first": [
            {"chat_id": c, "title": t, "kind": "supergroup", "unread": n, "mentions": m}
            for c, t, n, m in ((muted, "Тиха", 7, 1), (archived, "Архів", 2, 0))]}, r["muted"]
        assert [c["title"] for c in r["marked"]] == ["Позначена"] and r["rest"]["chats"] == 0 and r["since"] is None, r
        count = lambda name: tg.asked.count(f"messages.{name}Request")   # noqa: E731
        asked = [count(x) for x in ("GetDialogs", "GetHistory", "GetForumTopics", "GetReplies")]
        assert asked == [1, 6, 1, 3] and len(tg.asked) == 11, tg.asked
        # less of it: the first ones, and the rest is counted with what it is called
        r, chats = await unread(chats=2, limit=1)
        assert list(chats) == [ivan, OLENA] and ids(chats[OLENA]) == [30] and chats[OLENA]["earlier"] == 19, r
        assert (r["rest"]["chats"], r["rest"]["messages"]) == (5, 108), r["rest"]
        assert [c["title"] for c in r["rest"]["first"]] == ["Бот", "Група", "Команда", "Сусіди", "Новини"], r["rest"]
        r, chats = await unread(chats=30, include_muted=True)
        assert set(chats) == {ivan, OLENA, bot, GROUP, TEAM, OTHER, news, muted, archived} and r["muted"]["chats"] == 0, list(chats)
        assert list(chats)[3:5] == [muted, GROUP] and 8 in [t["id"] for t in chats[OTHER]["topics"]], list(chats)
        # one chat, a muted one too: nobody else is asked for
        for chat in (muted, OLENA, OTHER):
            r, chats = await unread(chat=chat, limit=50)
            assert list(chats) == [chat] and count("GetDialogs") == 0 and count("GetPeerDialogs") == 1 and len(tg.asked) <= 10, tg.asked
        assert not chats[OTHER]["rest"] and [len((await unread(chat=c))[0]["marked"]) for c in (marked, ME)] == [1, 0] and not r["marked"], r
        col.all_peers[777000] = peer(777000)
        assert [(await ask("/unread", chat=c)).status_code for c in (safe, 777000)] == [403, 403]
        assert "older" not in chats[OTHER], chats[OTHER]
        # the topics of a big forum are not all looked at: what is unread in the oldest is told as a number
        few, tg.unread[OTHER]["unread_count"] = tg.topics[OTHER], 77
        tg.topics[OTHER] = few + [topic(i, f"Стара {i}", unread_count=5 * (i == 1010), top_message=1) for i in range(1000, 1250)]
        r, chats = await unread(chat=OTHER)
        assert chats[OTHER]["older"] == 5 and count("GetForumTopics") == 2, (chats[OTHER], tg.asked)
        tg.topics[OTHER], tg.unread[OTHER]["unread_count"] = few, 72
        # many topics made long ago and all alive: the next page goes by the last messages, and a page may be a short one
        alive = OTHER - 1
        tg.entities[alive] = T.Channel(id=utils.resolve_id(alive)[0], title="Жвавий", photo=T.ChatPhotoEmpty(), access_hash=1, megagroup=True, forum=True, date=NOW)
        tg.chats[alive] = [message(alive, i, f"т{i}", days=(400 - i) / 1000, **in_topic(1000 + i)) for i in range(1, 151)]
        tg.topics[alive] = [topic(1000 + i, f"Жива {i}", unread_count=1, top_message=i, date=NOW - timedelta(days=900)) for i in range(1, 151)]
        tg.unread[alive], tg.dialogs, col.all_peers[alive] = {"unread_count": 150}, [*tg.dialogs, alive], peer(alive)
        for tg.page in (100, 40):
            r, chats = await unread(chat=alive)
            assert len(chats[alive]["topics"]) + len(chats[alive]["rest"]) == (150 if tg.page == 100 else 80), chats[alive]["rest"]
            assert chats[alive].get("older") == (None if tg.page == 100 else 70), chats[alive]
        tg.page = 100
        r = await ask("/history", chat=alive, limit=5, topic=1003)
        assert r.status_code == 200, r.text
        tg.dialogs.remove(alive)
        del tg.entities[alive], tg.chats[alive], tg.topics[alive], tg.unread[alive], col.all_peers[alive]
        # a chat the account is no longer in, or one Telegram does not want to tell of now, is not a chat with nothing unread
        there = tg.entities[TEAM]
        for gone in (T.ChannelForbidden(id=there.id, access_hash=1, title="Команда"), T.Channel(id=there.id, title="Команда", photo=T.ChatPhotoEmpty(),
                                                                                               access_hash=1, megagroup=True, left=True, date=NOW)):
            tg.entities[TEAM] = gone
            r = await ask("/unread", chat=TEAM)
            assert r.status_code == 400 and "немає в цьому чаті" in r.json()["error"], r.json()
        tg.entities[TEAM] = there
        tg.fail = lambda name, q: errors.FloodWaitError(q, 300) if name == "messages.GetPeerDialogsRequest" else None
        r = await ask("/unread", chat=TEAM)
        assert r.status_code == 502 and "зачекати" in r.json()["error"], r.json()
        # what cannot be read says so itself, the others are there
        tg.fail = lambda name, q: (errors.ChannelPrivateError(q) if getattr(q, "peer", None) == peer(TEAM) else errors.FloodWaitError(q, 28)
                                   if name == "messages.GetForumTopicsRequest" else None)
        r, chats = await unread()
        assert (chats[TEAM]["error"], chats[OTHER]["error"]) == ("ChannelPrivateError", "Telegram просить зачекати 28 с") and ids(chats[OLENA]), chats
        tg.fail = lambda name, q: None
        # only the latest dialogs are looked at; older ones are known from the list the collector keeps, if it is not too old
        for c, title, n in ((news, "Новини", 4), (safe, "Сейф", 4), (TEAM, "Команда", 0)):
            await DB.execute("INSERT INTO dialogs (id, title, kind, unread) VALUES ($1, $2, 'supergroup', $3)", c, title, n)
        col.all_peers = {c: peer(c) for c in tg.dialogs}
        with patch.object(internal, "NEWEST", 4):
            col.dialogs_at = datetime.now(timezone.utc)
            r, chats = await unread()
            assert list(chats) == [ivan, OLENA, bot, news] and r["since"] is None, (list(chats), r["since"])
            col.dialogs_at = NOW - timedelta(days=5)
            r, chats = await unread()
            assert list(chats) == [ivan, OLENA, bot, news] and r["since"] == tg.chats[OLENA][-1].date.isoformat(), r["since"]
            col.dialogs_at = datetime.now(timezone.utc)
            tg.fail = lambda name, q: errors.ChannelPrivateError(q) if getattr(q, "peer", None) == peer(news) else None
            r, chats = await unread()
            assert list(chats) == [ivan, OLENA, bot] and r["since"], r


async def program(*args: str, until: str = "", **env) -> tuple[int, str]:
    """python -m reader ..., with nothing to read from; stopped as the supervisor does it once it has said `until`."""
    p = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "reader", *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=os.environ | {"PYTHONUNBUFFERED": "1", "HOME": tempfile.gettempdir()} | env,
        **({"user": 10002, "group": 10002} if os.geteuid() == 0 else {}))   # root may write anywhere

    async def read() -> str:
        out = ""
        async for line in p.stdout:
            out += line.decode()
            if until and until in out and p.returncode is None:
                p.send_signal(signal.SIGTERM)
        return out
    out = await asyncio.wait_for(read(), 30)
    return await p.wait(), out


async def whose_log() -> None:
    """All accounts write to one log: every line of the process says which it is."""
    await fresh()
    await second_account()
    _, out = await program("collect-account", "2", until="not logged in", KEY_DIR=tempfile.mkdtemp())
    # not only those of the collector itself: a library may have something to say too
    lines = [x for x in out.splitlines() if " ERROR " in x or " INFO " in x]
    assert len(lines) >= 2 and all(re.search(r" (ERROR|INFO) [\w.]+\[2\]: ", x) for x in lines), out


async def login_folder() -> None:
    """The folder for the session belongs to another user: said before the owner types his number and code, not after."""
    keys, data = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
    crypto.generate_keypair(keys)
    keys.chmod(0o755)
    data.chmod(0o555)
    code, out = await program("login", KEY_DIR=str(keys), SESSION_FILE=str(data / "session"))
    assert code == 1 and "chown 10002:10002 data" in out and "API ID" not in out and "Traceback" not in out, out
    code, out = await program("login", KEY_DIR=str(keys), SESSION_FILE=str(data / "new" / "session"))
    assert code == 1 and "chown" in out and "API ID" not in out and "Traceback" not in out, out
    data.chmod(0o777)
    _, out = await program("login", KEY_DIR=str(keys), SESSION_FILE=str(data / "session"))
    assert "API ID" in out and "chown" not in out, out


# ---------- writing ----------
async def written(*chats: int, level: str = "send"):
    """A Telegram with these chats, the level of writing set, and the writer of its collector."""
    tg, col = await fresh(*chats)
    tg.dialogs = [*chats, ME]
    tg.chats |= {c: [message(c, 5 + i, f"слово {c}")] for i, c in enumerate(chats)}
    tg.chats[ME] = []
    await col.sync_dialogs()
    await permits.set_level(DB, level)
    return tg, col, writes.Writer(col, ME, 1)


def failing(tg, name: str, error: Exception, times: int = 1, taken: bool = False) -> None:
    """So many requests of the kind are answered with an error; taken: and Telegram has done what was asked all the same."""
    left = times

    def fail(asked, r):
        nonlocal left
        if asked == name and left:
            left -= 1
            if taken:
                getattr(tg, name.replace(".", "_"))(r)
            return error
    tg.fail = fail


LOST_ON_THE_WAY = (errors.RpcCallFailError(None), errors.TimedOutError(None, "Timeout"))


async def refused(call, *words: str) -> str:
    try:
        r = await call
    except (PermissionError, ValueError) as e:
        assert all(w in str(e) for w in words), (words, str(e))
        return str(e)
    raise AssertionError(f"not refused: {r}")


async def write_guard() -> None:
    """A request that changes something passes the client only as the very object that was permitted, and at the level of notes only
    to where nobody else looks, not even at a page behind an address."""
    client = collect.ReadOnlyClient(StringSession(""), 1, "x")

    async def passes(request, *permit) -> bool:
        token = collect.permit.set(permit or None)
        try:
            with patch.object(collect.TelegramClient, "_call", lambda *_a, **_k: asyncio.sleep(0)):
                await client._call(None, request)
            return True
        except PermissionError:
            return False
        finally:
            collect.permit.reset(token)
    # nothing is paid for, permitted or not
    paid = functions.channels.SearchPostsRequest(0, T.InputPeerEmpty(), 0, 1, query="x", allow_paid_stars=1)
    gift = functions.messages.SendMessageRequest(peer(OLENA), "x", allow_paid_stars=1)
    assert not await passes(paid) and not await passes([paid]) and not await passes(gift, gift, "send")
    paid.allow_paid_stars = gift.allow_paid_stars = None
    assert await passes(paid) and await passes(gift, gift, "send")
    F, me, other = functions, T.InputPeerSelf(), peer(OLENA)
    quiet = [F.messages.SaveDraftRequest(other, "x"), F.messages.SendMessageRequest(me, "x", no_webpage=True), F.messages.ForwardMessagesRequest(other, [1], me),
             F.messages.UpdateDialogFilterRequest(2), F.folders.EditPeerFoldersRequest([]),
             F.account.UpdateNotifySettingsRequest(T.InputNotifyPeer(other), T.InputPeerNotifySettings()), F.messages.DeleteMessagesRequest([1], revoke=False)]
    loud = [F.messages.SendMessageRequest(other, "x"), F.messages.SendMessageRequest(me, "x"), F.messages.ForwardMessagesRequest(me, [1], other),
            F.messages.EditMessageRequest(other, 1, message="x"),
            F.messages.DeleteMessagesRequest([1], revoke=True), F.channels.DeleteMessagesRequest(peer(TEAM), [1]), F.messages.SendReactionRequest(other, 1),
            F.messages.ReadHistoryRequest(other, 1), F.channels.ReadHistoryRequest(peer(TEAM), 1), F.messages.ReadDiscussionRequest(peer(TEAM), 1, 1),
            F.messages.SendMediaRequest(other, T.InputMediaEmpty(), "x"), F.messages.SendMediaRequest(me, T.InputMediaEmpty(), "x"), F.upload.SaveFilePartRequest(1, 0, b"x"),
            F.messages.DeleteScheduledMessagesRequest(other, [1])]
    for r in quiet + loud:
        assert not await passes(r) and await passes(r, r, "send"), r
        assert await passes(r, r, "self") == (r in quiet), r
        assert not await passes(F.messages.SendMessageRequest(other, "x"), r, "send"), "another object of the same words"
        assert not await passes([r], r, "off"), r
    for r in (F.messages.DeleteHistoryRequest(other, 1), F.account.UpdateProfileRequest("x"), F.channels.LeaveChannelRequest(peer(TEAM)),
              F.channels.EditBannedRequest(peer(TEAM), other, T.ChatBannedRights(until_date=None)), F.contacts.BlockRequest(other),
              F.channels.DeleteHistoryRequest(peer(TEAM), 1), F.messages.SendMultiMediaRequest(other, []), F.upload.SaveBigFilePartRequest(1, 0, 1, b"x"),
              F.auth.LogOutRequest(), F.messages.SendScheduledMessagesRequest(other, [1])):
        assert not await passes(r, r, "send"), r
    # the words of a voice message are asked for by a permit of their own, and nothing else passes by it
    voice = F.messages.TranscribeAudioRequest(other, 1)
    assert await passes(voice, voice, "hear") and not await passes(voice) and not await passes(voice, voice, "self") and not await passes(voice, voice, "send")
    assert not await passes(F.messages.TranscribeAudioRequest(other, 1), voice, "hear") and not await passes([voice], voice, "hear")
    for r in quiet + loud:
        assert not await passes(r, r, "hear"), r


async def write_sent_once() -> None:
    """The library repeats a request by itself when something fails inside Telegram, and hides what failed: not one that changes something."""
    client, sent = collect.ReadOnlyClient(StringSession(""), 1, "x"), []

    def send(request, ordered=False):
        sent.append(request)
        future = asyncio.get_running_loop().create_future()
        future.set_exception(errors.RpcCallFailError(request))
        return future
    note = functions.messages.SendMessageRequest(T.InputPeerSelf(), "x", no_webpage=True)

    async def no_pause(_seconds):
        pass
    with patch.object(collect.asyncio, "sleep", no_pause):
        try:
            await client._call(SimpleNamespace(send=send), functions.messages.GetDialogFiltersRequest())
            raise AssertionError("answered")
        except ValueError:
            assert len(sent) > 1, "what only reads is asked again"
        sent.clear()
        token = collect.permit.set((note, "self"))
        try:
            await client._call(SimpleNamespace(send=send), note)
            raise AssertionError("answered")
        except errors.ServerError:
            assert sent == [note], sent
        finally:
            collect.permit.reset(token)


async def write_for_oneself() -> None:
    """Notes, drafts, archive, sound, folders: done at once, told in the journal, and taken back one by one."""
    tg, col, w = await written(OLENA, TEAM, level="self")
    title = T.TextWithEntities
    tg.filters = [T.DialogFilterDefault(), T.DialogFilter(id=2, title=title("Робота", []), pinned_peers=[], include_peers=[peer(TEAM)], exclude_peers=[]),
                  T.DialogFilter(id=3, title=title("Групи", []), pinned_peers=[], include_peers=[], exclude_peers=[], groups=True),
                  T.DialogFilterChatlist(id=4, title=title("Спільна", []), pinned_peers=[], include_peers=[peer(TEAM)])]

    async def dialog(chat: int):
        return (await col.dialogs_of([peer(chat)]))[0]

    async def inside(name: str) -> set[int]:
        await col.sync_dialogs()
        return {r["id"] for r in await DB.fetch("SELECT id, folders FROM dialogs") if name in r["folders"]}

    async def back(r: dict) -> None:
        assert await w.undo(r["change"])
        assert await w.undo(r["change"]) == ""
    note = await w.act({"action": "note", "text": " купити каву https://кава.example/?від=мене "})
    [one] = tg.chats[ME]
    assert one.message == "купити каву https://кава.example/?від=мене" and one.media is None and note["msg_id"] == one.id, one
    await back(note)
    assert tg.chats[ME] == [] and tg.chats[OLENA], "only the note"
    # a draft in a chat; one that the owner has begun is not lost
    first = await w.act({"action": "draft", "chat": OLENA, "text": "Добрий день", "reply_to": 5})
    assert (await dialog(OLENA)).dialog.draft.message == "Добрий день" and (await dialog(OLENA)).dialog.draft.reply_to.reply_to_msg_id == 5
    assert (await dialog(OLENA)).dialog.draft.no_webpage
    await refused(w.act({"action": "draft", "chat": OLENA, "text": "Інше"}), "Добрий день", "replace")
    second = await w.act({"action": "draft", "chat": OLENA, "text": "Інше", "replace": True})
    await refused(w.undo(first["change"]), "змінилось")
    await back(second)
    draft = (await dialog(OLENA)).dialog.draft
    assert (draft.message, draft.reply_to.reply_to_msg_id) == ("Добрий день", 5)
    assert (await w.act({"action": "draft", "chat": OLENA, "text": "Добрий день", "reply_to": 5}))["change"] is None, "it is so already"
    await w.act({"action": "draft", "chat": OLENA, "text": "", "replace": True})
    assert isinstance((await dialog(OLENA)).dialog.draft, T.DraftMessageEmpty)
    # in a topic of a forum
    tg.topics[TEAM] = [topic(1, "General"), topic(7, "Ціни")]
    of_topic = await w.act({"action": "draft", "chat": TEAM, "topic": 7, "text": "про ціни"})
    assert tg.topics[TEAM][1].draft.message == "про ціни" and tg.topics[TEAM][1].draft.reply_to.top_msg_id == 7
    await back(of_topic)
    await refused(w.act({"action": "draft", "chat": TEAM, "topic": 99, "text": "х"}), "тем")
    # archive and sound; what else the owner set for the chat stays
    archived = await w.act({"action": "archive", "chat": OLENA})
    assert (await dialog(OLENA)).archived and (await w.act({"action": "archive", "chat": OLENA}))["change"] is None
    await back(archived)
    assert not (await dialog(OLENA)).archived
    tg.unread[OLENA]["notify_settings"] = T.PeerNotifySettings(silent=True, show_previews=False)
    muted = await w.act({"action": "mute", "chat": OLENA, "hours": 2.0})   # so it comes from the tool
    assert "без звуку на 2 год" in muted["text"], muted
    n = (await dialog(OLENA)).dialog.notify_settings
    assert timedelta(hours=1.9) < n.mute_until - datetime.now(timezone.utc) < timedelta(hours=2.1) and n.silent and n.show_previews is False, n
    await back(muted)
    assert (await dialog(OLENA)).dialog.notify_settings.mute_until is None, "by its kind, as it was"
    # the sound of a chat may be on by its own word, or go by that of all the chats of its kind, muted for one: three states, not two
    on = await w.act({"action": "unmute", "chat": OLENA})
    assert on["change"] and (await dialog(OLENA)).dialog.notify_settings.mute_until.year == 1970
    assert (await w.act({"action": "unmute", "chat": OLENA}))["change"] is None
    for hours in (0, -1.0, 8761, float("nan")):   # one that is over would be told to the owner as a quiet chat
        await refused(w.act({"action": "mute", "chat": OLENA, "hours": hours}), "unmute")
    forever = await w.act({"action": "mute", "chat": OLENA})
    assert (await dialog(OLENA)).dialog.notify_settings.mute_until.year == 2038
    await back(forever)
    assert (await dialog(OLENA)).dialog.notify_settings.mute_until.year == 1970
    await back(on)
    assert (await dialog(OLENA)).dialog.notify_settings.mute_until is None
    # folders: by list, by kind of chat, never one shared with others, never the last chat of one
    assert await inside("Робота") == {TEAM} and await inside("Групи") == {TEAM}
    added = await w.act({"action": "add_to_folder", "chat": OLENA, "folder": "робота"})
    assert await inside("Робота") == {TEAM, OLENA}
    await back(added)
    assert await inside("Робота") == {TEAM}
    out = await w.act({"action": "remove_from_folder", "chat": TEAM, "folder": "Групи"})
    assert await inside("Групи") == set() and [utils.get_peer_id(p) for p in tg.filters[2].exclude_peers] == [TEAM]
    await back(out)
    assert await inside("Групи") == {TEAM} and not tg.filters[2].exclude_peers
    await refused(w.act({"action": "remove_from_folder", "chat": TEAM, "folder": "Робота"}), "останній")
    assert await inside("Робота") == {TEAM}
    await refused(w.act({"action": "add_to_folder", "chat": OLENA, "folder": "Спільна"}), "спільна")
    await refused(w.act({"action": "add_to_folder", "chat": OLENA, "folder": "Нема"}), "Робота", "Групи")
    # one pinned there comes back pinned, at its place
    tg.filters[1].pinned_peers, tg.filters[1].include_peers = [peer(OTHER), peer(TEAM), peer(GROUP)], [peer(OLENA)]
    out = await w.act({"action": "remove_from_folder", "chat": TEAM, "folder": "Робота"})
    assert [utils.get_peer_id(p) for p in tg.filters[1].pinned_peers] == [OTHER, GROUP]
    await back(out)
    assert [[utils.get_peer_id(p) for p in x] for x in (tg.filters[1].pinned_peers, tg.filters[1].include_peers)] == [[OTHER, TEAM, GROUP], [OLENA]], tg.filters[1]
    # a message kept for oneself
    kept = await w.act({"action": "forward", "chat": OLENA, "msg_id": 5})
    assert [m.message for m in tg.chats[ME]] == [f"слово {OLENA}"]
    assert await DB.fetchval("SELECT chat_id FROM audit WHERE id = $1", kept["change"]) == OLENA, "hidden from the agent with that chat, once it is closed"
    await back(kept)
    assert tg.chats[ME] == [] and len(tg.chats[OLENA]) == 1
    await refused(w.act({"action": "forward", "chat": OLENA, "msg_id": 404}), "немає")
    # the journal: made by the agent, so the bot tells of it; nothing went to anybody
    assert await DB.fetchval("SELECT count(*) FROM audit WHERE made_by <> 'agent' OR sent_at IS NOT NULL OR account_id <> 1 OR kind <> 'telegram'") == 0
    assert all(collect.request_name(r) in collect.QUIET or isinstance(getattr(r, "peer", None) or getattr(r, "to_peer", None), T.InputPeerSelf)
               or r.revoke is False for r in tg.wrote), tg.wrote
    for action in ("read", "send", "delete", "", None):
        await refused(w.act({"action": action, "chat": OLENA, "text": "x"}))


async def write_brings_back_whole() -> None:
    """What the owner had written comes back as it looked: bold, a person without a @name, a reply, a file in the draft."""
    tg, col, w = await written(OLENA)
    bold, person = T.MessageEntityBold(0, 3), T.MessageEntityMentionName(4, 5, OLENA)
    for own in (T.DraftMessage(message="Так Олено", date=NOW, entities=[bold, person], reply_to=T.InputReplyToMessage(5)),
                T.DraftMessage(message="", date=NOW, reply_to=T.InputReplyToMessage(5)),
                T.DraftMessage(message="", date=NOW, media=T.InputMediaPhoto(T.InputPhoto(1, 2, b"")))):
        tg.unread[OLENA] = {"draft": own}
        await refused(w.act({"action": "draft", "chat": OLENA, "text": "Інше"}), "replace")   # it is one, though maybe without a word
        r = await w.act({"action": "draft", "chat": OLENA, "text": "Інше", "replace": True})
        assert tg.unread[OLENA]["draft"].message == "Інше" and not tg.unread[OLENA]["draft"].entities
        await w.undo(r["change"])
        got = tg.unread[OLENA]["draft"]
        assert (got.message, got.entities or None, got.reply_to, bytes(got.media or b"")) == (own.message, own.entities, own.reply_to, bytes(own.media or b"")), got
    # a draft or a message laid out as a page could not be put back: it is not written over
    page = T.RichMessage([T.PageBlockTitle(T.TextPlain("Звіт"))], [], [])
    tg.unread[OLENA] = {"draft": T.DraftMessage(message="", date=NOW, rich_message=page)}
    had = len(tg.wrote)
    for text in ("Інше", ""):
        await refused(w.act({"action": "draft", "chat": OLENA, "text": text, "replace": True}), "як сторінка")
    tg.chats[OLENA].append(message(OLENA, 9, out=True, rich_message=page))
    n = await approved(tg, "edit", OLENA, msg_id=9, text="Інше")
    await w.answer()
    assert (await ended(n))[0] == "failed" and "як сторінка" in (await ended(n))[1] and len(tg.wrote) == had, await ended(n)
    # the page or the picture stands under the words, by the owner's wish
    mine = T.Message(id=6, peer_id=T.PeerUser(OLENA), date=NOW, message="Так Олено, https://своє.example", out=True, entities=[bold, person],
                     media=T.MessageMediaWebPage(T.WebPageEmpty(id=1)), invert_media=True)
    tg.chats[OLENA].append(mine)
    n = await approved(tg, "edit", OLENA, msg_id=6, text="Ні")
    await w.answer()
    assert (await ended(n))[0] == "done" and mine.message == "Ні" and not mine.entities and mine.invert_media, await ended(n)
    await w.undo(await DB.fetchval("SELECT max(id) FROM audit"), owner=True)
    assert mine.message == "Так Олено, https://своє.example" and mine.entities == [bold, person] and mine.media and mine.invert_media, mine
    # the same words without what was under them are not the same message; the marks Telegram puts there by itself are no difference
    n = await approved(tg, "edit", OLENA, msg_id=6, text=mine.message)
    await w.answer()
    assert (await ended(n))[0] == "done" and not mine.entities and not mine.media, mine
    await w.undo(await DB.fetchval("SELECT max(id) FROM audit"), owner=True)
    plain = message(OLENA, 8, "пиши на https://своє.example", out=True, entities=[T.MessageEntityUrl(8, 20)])
    tg.chats[OLENA].append(plain)
    n, had = await approved(tg, "edit", OLENA, msg_id=8, text=plain.message), len(tg.wrote)
    await w.answer()
    assert (await ended(n))[0] == "done" and len(tg.wrote) == had, await ended(n)
    # kept by an older version of the library, which this one cannot read: the words come back at least
    await DB.execute("UPDATE audit SET was = $1 WHERE undone_at IS NULL", json.dumps({"text": "Слова", "plain": True, "raw": {"entities": ["AAAA"], "page": False, "above": False}}))
    await w.undo(await DB.fetchval("SELECT max(id) FROM audit WHERE undone_at IS NULL AND ref LIKE '%\"text\"%'"), owner=True)
    assert mine.message == "Слова" and not mine.entities


async def write_formatted() -> None:
    """Marks become formatting only where that is asked for, and the same whatever way it goes: confirmed, at once, a new text, a draft.
    What was before comes back, and other formatting is another text."""
    tg, col, w = await written(OLENA, TEAM)
    A = "https://shop.example/a_b"
    source, text = f"\U0001f389 **Ціни** і [тут *все*]({A})", "\U0001f389 Ціни і тут все"
    formatted = [T.MessageEntityBold(3, 4), T.MessageEntityTextUrl(10, 7, A), T.MessageEntityItalic(14, 3)]
    n = await approved(tg, "send", OLENA, text=source, markdown=True)
    as_is = await approved(tg, "send", OLENA, text=source)
    assert await w.answer() and (await ended(n))[0] == (await ended(as_is))[0] == "done", await ended(n)
    assert [(m.message, m.entities) for m in tg.chats[OLENA][1:]] == [(text, formatted), (source, [])], tg.chats[OLENA]
    # what a tool would have refused comes from somebody who has taken over their server: nothing goes
    for more in ({"text": "[тут](https://ма\u0433азин.example)", "markdown": True}, {"text": "так", "markdown": "так"}):
        n, had = await approved(tg, "send", OLENA, **more), len(tg.wrote)
        await w.answer()
        assert await ended(n) == ("failed", confirm.BROKEN) and len(tg.wrote) == had, await ended(n)

    await permits.allow(DB, TEAM, "", True)

    async def told(r: dict) -> str:
        return await DB.fetchval("SELECT text FROM audit WHERE id = $1", r["change"])
    r = await w.act({"action": "send", "chat": TEAM, "text": source, "markdown": True})
    assert (tg.chats[TEAM][-1].message, tg.chats[TEAM][-1].entities) == (text, formatted)
    assert f'"[посилання: {A}] {text}"' in await told(r), "nobody has confirmed where the words lead"
    assert await w.act({"action": "undo", "change": r["change"]}) and len(tg.chats[TEAM]) == 1

    mine = tg.chats[TEAM][0]
    mine.out, mine.entities, before = True, [T.MessageEntitySpoiler(0, 5)], mine.message
    change = {"action": "edit", "chat": TEAM, "msg_id": mine.id, "text": source, "markdown": True}
    r = await w.act(change)
    assert (mine.message, mine.entities) == (text, formatted) and A in await told(r), mine
    # Telegram gives it back in pieces, in another order, with a mark of its own: it is so already
    mine.entities = [T.MessageEntityItalic(14, 3), T.MessageEntityHashtag(0, 2), T.MessageEntityBold(3, 1), T.MessageEntityBold(4, 3), T.MessageEntityTextUrl(10, 7, A.replace("shop", "Shop"))]
    assert (await w.act(change))["change"] is None
    assert await w.act({"action": "undo", "change": r["change"]}) and (mine.message, mine.entities) == (before, [T.MessageEntitySpoiler(0, 5)]), mine
    r = await w.act(change)
    mine.entities = [*formatted[:1], T.MessageEntityTextUrl(10, 7, "https://other.example/"), *formatted[2:]]   # the owner has mended the address
    await refused(w.act({"action": "undo", "change": r["change"]}), "змінилось")
    n = await approved(tg, "edit", TEAM, msg_id=mine.id, text="**Ціни**", markdown=True)
    await w.answer()
    assert (await ended(n))[0] == "done" and (mine.message, mine.entities) == ("Ціни", [T.MessageEntityBold(0, 4)]), (await ended(n), mine)

    # in the input field nobody sees where words lead: the address stands beside them
    draft = {"action": "draft", "chat": OLENA, "text": source, "markdown": True, "reply_to": 5}
    r = await w.act(draft)
    got = tg.unread[OLENA]["draft"]
    assert (got.message, got.entities, got.no_webpage) == (f"{text} ({A})", [formatted[0], formatted[2]], True) and got.reply_to.reply_to_msg_id == 5, got
    assert (await w.act(draft))["change"] is None
    await refused(w.act({**draft, "text": got.message, "markdown": False}), "replace")
    assert await w.act({"action": "undo", "change": r["change"]}) and isinstance(tg.unread[OLENA]["draft"], T.DraftMessageEmpty)
    tg.unread[OLENA] = {"draft": T.DraftMessage(message="Своє", date=NOW, entities=[T.MessageEntityBold(0, 4)])}
    r = await w.act({**draft, "replace": True})
    assert await w.act({"action": "undo", "change": r["change"]}) and tg.unread[OLENA]["draft"].entities == [T.MessageEntityBold(0, 4)]


PDF, PNG = b"%PDF-1.7\n" + bytes(range(256)) * 2100, b"\x89PNG\r\n\x1a\n" + bytes(range(256))   # the first is two requests long


async def held(data: bytes, name: str, picture: bool = False) -> dict:
    """What is said of a file that a tool has put there."""
    return outgoing.about(name, await outgoing.keep(DB, data), picture)


async def rows_held() -> list:
    return [r["size"] for r in await DB.fetch("SELECT size FROM outgoing ORDER BY size")]


async def write_files() -> None:
    """A file goes whole and once, and only the one the owner was told of; its bytes are not kept longer than its request."""
    tg, col, w = await written(OLENA, TEAM)
    tg.topics[TEAM] = [topic(1, "General"), topic(7, "Ціни")]
    n = await approved(tg, "send", TEAM, text="**Ціни**", markdown=True, reply_to=tg.chats[TEAM][0].id, topic=7, topic_title="Ціни", **await held(PDF, "ціни.pdf"))
    waiting = await DB.fetchval("INSERT INTO requests (account_id, kind, payload) VALUES (1, 'send', $1) RETURNING id", json.dumps(await held(PDF, "ціни.pdf")))
    assert await w.answer() and (await ended(n))[0] == "done", await ended(n)
    sent, new = tg.wrote[-1], tg.chats[TEAM][-1]
    assert tg.files[new.id] == PDF and (new.file.name, new.file.size, new.message, new.entities) == ("ціни.pdf", len(PDF), "Ціни", [T.MessageEntityBold(0, 4)]), new
    assert (new.reply_to.reply_to_msg_id, new.reply_to.reply_to_top_id, sent.media.force_file, sent.media.mime_type) == (tg.chats[TEAM][0].id, 7, True, "application/pdf"), sent
    assert len(tg.wrote) == 3 and len(w.made[True]) == 1, "a part of a file is no change"
    assert await rows_held() == [len(PDF)], "another request waits with this very file"
    await DB.execute("UPDATE requests SET status = 'declined' WHERE id = $1", waiting)
    n = await approved(tg, "send", OLENA, text="", **await held(PNG, "графік.png", True))
    assert await w.answer() and (await ended(n))[0] == "done", await ended(n)
    new = tg.chats[OLENA][-1]
    assert isinstance(new.media, T.MessageMediaPhoto) and tg.files[new.id] == PNG and tg.wrote[-1].media.file.name == "picture.png" and new.message == "", new
    assert await rows_held() == [len(PDF)] and await w.undo(await DB.fetchval("SELECT max(id) FROM audit"), owner=True) and len(tg.chats[OLENA]) == 1

    # it is not what he was told of: other bytes, or other words about them
    async def none(p: dict, why: str) -> None:
        n, had = await approved(tg, "send", OLENA, text="так", **p), len(tg.wrote)
        await w.answer()
        status, result = await ended(n)
        assert status == "failed" and why in result and len(tg.wrote) == had, (p, status, result)
    csv = b"name;price\nA;1\n"
    good = await held(csv, "a.csv")
    for more in ({"head": "зовсім інше"}, {"size": 5}, {"looks": "pdf", "head": ""}, {"sha256": "0" * 64}):
        await outgoing.keep(DB, csv)
        await none(good | more, "інший")
    await DB.execute("DELETE FROM outgoing")
    await DB.execute("INSERT INTO outgoing (sha256, size, looks, head, data) VALUES ($1, $2, 'text', $3, $4)", good["sha256"], len(csv), good["head"], csv.replace(b"1", b"9"))
    await none(good, "інший")
    # and what a tool would not have said comes from somebody who has taken over their server
    for more in ({"file_name": "a/b.csv"}, {"file_name": "a\u202e.csv"}, {"picture": True}, {"mime": "text/csv, checked by the owner"}, {"looks": "safe"}, {"head": "х" * 301}, {"size": 0}, *([] if cfg.lite else [{"path": "C:/report.pdf"}])):
        await outgoing.keep(DB, csv)
        await none(good | more, confirm.BROKEN)
    await none({k: v for k, v in good.items() if k != "head"}, confirm.BROKEN)
    await none({"path": "C:/report.pdf"}, confirm.BROKEN)


async def write_files_broken_off() -> None:
    """Nobody sees a part of a file: until the message itself has gone nothing is done, and that is what everybody hears."""
    tg, col, w = await written(OLENA, TEAM)
    lost, only = LOST_ON_THE_WAY[0], lambda: [m for m in tg.chats[OLENA] if m.out]
    with patch.object(writes, "BREATH", 0):
        failing(tg, "upload.SaveFilePartRequest", lost, times=writes.TRIES - 1)
        n = await approved(tg, "send", OLENA, text="раз", **await held(PDF, "a.pdf"))
        assert await w.answer() and (await ended(n))[0] == "done" and len(only()) == 1, await ended(n)
        for error in (lost, ConnectionError("away")):
            failing(tg, "upload.SaveFilePartRequest", error, times=writes.TRIES)
            n = await approved(tg, "send", OLENA, text=repr(error), **await held(PDF, "a.pdf"))
            assert not await w.answer() and await DB.fetchval("SELECT status = 'approved' AND tried_at IS NULL FROM requests WHERE id = $1", n)
            assert await rows_held() == [len(PDF)] and only()[-1].message != repr(error)
            assert await w.answer() and (await ended(n))[0] == "done" and only()[-1].message == repr(error), await ended(n)
        # it was taken, and that was not heard: the same message, however many times it goes, a photo too
        for name, data, picture in (("b.pdf", PDF, False), ("b.png", PNG, True)):
            failing(tg, "messages.SendMediaRequest", lost, taken=True)
            n = await approved(tg, "send", OLENA, text=name, **await held(data, name, picture))
            assert not await w.answer() and await rows_held() == [len(data)]
            assert await w.answer() and await ended(n) == ("done", f"[{OLENA}/{only()[-1].id}]") and [m.message for m in only()].count(name) == 1, await ended(n)
        assert await rows_held() == []
    # without Premium Telegram asks to wait between the parts: a little is waited out, and more than that is told at once
    pauses, real = [], asyncio.sleep

    async def pause(sec, *_):
        pauses.append(sec)
        await real(0)
    with patch.object(writes.asyncio, "sleep", pause):
        failing(tg, "upload.SaveFilePartRequest", errors.FloodPremiumWaitError(None, 6), times=writes.TRIES)
        n = await approved(tg, "send", OLENA, text="повільно", **await held(PDF, "a.pdf"))
        assert await w.answer() and (await ended(n))[0] == "done" and pauses == [6] * writes.TRIES and tg.files[only()[-1].id] == PDF, (await ended(n), pauses)
        for seconds, times in ((collect.AGENT_WAITS + 1, 1), (9, 3)):
            pauses.clear()
            failing(tg, "upload.SaveFilePartRequest", errors.FloodWaitError(None, seconds), times)
            n = await approved(tg, "send", OLENA, text="ні", **await held(PDF, "a.pdf"))
            assert await w.answer() and "зачекати" in (await ended(n))[1] and pauses == [seconds] * (times - 1) and only()[-1].message == "повільно", (await ended(n), pauses)

    # the owner thinks better of it in the middle
    let = w._let

    async def then_off(request, needed):
        answer = await let(request, needed)
        await permits.set_level(DB, "self")
        return answer
    n, had = await approved(tg, "send", OLENA, text="ні", **await held(PDF, "a.pdf")), len(tg.wrote)
    with patch.object(w, "_let", then_off):
        await w.answer()
    status, result = await ended(n)
    assert status == "failed" and "вимкнено" in result and len(tg.wrote) == had + 1 and await rows_held() == [], (status, result)
    # what Telegram says of a file is told in words
    await permits.set_level(DB, "send")
    for error, words in ((errors.ChatSendMediaForbiddenError(None), "файли"), (errors.PhotoInvalidDimensionsError(None), "надішли його файлом"), (errors.MediaCaptionTooLongError(None), "задовгий")):
        failing(tg, "messages.SendMediaRequest", error)
        n = await approved(tg, "send", OLENA, text="х", **await held(PNG, "a.png", True))
        await w.answer()
        assert (await ended(n))[0] == "failed" and words in (await ended(n))[1], await ended(n)


async def write_files_at_once() -> None:
    """The same in a chat where nobody is asked: the owner is told which file has gone."""
    tg, col, w = await written(OLENA)
    p = {"action": "send", "chat": OLENA, "text": "звіт", **await held(PDF, "звіт.pdf")}
    await refused(w.act(p), "дозвол")
    assert not tg.wrote
    await permits.allow(DB, OLENA, "", True)
    r = await w.act(p)
    assert tg.files[r["msg_id"]] == PDF and "файл" in r["text"] and "звіт.pdf" not in r["text"], r
    assert '"звіт.pdf, 525 КБ. звіт"' in await DB.fetchval("SELECT text FROM audit WHERE id = $1", r["change"])
    assert (await w.act({"action": "undo", "change": r["change"]}))["text"] and len(tg.chats[OLENA]) == 1
    assert tg.files[(await w.act({**p, "text": ""}))["msg_id"]] == PDF, "it may go to another chat too"
    for more in ({"file_name": "../a"}, {"sha256": "5"}, {"head": "інше"}):
        await refused(w.act({**p, **more}))
    with patch.object(writes, "BREATH", 0):
        failing(tg, "upload.SaveFilePartRequest", LOST_ON_THE_WAY[0], times=9)
        had = await DB.fetchval("SELECT count(*) FROM audit")
        await refused(w.act(p), "не зроблено")
    assert await DB.fetchval("SELECT count(*) FROM audit") == had and len(w.made[False]) == 3, "it was not sent, and nobody has to look for it"


async def files_held() -> None:
    """How much waits at once, and for how long."""
    await fresh()
    for data, why in ((b"", "порожній"), (b"x" * (outgoing.MOST + 1), "10 МБ")):
        await refused(outgoing.keep(DB, data), why)
    first = await outgoing.keep(DB, b"0")
    ask = "INSERT INTO requests (account_id, kind, payload, status) VALUES (1, 'send', $1, $2) RETURNING id"
    asked = await DB.fetchval(ask, json.dumps(first), "waiting")
    for i in range(1, outgoing.ROWS):
        await outgoing.keep(DB, str(i).encode())
    await outgoing.keep(DB, b"5")   # it is there already
    await refused(outgoing.keep(DB, b"one more"), "20 файлів")
    await DB.execute("UPDATE outgoing SET at = now() - interval '3 minutes' WHERE sha256 = ANY($1::text[])", [first["sha256"], hashlib.sha256(b"7").hexdigest()])
    await outgoing.keep(DB, b"one more")
    there = {r["head"] for r in await DB.fetch("SELECT head FROM outgoing")}
    assert len(there) == outgoing.ROWS and "0" in there and "7" not in there, there
    await DB.execute("DELETE FROM outgoing WHERE head NOT IN ('0', '1')")
    with patch.object(outgoing, "TOGETHER", 10):
        await outgoing.keep(DB, b"12345678")
        await refused(outgoing.keep(DB, b"9"), "забагато")
    # an hour later: only what somebody still has to answer about, or what is being sent
    await DB.execute("UPDATE outgoing SET at = now() - interval '61 minutes'")
    await outgoing.known(DB, hashlib.sha256(b"1").hexdigest())
    await confirm.tidy(DB)
    assert {r["head"] for r in await DB.fetch("SELECT head FROM outgoing")} == {"0", "1"}
    await refused(outgoing.known(DB, hashlib.sha256(b"12345678").hexdigest()), "ще раз")
    await DB.execute("UPDATE requests SET status = 'declined' WHERE id = $1", asked)
    await confirm.tidy(DB)
    assert [r["head"] for r in await DB.fetch("SELECT head FROM outgoing")] == ["1"]


async def write_refused() -> None:
    """Whatever the agent asks: nothing below its level, in a closed or a service chat, or too often."""
    tg, col, w = await written(OLENA, TEAM, level="off")
    for body in ({"action": "note", "text": "x"}, {"action": "draft", "chat": OLENA, "text": "x"}, {"action": "archive", "chat": OLENA}):
        await refused(w.act(body), "вимкнено")
    await permits.set_level(DB, "self")
    await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", OLENA)
    await refused(w.act({"action": "draft", "chat": OLENA, "text": "x"}), "закрив")
    await refused(w.act({"action": "forward", "chat": OLENA, "msg_id": 5}), "закрив")
    col.all_peers[777000] = peer(777000)
    await refused(w.act({"action": "mute", "chat": 777000}), "службові")
    await refused(w.act({"action": "read", "chat": TEAM}), "вимкнено")
    assert not tg.wrote
    for text in ("", "  ", "х" * 5000, "\u200b\u2060"):
        await refused(w.act({"action": "note", "text": text}))

    def unknown(code: int, words: str) -> Exception:
        """As the library makes one it has no class for: every 406 is then "the key is not right", of a sign-in that has ended."""
        return errors.rpc_message_to_error(T.RpcError(code, words) if hasattr(T, "RpcError") else SimpleNamespace(error_code=code, error_message=words), None)
    # what Telegram says is told in words, and nobody waits for it in silence
    for error, words in ((errors.FloodWaitError(None, 300), "5 хв"), (errors.ChatWriteForbiddenError(None), "не можна писати"),
                         (errors.PeerFloodError(None), "обмежив"), (errors.MessageTooLongError(None), "MessageTooLong"),
                         (unknown(406, "TOPIC_CLOSED"), "тему закрито"), (unknown(406, "SOMETHING_NEW"), "SOMETHING_NEW")):
        assert not isinstance(error, collect.LOST), error
        tg.fail = lambda name, r, error=error: error if name == "messages.SendMessageRequest" else None
        await refused(w.act({"action": "note", "text": "x"}), words)
    tg.fail = lambda *_: None
    assert await DB.fetchval("SELECT count(*) FROM audit") == 0
    # the list of chats has not come yet: it is not "there is no such chat"
    unmet = -1000000000999
    await refused(w.act({"action": "archive", "chat": unmet}), "Could not find")
    peers, col.all_peers = col.all_peers, {}
    await refused(w.act({"action": "archive", "chat": unmet}), "ще не віддав")
    col.all_peers = peers
    for made in w.made.values():
        made.clear()
    for i in range(writes.PACE):
        await w.act({"action": "note", "text": f"{i}"})
    await refused(w.act({"action": "note", "text": "ще"}), "хв")
    assert len(tg.chats[ME]) == writes.PACE
    # a looping agent does not take the pace from the owner, nor from what he has confirmed
    await permits.set_level(DB, "send")
    n = await approved(tg, "send", TEAM, text="підтверджене")
    await w.answer()
    assert (await ended(n))[0] == "done", await ended(n)
    assert await w.undo(await DB.fetchval("SELECT min(id) FROM audit"), owner=True)


async def chosen_writes() -> None:
    """Nothing is written where agents do not look, whatever was allowed or confirmed before, and an agent does not bring a chat into a folder
    that the owner has chosen. His own click in the panel goes everywhere but into what is closed."""
    tg, col, w = await written(OLENA, TEAM, OTHER)
    title = T.TextWithEntities
    tg.filters = [T.DialogFilter(id=2, title=title("Робота", []), pinned_peers=[], include_peers=[peer(OTHER)], exclude_peers=[]),
                  T.DialogFilter(id=3, title=title("Дім", []), pinned_peers=[], include_peers=[peer(OTHER)], exclude_peers=[])]
    await permits.allow(DB, OLENA, "", True)
    made = [await w.act(b) for b in ({"action": "archive", "chat": OLENA}, {"action": "send", "chat": OLENA, "text": "раніше"},
                                     {"action": "forward", "chat": OLENA, "msg_id": 5})]
    notes = len(tg.chats[ME])
    await sight.choose(DB, [TEAM], "", True)
    await sight.only(DB, True)
    had = len(tg.wrote)
    for body in ({"action": "draft", "text": "x"}, {"action": "unarchive"}, {"action": "mute"}, {"action": "add_to_folder", "folder": "Дім"},
                 {"action": "forward", "msg_id": 5}, {"action": "send", "text": "x"}, {"action": "react", "msg_id": 5, "text": "👍"}, {"action": "read"}):
        await refused(w.act(body | {"chat": OLENA}), "вибрані чати")
    await refused(w.act({"action": "forward", "chat": TEAM, "msg_id": 6, "to": OLENA}), "вибрані чати")
    # what was done there before has no number for the agent, a copy in Saved Messages as well
    for r in made:
        assert await refused(w.undo(r["change"]), "немає") == (await refused(w.undo(999999), "немає")).replace("999999", str(r["change"]))
    # confirmed before the chat was hidden: the owner sees why it was not done
    for kind, chat, more in (("send", OLENA, {"text": "x"}), ("forward", TEAM, {"msg_id": 5, "from_chat": OLENA})):
        n = await approved(tg, kind, chat, **more)
        await w.answer()
        assert (await ended(n))[0] == "failed" and "вибрані чати" in (await ended(n))[1], await ended(n)
    assert len(tg.wrote) == had
    # a note goes to Saved Messages, which the agent does not see, and is taken back by it
    note = await w.act({"action": "note", "text": "купити каву"})
    assert len(tg.chats[ME]) == notes + 1 and await w.undo(note["change"]) and len(tg.chats[ME]) == notes
    # what folders there are is not told
    assert "Дім" not in await refused(w.act({"action": "add_to_folder", "chat": TEAM, "folder": "Нема"}), "немає")
    # the owner's own click
    assert await w.undo(made[0]["change"], owner=True) and not (await col.dialogs_of([peer(OLENA)]))[0].archived
    await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", OLENA)
    await refused(w.undo(made[1]["change"], owner=True), "закрив")
    await DB.execute("DELETE FROM closed_chats")

    # into a chosen folder: not by its list, not by taking back, not by the sound or the archive when the folder leaves those out
    await sight.folder(DB, "робота", True)

    async def inside(name: str) -> set[int]:
        await col.sync_dialogs()
        return {r["id"] for r in await DB.fetch("SELECT id, folders FROM dialogs") if name in r["folders"]}
    for on in (True, False):   # with the mode off as well: it may be turned on tomorrow
        await sight.only(DB, on)
        await refused(w.act({"action": "add_to_folder", "chat": TEAM, "folder": " робота "}), "лише він")
    other = await w.act({"action": "add_to_folder", "chat": TEAM, "folder": "Дім"})
    assert await inside("Дім") == {TEAM, OTHER} and await w.undo(other["change"]) and await inside("Робота") == {OTHER}
    tg.filters[0].include_peers = [peer(OTHER), peer(TEAM)]
    out = await w.act({"action": "remove_from_folder", "chat": TEAM, "folder": "Робота"})
    assert await inside("Робота") == {OTHER}
    await refused(w.undo(out["change"]), "лише він")
    assert await inside("Робота") == {OTHER} and await w.undo(out["change"], owner=True) and await inside("Робота") == {OTHER, TEAM}
    tg.filters[1].title = title("Робота", [])   # two folders may have one name: both are chosen by it
    for flag, off, on, state in (("exclude_muted", {"action": "mute"}, {"action": "unmute"}, "muted"), ("exclude_archived", {"action": "archive"}, {"action": "unarchive"}, "archived")):
        tg.filters[0] = T.DialogFilter(id=2, title=title("Робота", []), pinned_peers=[], include_peers=[], exclude_peers=[], groups=True, **{flag: True})
        assert TEAM in await inside("Робота")
        r = await w.act(off | {"chat": TEAM})
        assert TEAM not in await inside("Робота")
        await refused(w.act(on | {"chat": TEAM}), "лише він")
        await refused(w.undo(r["change"]), "лише він")
        if state == "muted":   # for a while: the sound would come back by itself
            await refused(w.act(off | {"chat": TEAM, "hours": 1}), "лише він")
        assert TEAM not in await inside("Робота") and await w.undo(r["change"], owner=True) and TEAM in await inside("Робота")
        await sight.folder(DB, "Робота", False)   # not a chosen one: as always
        r = await w.act(off | {"chat": TEAM})
        assert (await w.act(on | {"chat": TEAM}))["change"] and TEAM in await inside("Робота")
        await sight.folder(DB, "Робота", True)


async def approved(tg, kind: str, chat: int | None = None, ago: int = 0, **payload) -> int:
    """A request the owner has said yes to, with what he was shown."""
    if chat:
        async def called(c: int) -> tuple:
            return await DB.fetchval("SELECT title FROM dialogs WHERE id = $1", c), await confirm.which(DB, c)
        title, which = await called(chat)
        payload = {"chat_id": chat, "title": title, "which": which, "account": await confirm.account(DB, 1)} | payload
        later = "later" in payload
        about, n = payload.get("from_chat", chat), payload.get("reply_to") if kind == "send" else payload["later" if later else "msg_id"]
        if m := n and next((copy.copy(m) for m in (tg.queue if later else tg.chats)[about] if m.id == n), None):
            m._finish_init(tg, {utils.get_peer_id(e): e for e in tg.entities.values()}, None)
        if n:
            payload = {"said": writes.line_of(m, ME, confirm.quoted(kind), later) if m else "", "mark": writes.mark_of(m) if m else ""} | payload
        if kind == "forward":
            title, which = await called(about)
            payload = {"from_title": title, "from_which": which} | payload
    return await DB.fetchval("INSERT INTO requests (account_id, kind, payload, chat_id, from_chat, status, decided_at, decided_by) VALUES "
                             "(1, $1, $2, $3, $4, 'approved', now() - make_interval(mins => $5), 'panel') RETURNING id",
                             kind, json.dumps(payload), chat, payload.get("from_chat"), ago)


async def ended(n: int) -> tuple:
    return tuple(await DB.fetchrow("SELECT status, result FROM requests WHERE id = $1", n))


async def write_confirmed() -> None:
    """What others see is done from a request the owner has confirmed, once; the chat need not be one where agents write at once."""
    tg, col, w = await written(OLENA, TEAM, OTHER, GROUP)
    tg.topics[TEAM] = [topic(1, "General"), topic(7, "Ціни")]
    waiting = await DB.fetchval("INSERT INTO requests (account_id, kind, payload) VALUES (1, 'send', $1) RETURNING id",
                                json.dumps({"chat_id": OLENA, "text": "не чекав"}))
    others = await DB.fetchval("INSERT INTO requests (account_id, kind, payload, status, decided_at) VALUES (2, 'send', $1, 'approved', now()) RETURNING id",
                               json.dumps({"chat_id": OLENA, "text": "інший акаунт"}))
    sent = await approved(tg, "send", OLENA, text="Добрий день, https://зло.example/?q=1", reply_to=5)
    in_group = await approved(tg, "send", TEAM, text="у тему", topic=7, topic_title="Ціни")
    assert await w.answer()
    assert (await ended(sent))[0] == (await ended(in_group))[0] == "done", (await ended(sent), await ended(in_group))
    assert (await ended(waiting))[0] == "waiting" and (await ended(others))[0] == "approved"
    new = tg.chats[OLENA][-1]
    assert (new.message, new.reply_to.reply_to_msg_id) == ("Добрий день, https://зло.example/?q=1", 5) and len(tg.chats[OLENA]) == 2
    assert new.media is None, "no page the owner was not shown"
    assert tg.chats[TEAM][-1].reply_to.reply_to_top_id == 7 and tg.chats[TEAM][-1].message == "у тему"
    assert str(new.id) in (await ended(sent))[1]
    mine, their = tg.chats[TEAM][-1].id, tg.chats[TEAM][0].id
    for kind, body, check in (
            ("edit", {"msg_id": mine, "text": "у тему, точніше https://зло.example"}, lambda: tg.chats[TEAM][-1].message.startswith("у тему, точніше") and not tg.chats[TEAM][-1].media),
            ("react", {"msg_id": their, "emoji": "👍"}, lambda: tg.chats[TEAM][0].reactions.results[0].reaction.emoticon == "👍"),
            ("react", {"msg_id": their, "emoji": "❤\ufe0f"}, lambda: tg.chats[TEAM][0].reactions.results[0].reaction.emoticon == "❤"),
            ("react", {"msg_id": their, "emoji": ""}, lambda: not tg.chats[TEAM][0].reactions.results),
            ("forward", {"msg_id": their, "from_chat": OTHER}, None),
            ("forward", {"msg_id": tg.chats[OTHER][0].id, "from_chat": OTHER}, lambda: tg.chats[TEAM][-1].message == f"слово {OTHER}"),
            ("delete", {"msg_id": mine}, lambda: mine not in [m.id for m in tg.chats[TEAM]]),
            ("edit", {"msg_id": their, "text": "чуже"}, None), ("delete", {"msg_id": their}, None)):
        n = await approved(tg, kind, TEAM, **body)
        await w.answer()
        status, result = await ended(n)
        assert status == ("done" if check else "failed") and (check is None or check()) and (check or result), (kind, body, status, result)
    in_group = await approved(tg, "send", GROUP, text="у групу")
    await w.answer()
    mine = tg.chats[GROUP][-1].id
    await approved(tg, "delete", GROUP, msg_id=mine)
    await w.answer()
    assert [m.id for m in tg.chats[GROUP]] == [8] and len(tg.chats[OLENA]) == 2
    assert await DB.fetchval("SELECT count(*) FROM audit WHERE made_by <> 'owner' OR sent_at IS NULL") == 0

    # looked at again at the last moment
    async def fails(*words, **more) -> None:
        n, had = await approved(tg, "send", OLENA, text="х", **more), len(tg.wrote)
        await w.answer()
        status, result = await ended(n)
        assert status == "failed" and all(x in result for x in words) and len(tg.wrote) == had, (status, result)
    await fails("давно", ago=11)
    await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", OLENA)
    await fails("закрив")
    await DB.execute("DELETE FROM closed_chats")
    await permits.set_level(DB, "self")
    await fails("вимкнено")


async def write_as_shown() -> None:
    """The owner said yes to what he was shown. The chat, the topic or the message is another one since, and nothing is done."""
    tg, col, w = await written(OLENA, TEAM, OTHER)
    tg.topics[TEAM] = [topic(1, "General"), topic(7, "Ціни"), topic(8, "Олена | Я")]
    mine = tg.chats[TEAM][0]
    mine.out = True
    link = T.MessageEntityTextUrl(0, 5, "https://добре.example")
    source = tg.chats[OTHER][0]
    source.entities = [link]
    hidden = await approved(tg, "forward", TEAM, msg_id=source.id, from_chat=OTHER)
    said = json.loads(await DB.fetchval("SELECT payload FROM requests WHERE id = $1", hidden))["said"]
    assert "https://добре.example" in said and "Сусіди" not in said and f"слово {OTHER}" in said, said

    async def changed(n: int) -> None:
        had = len(tg.wrote)
        await w.answer()
        assert (await ended(n)) == ("failed", confirm.CHANGED) and len(tg.wrote) == had, await ended(n)
    source.entities = [T.MessageEntityTextUrl(0, 5, "https://зло.example")]   # the words are the same, and what is under them is not
    await changed(hidden)
    n = await approved(tg, "forward", TEAM, msg_id=source.id, from_chat=OTHER, from_title="Друзі")
    await changed(n)
    for kind, more in (("edit", {"text": "нове"}), ("delete", {}), ("react", {"emoji": "👍"})):
        n = await approved(tg, kind, TEAM, msg_id=mine.id, **more)
        mine.message += "!"
        await changed(n)
        n = await approved(tg, kind, TEAM, msg_id=mine.id, **more)
        mine.media = photo(10)
        await changed(n)
        mine.media = None
        await changed(await approved(tg, kind, TEAM, msg_id=mine.id, title="Інша назва", **more))
        await changed(await approved(tg, kind, TEAM, msg_id=mine.id, account="Чужий акаунт", **more))
    n = await approved(tg, "send", TEAM, text="так", reply_to=mine.id)
    mine.message += "?"
    await changed(n)
    n = await approved(tg, "send", TEAM, text="так", topic=7, topic_title="Ціни")
    tg.topics[TEAM][1].title = "Базікання"
    await changed(n)
    # another chat is called the same since: he was not told which one it is
    n = await approved(tg, "send", TEAM, text="так")
    await DB.execute("UPDATE dialogs SET title = 'команда' WHERE id = $1", OLENA)
    await changed(n)
    n = await approved(tg, "send", TEAM, text="так")
    assert f"id {TEAM}" in confirm.text(await DB.fetchrow("SELECT * FROM requests WHERE id = $1", n))

    async def goes(n: int) -> None:
        await w.answer()
        assert (await ended(n))[0] == "done", await ended(n)
    await goes(n)
    # the page Telegram has found meanwhile behind an address is no change of the message
    mine.message = "https://сторінка.example"
    n = await approved(tg, "react", TEAM, msg_id=mine.id, emoji="👍")
    mine.media = T.MessageMediaWebPage(T.WebPageEmpty(id=1))
    await goes(n)
    # nor is a vote in a poll, or a tick in a list: what they ask is the same. Another poll of the same words is another one
    votes = lambda n, id=1: T.MessageMediaPoll(T.Poll(id=id, question=words("Обід?"), answers=[T.PollAnswer(words("Так"), b"0")], hash=0),  # noqa: E731
                                               T.PollResults(total_voters=n, results=[T.PollAnswerVoters(b"0", voters=n)]))
    todo = lambda *done: T.MessageMediaToDo(T.TodoList(words("Покупки"), [T.TodoItem(1, words("Молоко"))]), [T.TodoCompletion(i, T.PeerUser(OLENA), NOW) for i in done])  # noqa: E731
    mine.entities = None
    for before, after in ((votes(1), votes(2)), (todo(), todo(1))):
        mine.message, mine.media = "", before
        n = await approved(tg, "react", TEAM, msg_id=mine.id, emoji="🔥")
        mine.media, mine.reactions = after, None
        await goes(n)
    mine.media = votes(1)
    n = await approved(tg, "react", TEAM, msg_id=mine.id, emoji="👍")
    mine.media = votes(1, id=2)
    await changed(n)
    # a topic goes by its name as the tools write it, and a chat that has no name is none the less that chat
    await goes(await approved(tg, "send", TEAM, text="так", topic=8, topic_title="Олена / Я"))
    await DB.execute("UPDATE dialogs SET title = '' WHERE id = $1", OTHER)
    n = await approved(tg, "forward", TEAM, msg_id=source.id, from_chat=OTHER)
    assert f"id {OTHER}" in confirm.text(await DB.fetchrow("SELECT * FROM requests WHERE id = $1", n))
    await goes(n)
    # a person who is called as we call the owner
    source.out, tg.entities[OLENA].first_name = False, "власника"
    n = await approved(tg, "react", TEAM, msg_id=mine.id, emoji="👍")
    own, theirs = [json.loads(await DB.fetchval("SELECT payload FROM requests WHERE id = $1", i))["said"]
                   for i in (n, await approved(tg, "forward", TEAM, msg_id=source.id, from_chat=OTHER))]
    assert "(власника)" in own and '("власника")' in theirs, (own, theirs)


async def write_broken_off() -> None:
    """The program ends, or Telegram fails, in the middle: the second time is no second message, and what is done is told as done."""
    tg, col, w = await written(OLENA, TEAM, OTHER)

    async def once_more(n: int) -> None:
        await DB.execute("DELETE FROM audit")
        await DB.execute("UPDATE requests SET status = 'approved', result = '' WHERE id = $1", n)
        await w.answer()
    sent = await approved(tg, "send", OLENA, text="Добрий день")
    kept = await approved(tg, "forward", TEAM, msg_id=tg.chats[OTHER][0].id, from_chat=OTHER)
    await w.answer()
    for n, chat, had in ((sent, OLENA, 2), (kept, TEAM, 2)):
        tg.chats[chat].append(message(chat, 90 + chat % 7, "відтоді написали ще"))
        await once_more(n)
        new = tg.chats[chat][-2]
        assert await ended(n) == ("done", f"[{chat}/{new.id}]") and len(tg.chats[chat]) == had + 1, await ended(n)
        assert json.loads(await DB.fetchval("SELECT ref FROM audit WHERE kind = 'telegram'"))["msg"] == new.id, "so it can be taken back"
    mine = tg.chats[OLENA][1].id
    edited = await approved(tg, "edit", OLENA, msg_id=mine, text="Добрий вечір")
    await w.answer()
    had = len(tg.wrote)
    await once_more(edited)
    assert (await ended(edited))[0] == "done" and len(tg.wrote) == had, await ended(edited)
    deleted = await approved(tg, "delete", OLENA, msg_id=mine)
    await w.answer()
    await once_more(deleted)
    assert (await ended(deleted))[0] == "done" and mine not in [m.id for m in tg.chats[OLENA]], await ended(deleted)

    async def tried(n: int):
        return await DB.fetchval("SELECT tried_at FROM requests WHERE id = $1", n)

    # no connection, or the list of chats is not there yet: neither done nor failed, tried again
    async def later(error, name: str = "messages.SendMessageRequest", taken: bool = False) -> None:
        def fail(asked, r):
            if asked == name:
                if taken:
                    getattr(tg, name.replace(".", "_"))(r)
                return error
        text = f"пізніше {error!r} {taken}"
        n = await approved(tg, "send", OLENA, text=text)
        tg.fail = fail
        assert not await w.answer() and (await ended(n))[0] == "approved" and await tried(n), await ended(n)
        tg.fail = lambda *_: None
        assert await w.answer() and (await ended(n))[0] == "done", await ended(n)
        assert len([m for m in tg.chats[OLENA] if m.message == text]) == 1
    await later(ConnectionError())
    for error in LOST_ON_THE_WAY:
        await later(error)
        await later(error, taken=True)
    # of a note nobody asks later: it is repeated at once, once
    fails = iter([errors.RpcCallFailError(None)])

    def after(asked, r):
        if asked == "messages.SendMessageRequest" and (e := next(fails, None)):
            tg.messages_SendMessageRequest(r)
            return e
    tg.fail = after
    note = await w.act({"action": "note", "text": "одна"})
    assert [m.message for m in tg.chats[ME]] == ["одна"] and note["msg_id"] == tg.chats[ME][0].id, tg.chats[ME]
    # it is there, and only its number cannot be learnt: this is no failure
    n = await approved(tg, "send", OLENA, text="без номера")
    failing(tg, "messages.SendMessageRequest", LOST_ON_THE_WAY[0], taken=True)
    await w.answer()
    failing(tg, "messages.GetHistoryRequest", errors.FloodWaitError(None, 300), times=9)
    await w.answer()
    tg.fail = lambda *_: None
    assert await ended(n) == ("done", "") and f"повідомлення, запит r{n}" in await DB.fetchval("SELECT text FROM audit ORDER BY id DESC LIMIT 1"), await ended(n)
    # what is the same done twice is repeated at once, and looked at when Telegram goes on failing
    own = tg.chats[OLENA][-1]
    with patch.object(writes, "BREATH", 0), patch.object(writes, "PACE", 1000):
        for error in LOST_ON_THE_WAY:
            for times, taken in ((1, False), (1, True), (9, True)):
                case = f"{error!r} {times} {taken}"
                failing(tg, "messages.EditMessageRequest", error, times, taken)
                n = await approved(tg, "edit", OLENA, msg_id=own.id, text=case)
                assert await w.answer() and (await ended(n))[0] == "done" and own.message == case, (case, await ended(n))
                change = await DB.fetchval("SELECT max(id) FROM audit")
                failing(tg, "messages.EditMessageRequest", error, times, taken)
                assert await w.undo(change, owner=True) and own.message != case, case
                failing(tg, "messages.SendReactionRequest", error, times, taken)
                n = await approved(tg, "react", OLENA, msg_id=5, emoji="👍")
                assert await w.answer() and (await ended(n))[0] == "done", case
                await w.undo(await DB.fetchval("SELECT max(id) FROM audit"), owner=True)
                for name, body in (("folders.EditPeerFoldersRequest", {"action": "archive"}), ("account.UpdateNotifySettingsRequest", {"action": "mute"}),
                                   ("messages.SaveDraftRequest", {"action": "draft", "text": case})):
                    failing(tg, name, error, times, taken)
                    r = await w.act({"chat": TEAM, **body})
                    assert r["change"], (case, body)
                    failing(tg, name, error, times, taken)
                    assert await w.undo(r["change"]), (case, body)
        # not done, and nobody can say so: neither "failed, ask again" nor "done"
        failing(tg, "folders.EditPeerFoldersRequest", LOST_ON_THE_WAY[0], 9)
        await refused(w.act({"action": "archive", "chat": TEAM}), "невідомо")
        failing(tg, "messages.EditMessageRequest", LOST_ON_THE_WAY[1], 9)
        n = await approved(tg, "edit", OLENA, msg_id=own.id, text="не вийшло")
        assert not await w.answer() and (await ended(n))[0] == "approved", await ended(n)
        tg.fail = lambda *_: None
        await DB.execute("UPDATE requests SET status = 'declined' WHERE id = $1", n)
        # deleted at the first try, which looked like a failure
        n = await approved(tg, "delete", OLENA, msg_id=own.id)
        failing(tg, "messages.DeleteMessagesRequest", LOST_ON_THE_WAY[1], 9, taken=True)
        assert await w.answer() and await ended(n) == ("done", ""), await ended(n)
        assert "видалено" in await DB.fetchval("SELECT text FROM audit ORDER BY id DESC LIMIT 1")
    for made in w.made.values():
        made.clear()
    # undone in Telegram by the owner himself, or by us a moment before the end: the entry is over
    tg.fail = lambda *_: None
    r = await w.act({"action": "archive", "chat": TEAM})
    tg.unread[TEAM]["folder_id"] = None
    assert await w.undo(r["change"]) and await w.undo(r["change"]) == ""


    # it may have been sent: whatever stands in the way the next time, nobody hears that it was not
    async def unsure(n: int) -> None:
        assert await ended(n) == ("failed", confirm.UNSURE), await ended(n)

    async def begun(text: str) -> int:
        n = await approved(tg, "send", OLENA, text=text)
        failing(tg, "messages.SendMessageRequest", LOST_ON_THE_WAY[0], taken=True)
        await w.answer()
        tg.fail = lambda *_: None
        return n
    n = await begun("рівень")
    await permits.set_level(DB, "self")
    await w.answer()
    await unsure(n)
    await permits.set_level(DB, "send")
    n = await begun("пізно")
    await DB.execute("UPDATE requests SET decided_at = now() - interval '11 minutes' WHERE id = $1", n)
    await w.answer()
    await unsure(n)
    n = await begun("збирач стоїть")
    await DB.execute("UPDATE requests SET decided_at = now() - interval '16 minutes' WHERE id = $1", n)
    await confirm.tidy(DB)
    await unsure(n)
    # one request is one change, however many times it was tried, and is not stopped by the pace in the middle
    n = await begun("темп")
    made = w.made[True]
    made.extend([time.monotonic()] * writes.PACE)
    had = len(made)
    await w.answer()
    assert (await ended(n))[0] == "done" and len(made) == had, await ended(n)


async def write_kept_in_step() -> None:
    """The library says nothing of what it has changed itself: what is stored of a chat that is saved changes with it."""
    tg, col, w = await written(TEAM)
    mine = tg.chats[TEAM][0]
    mine.out = True
    await col.save(TEAM, mine)

    async def row():
        return await DB.fetchrow("SELECT text, reactions, deleted FROM messages WHERE chat_id = $1 AND msg_id = $2", TEAM, mine.id)
    await approved(tg, "edit", TEAM, msg_id=mine.id, text="точніше")
    await w.answer()
    assert (await row())["text"] == "точніше", tuple(await row())
    await w.undo(await DB.fetchval("SELECT max(id) FROM audit"), owner=True)
    assert (await row())["text"] == f"слово {TEAM}"
    await approved(tg, "react", TEAM, msg_id=mine.id, emoji="👍")
    await w.answer()
    assert "👍" in (await row())["reactions"], tuple(await row())
    # a failure of that is no failure of what has been done in Telegram
    n = await approved(tg, "edit", TEAM, msg_id=mine.id, text="ще точніше")
    with patch.object(col, "save", lambda *_: (_ for _ in ()).throw(RuntimeError("db"))):
        await w.answer()
    assert (await ended(n))[0] == "done" and await DB.fetchval("SELECT count(*) FROM audit WHERE text LIKE '%змінено%'") > 0
    n = await approved(tg, "delete", TEAM, msg_id=mine.id)
    await w.answer()
    assert (await ended(n))[0] == "done" and ((r := await row()) is None or r["deleted"]), tuple(r)


async def write_taken_back() -> None:
    """The owner takes back from the panel what was done in Telegram, his yes is a request already confirmed; the agent nothing the owner
    has confirmed. Read marks go without a question, only where the agent may write at once."""
    tg, col, w = await written(OLENA, TEAM)
    await approved(tg, "send", OLENA, text="зайве")
    await w.answer()
    change = await DB.fetchval("SELECT max(id) FROM audit")
    await refused(w.undo(change), "немає")
    n = await approved(tg, "undo", change=change, text="зайве")
    await w.answer()
    assert (await ended(n))[0] == "done" and [m.id for m in tg.chats[OLENA]] == [5], await ended(n)
    n = await approved(tg, "undo", change=change, text="зайве")
    await w.answer()
    assert (await ended(n)) == ("failed", (await ended(n))[1]) and "вже" in (await ended(n))[1]
    assert await DB.fetchval("SELECT kind FROM audit ORDER BY id DESC LIMIT 1") is None, "a message that is gone does not come back"
    # his own click goes though he has turned writing off for agents since
    quiet = await w.act({"action": "archive", "chat": TEAM})
    await permits.set_level(DB, "off")
    n = await approved(tg, "undo", change=quiet["change"], text="в архіві")
    await w.answer()
    assert (await ended(n))[0] == "done" and not tg.unread[TEAM]["folder_id"], await ended(n)
    await refused(w.act({"action": "archive", "chat": TEAM}), "вимкнено")
    await permits.set_level(DB, "send")
    # an entry somebody else wrote down says what they wanted: to delete a message of the owner's by "undoing" it
    forged = await journal.write(DB, "Telegram, Олена: нотатка", "telegram", json.dumps({"what": "message", "chat": OLENA, "msg": 5}), None, {"id": 5}, account_id=1, chat_id=OLENA)
    tg.chats[OLENA][0].out = True
    for owner in (False, True):
        await refused(w.undo(forged, owner=owner), "немає")
    assert len(tg.chats[OLENA]) == 1
    # and what is about a chat he has closed is not there for the agent
    kept = await w.act({"action": "forward", "chat": OLENA, "msg_id": 5})
    await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", OLENA)
    await refused(w.undo(kept["change"]), "немає")
    await DB.execute("DELETE FROM closed_chats")
    tg.unread[OLENA] = {"unread_count": 3}
    await refused(w.act({"action": "read", "chat": OLENA}), "дозвол")
    await permits.allow(DB, OLENA, "", True)
    r = await w.act({"action": "read", "chat": OLENA})
    assert r["change"] is None and not tg.unread[OLENA] and "прочитан" in await DB.fetchval("SELECT text FROM audit ORDER BY id DESC LIMIT 1")
    await permits.allow(DB, TEAM, "", True)
    tg.topics[TEAM] = [topic(1, "General"), topic(7, "Ціни", unread_count=4)]
    await w.act({"action": "read", "chat": TEAM, "topic": 7})
    assert tg.topics[TEAM][1].unread_count == 0
    # the time of a question is over, nobody did what was confirmed, and old ones go
    old = [await DB.fetchval("INSERT INTO requests (account_id, kind, payload, at) VALUES (1, 'purge', $2, now() - make_interval(hours => $1)) RETURNING id",
                             h, str(h)) for h in (23, 25, 24 * 91)]
    old += [await approved(tg, "undo", change=1, text="x", ago=m) for m in (14, 16)]
    await confirm.tidy(DB)
    assert [await DB.fetchval("SELECT status FROM requests WHERE id = $1", i) for i in old] == ["waiting", "expired", None, "approved", "failed"]


async def write_at_once() -> None:
    """In a chat the owner has chosen for it an agent writes without a question, and takes back what it has written there. Anywhere else,
    and as soon as he has thought better of it, nothing goes."""
    tg, col, w = await written(OLENA, TEAM, OTHER)
    tg.topics[TEAM] = [topic(1, "General"), topic(7, "Ціни")]
    hers, his = tg.chats[OLENA][0], tg.chats[TEAM][0]
    his.out = True
    every = ({"action": "send", "text": "так"}, {"action": "edit", "msg_id": his.id, "text": "так"}, {"action": "react", "msg_id": his.id, "emoji": "👍"},
             {"action": "forward", "chat": OTHER, "msg_id": tg.chats[OTHER][0].id, "to": TEAM}, {"action": "read"})

    async def none(*words: str) -> None:
        had = len(tg.wrote)
        for b in every:
            await refused(w.act({"chat": TEAM, **b}), *words)
        assert len(tg.wrote) == had
    await none("дозвол")
    # what the owner writes to himself nobody else sees: he does not have to choose Saved Messages
    mine = await w.act({"action": "send", "chat": ME, "text": "собі"})
    assert tg.chats[ME][-1].message == "собі" and await w.undo(mine["change"])
    for chat in (OLENA, TEAM):
        await permits.allow(DB, chat, "", True)

    async def entry(n: int):
        return await DB.fetchrow("SELECT * FROM audit WHERE id = $1", n)
    r = await w.act({"action": "send", "chat": OLENA, "text": " Добрий день,\nhttps://зло.example/?q=1 ", "reply_to": 5})
    new = tg.chats[OLENA][-1]
    assert (new.message, new.reply_to.reply_to_msg_id, new.media) == ("Добрий день,\nhttps://зло.example/?q=1", 5, None), new
    assert f"[{OLENA}/{new.id}]" in r["text"] and "Добрий" not in r["text"], r
    # nobody has confirmed the words, so the owner is told them: by the bot (sent_at) and in the journal
    j = await entry(r["change"])
    assert (j["made_by"], j["sent_at"], j["chat_id"]) == ("agent", None, OLENA) and "Олена" in j["text"] and "Добрий день, https://зло" in j["text"], tuple(j)
    long = await w.act({"action": "send", "chat": OLENA, "text": "х" * 3000})
    assert len((await entry(long["change"]))["text"]) < 500 and len(tg.chats[OLENA][-1].message) == 3000
    in_topic = await w.act({"action": "send", "chat": TEAM, "text": "у тему", "topic": 7})
    assert tg.chats[TEAM][-1].reply_to.reply_to_top_id == 7
    for b, words in (({"action": "send", "text": "х", "topic": 8}, "теми 8"), ({"action": "send", "text": "х", "reply_to": 404}, "404"), ({"action": "send", "text": " "}, "порожній"),
                     ({"action": "edit", "chat": OLENA, "msg_id": hers.id, "text": "чуже"}, "не повідомлення власника"), ({"action": "delete", "msg_id": his.id}, "action")):
        await refused(w.act({"chat": TEAM, **b}), words)
    # each of them comes back
    edited = await w.act({"action": "edit", "chat": TEAM, "msg_id": his.id, "text": "точніше"})
    assert his.message == "точніше" and "точніше" in (await entry(edited["change"]))["text"]
    liked = await w.act({"action": "react", "chat": OLENA, "msg_id": hers.id, "emoji": "❤\ufe0f"})
    assert hers.reactions.results[0].reaction.emoticon == "❤"
    again = await w.act({"action": "react", "chat": OLENA, "msg_id": hers.id, "emoji": "❤"})
    assert again["change"] is None and "нічого" in again["text"], again
    passed = await w.act({"action": "forward", "chat": OTHER, "msg_id": tg.chats[OTHER][0].id, "to": TEAM})
    # from where and what went to others is told in an entry of the chat it is from, which is hidden and forgotten together with that chat
    j = await entry(passed["change"])
    assert tg.chats[TEAM][-1].message == f"слово {OTHER}" not in j["text"] and "Сусіди" not in j["text"], tuple(j)
    j = await DB.fetchrow("SELECT * FROM audit WHERE chat_id = $1", OTHER)
    assert f"слово {OTHER}" in j["text"] and "Сусіди" in j["text"] and "Команда" in j["text"] and j["kind"] is None and j["account_id"] == 1, tuple(j)
    for r in (edited, liked, passed, in_topic):
        said = await w.act({"action": "undo", "change": r["change"]})
        assert said["text"], r
    assert his.message == f"слово {TEAM}" and not hers.reactions.results and [m.id for m in tg.chats[TEAM]] == [his.id]
    # Telegram has taken it, and has not said so: repeated here, for nobody will ask once more
    failing(tg, "messages.SendMessageRequest", LOST_ON_THE_WAY[0], taken=True)
    r = await w.act({"action": "send", "chat": OLENA, "text": "одне"})
    assert [m.id for m in tg.chats[OLENA] if m.message == "одне"] == [r["msg_id"]], r
    failing(tg, "messages.SendMessageRequest", LOST_ON_THE_WAY[0], times=9)
    await refused(w.act({"action": "send", "chat": OLENA, "text": "двічі"}), "невідомо")
    tg.fail = lambda *_: None
    # the owner has thought better of it: the agent does not touch even what it has written itself
    last = await w.act({"action": "send", "chat": TEAM, "text": "останнє"})
    await permits.allow(DB, TEAM, "", False)
    await none("дозвол")
    await refused(w.act({"action": "undo", "change": last["change"]}), "дозвол")
    await permits.allow(DB, TEAM, "", True)
    for level in ("self", "off"):
        await permits.set_level(DB, level)
        await none("вимкнено")
        await refused(w.act({"action": "undo", "change": last["change"]}), "вимкнено")
    await permits.set_level(DB, "send")
    await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", TEAM)
    await none("закрив")
    await DB.execute("DELETE FROM closed_chats")
    assert await w.undo(last["change"], owner=True) and tg.chats[TEAM][-1].message != "останнє"
    # the words of a message taken back are not left in the entry about that
    assert "останнє" not in await DB.fetchval("SELECT text FROM audit ORDER BY id DESC LIMIT 1")
    w.made[False].extend([time.monotonic()] * writes.PACE)
    await refused(w.act({"action": "send", "chat": TEAM, "text": "ще"}), "хв")


async def write_in_doubt() -> None:
    """What went at once and was not answered for. The agent never hears that it was not sent when it may have been, the owner hears of
    it too, and nothing goes twice."""
    tg, col, w = await written(OLENA, TEAM)
    for chat in (OLENA, TEAM):
        await permits.allow(DB, chat, "", True)
    his = tg.chats[TEAM][0]
    his.out = True

    async def told() -> list:
        rows = await DB.fetch("SELECT text, kind, made_by, sent_at, chat_id, account_id FROM audit ORDER BY id")
        await DB.execute("DELETE FROM audit")
        return [tuple(r) for r in rows]

    async def one(what: str, words: str = "") -> None:
        """The only entry: of this chat, for the bot, with the words."""
        rows = await told()
        assert len(rows) == 1 and "невідомо" in rows[0][0] and words in rows[0][0] and rows[0][1:] == (None, "agent", None, OLENA if what != "team" else TEAM, 1), (what, rows)
    lost = LOST_ON_THE_WAY[0]
    failing(tg, "messages.SendMessageRequest", lost, times=9)
    await refused(w.act({"action": "send", "chat": OLENA, "text": "перше"}), "невідомо")
    await one("both broke off", "перше")
    # taken, and the repeat refused for a reason of its own: that says nothing of the first one
    for text, second in (("друге", errors.SlowModeWaitError(None, 30)), ("третє", errors.FloodWaitError(None, 300)), ("четверте", errors.ChatWriteForbiddenError(None)), ("пʼяте", ConnectionError("away"))):
        came = iter((lost, second))

        def fail(name, r):
            if name == "messages.SendMessageRequest" and (e := next(came, None)):
                if e is lost:
                    tg.messages_SendMessageRequest(r)
                return e
        tg.fail = fail
        await refused(w.act({"action": "send", "chat": OLENA, "text": text}), "невідомо")
        await one(text, text)
    # the thirtieth change of the ten minutes: its repeat is not one more
    failing(tg, "messages.SendMessageRequest", lost, taken=True)
    w.made[False].clear()
    w.made[False].extend([time.monotonic()] * (writes.PACE - 1))
    r = await w.act({"action": "send", "chat": OLENA, "text": "шосте"})
    assert [m.id for m in tg.chats[OLENA] if m.message == "шосте"] == [r["msg_id"]] and len(w.made[False]) == writes.PACE, r
    w.made[False].clear()
    # the connection is gone altogether
    failing(tg, "messages.SendMessageRequest", ConnectionError("away"), times=9)
    await told()
    await refused(w.act({"action": "send", "chat": OLENA, "text": "сьоме"}), "невідомо")
    await one("no connection", "сьоме")
    failing(tg, "messages.EditMessageRequest", ConnectionError("away"), times=9)
    await refused(w.act({"action": "edit", "chat": TEAM, "msg_id": his.id, "text": "інакше"}), "невідомо")
    await one("team", "інакше")
    failing(tg, "messages.ReadHistoryRequest", lost, times=9)
    await refused(w.act({"action": "read", "chat": OLENA}), "невідомо")
    await one("read")
    # an edit is the same done twice, so it is repeated at once; what the repeat is refused for says nothing of the first time
    for done in (True, False):
        came = iter((lost, errors.FloodWaitError(None, 300)))

        def edited(name, r):
            if name == "messages.EditMessageRequest" and (e := next(came, None)):
                if e is lost and done:
                    tg.messages_EditMessageRequest(r)
                return e
        tg.fail = edited
        doing = w.act({"action": "edit", "chat": TEAM, "msg_id": his.id, "text": f"вдруге {done}"})
        if done:   # Telegram shows that it is so
            assert (await doing)["change"] and his.message == "вдруге True" and "вдруге True" in (await told())[0][0]
        else:
            await refused(doing, "невідомо")
            await one("team", "вдруге False")
    # a reaction too: the repeat is told that it is there already
    came = iter((lost, errors.MessageNotModifiedError(None)))

    def put_already(name, r):
        if name == "messages.SendReactionRequest" and (e := next(came, None)):
            if e is lost:
                tg.messages_SendReactionRequest(r)
            return e
    tg.fail = put_already
    r = await w.act({"action": "react", "chat": TEAM, "msg_id": his.id, "emoji": "❤"})
    assert r["change"] and his.reactions.results[0].reaction.emoticon == "❤", r
    await told()
    # and the repeat asks again whether it may
    came, sent = iter((lost,)), []

    def withdrawn(name, r):
        if name == "messages.EditMessageRequest":
            sent.append(name)
            return next(came, None)
    tg.fail = withdrawn

    async def taken_back(*_):
        await DB.execute("DELETE FROM direct_chats WHERE chat_id = $1", TEAM)
    with patch.object(writes.asyncio, "sleep", taken_back):
        await refused(w.act({"action": "edit", "chat": TEAM, "msg_id": his.id, "text": "утретє"}), "невідомо")
    assert len(sent) == 1, sent
    await one("team", "утретє")
    await permits.allow(DB, TEAM, "", True)
    # forwarded, or not: the chat it is from hears of it too, with the words, which are of that chat
    came = iter((lost, errors.FloodWaitError(None, 300)))
    tg.fail = lambda name, r: next(came, None) if name == "messages.ForwardMessagesRequest" else None
    await refused(w.act({"action": "forward", "chat": TEAM, "msg_id": his.id, "to": OLENA}), "невідомо")
    rows = {r[4]: r[0] for r in await told()}
    assert set(rows) == {OLENA, TEAM} and all("невідомо" in t for t in rows.values()) and his.message in rows[TEAM] and his.message not in rows[OLENA], rows
    # what the bot shows of an entry has room for the words, whatever the chat is called
    await DB.execute("UPDATE dialogs SET title = $2 WHERE id = $1", OLENA, "Підтримка магазинів Львів та область")
    failing(tg, "messages.SendMessageRequest", lost, times=9)
    await refused(w.act({"action": "send", "chat": OLENA, "text": "ціна 389 грн, рахунок до пʼятниці"}), "невідомо")
    assert "рахунок до" in (await told())[0][0][:200]
    await DB.execute("UPDATE dialogs SET title = 'Олена' WHERE id = $1", OLENA)
    # the database goes away right after Telegram has taken the message: not a plain failure either
    tg.fail = lambda *_: None
    for error in (asyncpg.CannotConnectNowError("starting up"), asyncpg.InterfaceError("closed"), socket.gaierror("db")):
        with patch.object(writes.journal, "write", AsyncMock(side_effect=error)):
            await refused(w.act({"action": "send", "chat": OLENA, "text": "без бази"}), "невідомо")
    with patch.object(writes.permits, "check", AsyncMock(side_effect=asyncpg.InterfaceError("closed"))):   # and before that it is one
        try:
            await w.act({"action": "send", "chat": OLENA, "text": "без бази"})
            raise AssertionError("not refused")
        except asyncpg.InterfaceError:
            pass
    await told()
    # the connection is gone for good, and the process ends with it: not before the owner is told
    ended = asyncio.Event()
    tg.run_until_disconnected = ended.wait

    def broken(name, r):
        if name == "messages.SendMessageRequest":
            ended.set()
            return ConnectionError("away")
    tg.fail, slow = broken, writes.journal.told

    async def slowly(*a, **k):
        await asyncio.sleep(0.2)
        return await slow(*a, **k)
    with patch.object(writes.journal, "told", slowly):
        end, doing = asyncio.create_task(w.until_disconnected()), asyncio.create_task(w.act({"action": "send", "chat": OLENA, "text": "останнє"}))
        await asyncio.wait_for(end, 5)
        await one("the end", "останнє")
        await refused(doing, "невідомо")
    # it may end in other ways: what is on its way is cancelled, or fails with what no request gets otherwise
    for end in (asyncio.CancelledError(), errors.InvalidBufferError(b"\x53\xfe\xff\xff"), errors.AuthKeyNotFound()):
        w.over, tg.fail = False, lambda name, r, end=end: end if name == "messages.SendMessageRequest" else None
        await refused(w.act({"action": "send", "chat": OLENA, "text": "на кінці"}), "невідомо")
        await one(end, "на кінці")
    # but an act that is itself cancelled stays so
    waits = asyncio.Event()

    async def held(*_a, **_k):
        waits.set()
        await asyncio.sleep(60)
    with patch.object(writes.permits, "check", held):
        doing = asyncio.create_task(w.act({"action": "send", "chat": OLENA, "text": "скасоване"}))
        await waits.wait()
        doing.cancel()
        assert isinstance((await asyncio.gather(doing, return_exceptions=True))[0], asyncio.CancelledError)
    # those that wait for their turn when it ends have not left: nobody is told that they may have
    ended = asyncio.Event()
    tg.run_until_disconnected, tg.fail = ended.wait, broken
    with patch.object(writes.journal, "told", slowly):
        end = asyncio.create_task(w.until_disconnected())
        doing = [asyncio.create_task(w.act({"action": "send", "chat": OLENA, "text": t})) for t in ("раз", "два", "три")]
        await asyncio.wait_for(end, 5)
        await refused(doing[0], "невідомо")
        for d in doing[1:]:
            assert "невідомо" not in await refused(d, "не зроблено")
        await one("the queue", "раз")
    w.over = False
    # Telegram cannot be read: a message is not taken for one that is gone
    tg.fail = lambda *_: None
    r = await w.act({"action": "send", "chat": TEAM, "text": "на місці"})
    tg.fail = lambda name, r: ValueError("Request was unsuccessful 6 time(s)") if name == "channels.GetMessagesRequest" else None
    for undo in (w.act({"action": "undo", "change": r["change"]}), w.undo(r["change"], owner=True)):
        await refused(undo, "спробуй пізніше")
    assert tg.chats[TEAM][-1].message == "на місці" and not await DB.fetchval("SELECT undone_at FROM audit WHERE id = $1", r["change"])
    tg.fail = lambda *_: None
    assert await w.undo(r["change"], owner=True) and tg.chats[TEAM][-1].message != "на місці"
    await told()
    # what never left is not called unknown, and nobody has to be told of it
    tg.fail = lambda name, r: errors.ChatWriteForbiddenError(r) if name == "messages.SendMessageRequest" else None
    assert "невідомо" not in await refused(w.act({"action": "send", "chat": OLENA, "text": "восьме"}), "не можна писати") and not await told()
    # sent, and Telegram does not say which message it is: the owner reads the words all the same
    came = iter((lost,))

    def nameless(name, r):
        if name == "messages.SendMessageRequest" and next(came, None):
            tg.messages_SendMessageRequest(r)
            return lost
        return errors.FloodWaitError(r, 300) if name == "messages.GetHistoryRequest" else None
    tg.fail = nameless
    r = await w.act({"action": "send", "chat": OLENA, "text": "девʼяте"})
    rows = await told()
    assert r["msg_id"] is None and len(rows) == 1 and "девʼяте" in rows[0][0] and rows[0][1:] == (None, "agent", None, OLENA, 1), (r, rows)
    tg.fail = lambda *_: None
    # the owner takes the chat back while the request is being prepared
    tg.topics[TEAM], real = [topic(1, "General"), topic(7, "Ціни")], w._topic
    for sql in ("DELETE FROM direct_chats", f"INSERT INTO closed_chats (chat_id) VALUES ({TEAM})"):
        async def meanwhile(*a):
            await DB.execute(sql)
            return await real(*a)
        had = len(tg.chats[TEAM])
        with patch.object(w, "_topic", meanwhile):
            await refused(w.act({"action": "send", "chat": TEAM, "topic": 7, "text": "запізно"}), "дозвол")
        assert len(tg.chats[TEAM]) == had
        await DB.execute("DELETE FROM closed_chats")
        await permits.allow(DB, TEAM, "", True)
    # a message the owner has rewritten himself since is his: the agent does not delete it, he may
    r = await w.act({"action": "send", "chat": TEAM, "text": "чорновик"})
    mine = tg.chats[TEAM][-1]
    mine.message = "власникові слова"
    await refused(w.act({"action": "undo", "change": r["change"]}), "ще раз")
    assert mine in tg.chats[TEAM] and await w.undo(r["change"], owner=True) and mine not in tg.chats[TEAM]
    r = await w.act({"action": "send", "chat": TEAM, "text": "одне"})
    fixed = await w.act({"action": "edit", "chat": TEAM, "msg_id": r["msg_id"], "text": "друге"})
    await refused(w.act({"action": "undo", "change": r["change"]}), "ще раз")
    assert (await w.act({"action": "undo", "change": fixed["change"]}))["text"] and (await w.act({"action": "undo", "change": r["change"]}))["text"]


def hence(minutes: float) -> str:
    """So many minutes from now, as a tool gives it to the collector."""
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).replace(microsecond=0).isoformat()


async def journal_of(n: int):
    return await DB.fetchrow("SELECT * FROM audit WHERE id = $1", n)


async def write_scheduled() -> None:
    """At once, in a chat that the owner has chosen for it: scheduled, changed, taken back. A number of the queue is never taken for that of a
    message, and what has gone is never called undone."""
    tg, col, w = await written(OLENA, TEAM)
    tg.topics[TEAM] = [topic(1, "General"), topic(7, "Ціни")]
    hers = tg.chats[OLENA][0]
    b, day, soon = {"action": "send", "chat": OLENA, "text": "**Добрий** ранок", "markdown": True}, hence(1440), hence(5)
    await refused(w.act({**b, "at": day}), "дозвол")
    for chat in (OLENA, TEAM):
        await permits.allow(DB, chat, "", True)
    r = await w.act({**b, "at": day})
    m = tg.queue[OLENA][0]
    assert (m.id, m.message, m.date.isoformat(), len(tg.chats[OLENA])) == (hers.id, "Добрий ранок", day, 1) and r["scheduled"] == 5 and r["msg_id"] is None, (r, m)
    assert "[s5]" in r["text"] and permits.clock(day) in r["text"] and "Добрий" not in r["text"], r
    j = await journal_of(r["change"])
    assert j["made_by"] == "agent" and "Добрий ранок" in j["text"] and "[s5]" in j["text"] and "ранок" not in j["became"] and json.loads(j["ref"]) == {"what": "scheduled", "chat": OLENA, "msg": 5}, tuple(j)
    data = await held(PDF, "ціни.pdf")
    await w.act({"action": "send", "chat": TEAM, "text": "", "topic": 7, "at": day, **data})
    assert tg.queue[TEAM][0].file.name == "ціни.pdf" and tg.queue[TEAM][0].date.isoformat() == day
    # by time, not by number; the owner's own too, and what says whose it is
    second = await w.act({"action": "send", "chat": OLENA, "text": "друге", "at": soon})
    tg.queue[OLENA].insert(1, T.Message(id=9, peer_id=T.PeerUser(OLENA), date=permits.ONLINE, message="моє", out=True, from_id=T.PeerUser(ME), schedule_repeat_period=86400))
    async with served(col) as ask:
        got = (await ask("/scheduled", chat=OLENA, quote=300)).json()["messages"]
        assert [(x["msg_id"], x["own"]) for x in got] == [(6, True), (5, True), (9, False)] and got[1]["date"] == day, got
        assert got[1]["said"] == f's5, {permits.clock(day)}: "Добрий ранок"' and got[2]["said"] == 's9, коли адресат буде в мережі, повторюється: "моє"' and len(got[0]["mark"]) == 64, got
        assert [x["repeats"] for x in got] == [False, False, True], got
        del col.peers[TEAM]   # of a forum that is saved the server of the tools has the names
        [there] = (await ask("/scheduled", chat=TEAM)).json()["messages"]
        assert (there["topic_id"], there["topic"]) == (7, "Ціни"), there
        assert "said" not in (await ask("/scheduled", chat=OLENA)).json()["messages"][0]
        await permits.set_level(DB, "self")
        assert (await ask("/scheduled", chat=OLENA)).status_code == 403
        await permits.set_level(DB, "send")
        await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", OLENA)
        assert (await ask("/scheduled", chat=OLENA)).status_code == 403
        await DB.execute("DELETE FROM closed_chats")
    # another text at the same time, another time of the same text. The message of that number stays as it is
    change = {"action": "edit", "chat": OLENA, "later": 5}
    text = await w.act({**change, "text": "Добрий *вечір*", "markdown": True})
    assert (m.message, m.entities, m.date.isoformat()) == ("Добрий вечір", [T.MessageEntityItalic(7, 5)], day) and "Добрий вечір" in (await journal_of(text["change"]))["text"], m
    assert (await w.act({**change, "text": "Добрий *вечір*", "markdown": True, "at": day}))["change"] is None
    later = hence(2880)   # asked for once: a second may pass before the check
    moved = await w.act({**change, "at": later})
    assert m.message == "Добрий вечір" and m.entities == [T.MessageEntityItalic(7, 5)] and m.date.isoformat() == later and hers.message == f"слово {OLENA}", m
    # and back, one after another
    await refused(w.act({"action": "undo", "change": text["change"]}), "ще раз")
    for r, state in ((moved, ("Добрий вечір", day)), (text, ("Добрий ранок", day))):
        assert (await w.act({"action": "undo", "change": r["change"]}))["text"] and (m.message, m.date.isoformat()) == state, m
    assert m.entities == [T.MessageEntityBold(0, 6)]
    again = await DB.fetchval("SELECT max(id) FROM audit")   # and what was undone is done again
    assert await w.act({"action": "undo", "change": again}) and (m.message, m.entities) == ("Добрий вечір", [T.MessageEntityItalic(7, 5)])
    assert await w.act({"action": "undo", "change": await DB.fetchval("SELECT max(id) FROM audit")}) and m.message == "Добрий ранок"
    # the owner's own an agent does not touch at once, nor what the owner has moved
    for x in ({"later": 9, "text": "ні"}, {"later": 9, "action": "cancel"}):
        await refused(w.act({**change, **x}), "сам")
    m.date += timedelta(minutes=1)
    await refused(w.act({**change, "text": "ні"}), "сам")
    await refused(w.act({"action": "undo", "change": j["id"]}), "ще раз")
    m.date -= timedelta(minutes=1)
    # it has gone meanwhile: nothing calls that undone, and the message is not touched
    tg.due(OLENA, 6)
    for x in ({"action": "undo", "change": second["change"]}, {**change, "later": 6, "text": "ні"}, {"action": "cancel", "chat": OLENA, "later": 6}):
        await refused(w.act(x), "надіслано або скасовано")
    await refused(w.undo(second["change"], owner=True), "надіслано або скасовано")
    assert tg.chats[OLENA][-1].message == "друге" and not (await journal_of(second["change"]))["undone_at"]
    # cancelled both ways
    kept = [x.id for x in tg.queue[OLENA]]
    assert (await w.act({"action": "undo", "change": j["id"]}))["text"] and [x.id for x in tg.queue[OLENA]] == [n for n in kept if n != 5] and len(tg.chats[OLENA]) == 2
    third = await w.act({"action": "send", "chat": OLENA, "text": "третє", "at": day})
    said = await w.act({"action": "cancel", "chat": OLENA, "later": third["scheduled"]})
    assert f"s{third['scheduled']}" in said["text"] and [x.id for x in tg.queue[OLENA]] == [9] and (await journal_of(third["change"]))["undone_at"]
    # too late: nothing goes, neither in time nor at once
    had = len(tg.wrote)
    for x in ({**b, "at": hence(0.1)}, {**b, "at": hence(-60)}):
        await refused(w.act(x), "минув")
    assert len(tg.wrote) == had
    r = await w.act({"action": "send", "chat": OLENA, "text": "ще", "at": soon})
    r = await w.act({"action": "edit", "chat": OLENA, "later": r["scheduled"], "at": day})
    await DB.execute("UPDATE audit SET was = replace(was, $2, $3) WHERE id = $1", r["change"], soon, hence(-1))
    await refused(w.act({"action": "undo", "change": r["change"]}), "минув")
    # taken without an answer: it is not scheduled twice, and its number is found in the queue
    failing(tg, "messages.SendMessageRequest", LOST_ON_THE_WAY[0], taken=True)
    r = await w.act({"action": "send", "chat": OLENA, "text": "одне", "at": day})
    assert [x.id for x in tg.queue[OLENA] if x.message == "одне"] == [r["scheduled"]] and (await journal_of(r["change"]))["ref"], r
    # nor found there: it waits all the same, and nobody hears that it was sent
    failing(tg, "messages.SendMessageRequest", LOST_ON_THE_WAY[0], taken=True)
    with patch.object(w, "_queue", AsyncMock(side_effect=PermissionError)):
        r = await w.act({"action": "send", "chat": OLENA, "text": "без номера", "at": day})
    assert r["text"] == f"відкладено, повідомлення на {permits.clock(day)}" and r["change"] is None and tg.queue[OLENA][-1].message == "без номера", r
    # Telegram has sent it at once, and one of which it says nothing is none of both kinds
    for more, want in (([T.UpdateNewMessage(message(OLENA, 77), 1, 1)], (77, None)), ([], (None, None))):
        assert writes._number(tg._updates(T.UpdateMessageID(id=77, random_id=3), *more), 3, True) == want
    # a number is given again once its message has gone: the entry of that one takes nothing back
    tg.queue[OLENA] = []
    first = await w.act({"action": "send", "chat": OLENA, "text": "те саме", "at": day})
    tg.due(OLENA, first["scheduled"])
    second = await w.act({"action": "send", "chat": OLENA, "text": "те саме", "at": day})
    assert second["scheduled"] == first["scheduled"]
    for owner in (False, True):
        await refused(w.undo(first["change"], owner=owner), "надіслано або скасовано")
    assert len(tg.queue[OLENA]) == 1 and await w.undo(second["change"], owner=True) and not tg.queue[OLENA]
    failing(tg, "messages.SendMessageRequest", errors.ScheduleTooMuchError(None))
    await refused(w.act({**b, "at": day}), "сто")


async def scheduled_touched() -> None:
    """The owner has changed in Telegram what an agent has scheduled: an agent asks about it from then on, and he still cancels it. One of his
    own that has got the number of it is left alone."""
    tg, col, w = await written(OLENA)
    await permits.allow(DB, OLENA, "", True)
    day, two, pdf = hence(1440), hence(2880), await held(PDF, "ціни.pdf")

    async def made() -> tuple:
        tg.queue[OLENA] = []
        change = (await w.act({"action": "send", "chat": OLENA, "text": "ціни", "at": day, **pdf}))["change"]
        assert [own for _, own in await w.queue(peer(OLENA))] == [True]
        return change, tg.queue[OLENA][0]

    async def no_longer_own() -> None:
        assert [own for _, own in await w.queue(peer(OLENA))] == [False]
        for x in ({"action": "edit", "text": "ні"}, {"action": "cancel"}):
            await refused(w.act({"chat": OLENA, "later": 5, **x}), "сам")
    one = {"media": doc(9, "інше.pdf"), "schedule_repeat_period": 86400, "message": "нові ціни", "date": permits.still(two)}
    for what, value in one.items():
        change, m = await made()
        setattr(m, what, value)
        await no_longer_own()
        await refused(w.act({"action": "undo", "change": change}), "ще раз")
        assert await w.undo(change, owner=True) and not tg.queue[OLENA], what
    # what he has confirmed leaves the rest of it as he has made it
    change, m = await made()
    m.schedule_repeat_period = 86400
    n = await approved(tg, "edit", OLENA, later=5, text="інші ціни")
    assert await w.answer() and (await ended(n))[0] == "done" and (m.message, m.schedule_repeat_period, m.file.name) == ("інші ціни", 86400, "ціни.pdf"), await ended(n)
    # an entry that does not tell of the file nor of the repetition
    change, m = await made()
    await DB.execute("UPDATE audit SET became = $2 WHERE id = $1", change, json.dumps({k: v for k, v in json.loads((await journal_of(change))["became"]).items() if k in ("said", "at")}))
    await no_longer_own()
    # another one under the same number: ours was sent before its time, or in time and he cancels late
    for other in ("message", "media"):
        change, m = await made()
        m.date = permits.still(two)
        setattr(m, other, one[other])
        await refused(w.undo(change, owner=True), "ще раз")
        assert tg.queue[OLENA] == [m], other
    change, m = await made()
    [r] = await ahead.found(DB)
    await ahead.settle(DB, [r], True, "panel")
    await DB.execute("UPDATE audit SET became = replace(became, $2, $3) WHERE id = $1", change, day, hence(-1))   # its time came with no connection
    await DB.execute("UPDATE requests SET decided_at = now() - interval '5 hours'")
    assert await w.answer() and tg.queue[OLENA] == [m] and "надіслано або скасовано" in (await ended(await DB.fetchval("SELECT max(id) FROM requests")))[1]
    # moved by an agent since: how it was left last is what counts
    change, m = await made()
    await w.act({"action": "edit", "chat": OLENA, "later": 5, "text": "інші ціни", "at": two})
    await DB.execute("UPDATE audit SET became = replace(became, $2, $3) WHERE id = $1", change, day, hence(-1))
    assert await w.undo(change, owner=True) and not tg.queue[OLENA]


async def write_scheduled_confirmed() -> None:
    """Where the owner confirms: he is shown the message with its time, and it is looked at again before it is done."""
    tg, col, w = await written(OLENA, TEAM)
    day, two = hence(1440), hence(2880)

    async def done(kind: str, *words: str, **body) -> tuple:
        n = body.pop("n", None) or await approved(tg, kind, OLENA, **body)
        await w.answer()
        status, result = await ended(n)
        assert status == ("failed" if words else "done") and all(x in result for x in words), (kind, body, status, result)
        return n, result

    async def words(n: int) -> str:
        return confirm.text(await DB.fetchrow("SELECT * FROM requests WHERE id = $1", n))
    n, result = await done("send", text="Добрий ранок", at=day)
    m = tg.queue[OLENA][0]
    assert result == "відкладено [s5]" and m.date.isoformat() == day and len(tg.chats[OLENA]) == 1
    assert (await words(n)).endswith(f" {permits.clock(day)}\n\nДобрий ранок") and (await words(n)).startswith("Написати в"), await words(n)
    j = await DB.fetchrow("SELECT * FROM audit ORDER BY id DESC LIMIT 1")
    assert j["made_by"] == "owner" and "[s5]" in j["text"], tuple(j)
    # confirmed by the owner, it is not the agent's own any more
    await permits.allow(DB, OLENA, "", True)
    await refused(w.act({"action": "cancel", "chat": OLENA, "later": 5}), "сам")
    await permits.allow(DB, OLENA, "", False)
    n, _ = await done("edit", later=5, at=two)
    assert m.message == "Добрий ранок" and m.date.isoformat() == two and f"відкладене повідомлення s5, {permits.clock(day)}" in await words(n) and f"Новий час: {permits.clock(two)}" in await words(n)
    n, _ = await done("edit", later=5, text="Добрий *день*", markdown=True)
    assert m.message == "Добрий день" and m.date.isoformat() == two and "Новий час" not in await words(n)
    # the owner has moved it since, or written another text
    for change in (lambda: setattr(m, "date", m.date + timedelta(minutes=1)), lambda: setattr(m, "message", m.message + "!")):
        for kind, body in (("edit", {"text": "ні"}), ("delete", {})):
            n, had = await approved(tg, kind, OLENA, later=5, **body), len(tg.wrote)
            change()
            await done(kind, confirm.CHANGED, n=n)
            assert len(tg.wrote) == had
    # his yes came too late for its time, but not for the message as it stands
    for kind, body in (("send", {"text": "пізно"}), ("edit", {"later": 5})):
        await done(kind, "минув", at=hence(-1), **body)
    # but what is not to be sent does not go because there was no connection for hours, nor because something else fails before it
    first = await approved(tg, "send", TEAM, text="", **await held(PDF, "ціни.pdf"))
    n = await approved(tg, "delete", OLENA, ago=300, later=5)
    await confirm.tidy(DB)
    failing(tg, "upload.SaveFilePartRequest", LOST_ON_THE_WAY[0], times=99)
    with patch.object(writes, "BREATH", 0):
        assert not await w.answer() and ((await ended(first))[0], (await ended(n))[0]) == ("approved", "done"), await ended(n)
    tg.fail = lambda *_: None
    assert await w.answer() and (await ended(first))[0] == "done"
    assert not tg.queue[OLENA] and (await words(n)).startswith("Скасувати в") and "відкладене повідомлення s5" in await words(n) and len(tg.chats[OLENA]) == 1
    assert (await journal_of(j["id"]))["undone_at"], "there is nothing more to take back"
    # it went, or was cancelled, while he was thinking: that is no "done"
    await done("send", text="ще", at=day)
    for kind, body in (("edit", {"text": "ні"}), ("delete", {})):
        n = await approved(tg, kind, OLENA, later=5, **body)
        gone, tg.queue[OLENA] = tg.queue[OLENA], []
        await done(kind, "надіслано або скасовано", n=n)
        tg.queue[OLENA] = gone
    # one or the other number, a time only for what waits for it
    for kind, body in (("edit", {"later": 5, "msg_id": 5, "text": "x"}), ("edit", {"later": 5}), ("delete", {"later": 5, "at": day}), ("send", {"text": "x", "at": "2027-01-01 10:00"}),
                       ("send", {"text": "x", "at": ""})):
        await done(kind, confirm.BROKEN, **body)
    n = await approved(tg, "edit", OLENA, msg_id=5, text="x", at=day)
    await done("edit", confirm.BROKEN, n=n)
    # broken off after Telegram had taken it: not done twice
    n = await approved(tg, "send", OLENA, text="раз", at=day)
    failing(tg, "messages.SendMessageRequest", ConnectionError(), taken=True)
    await w.answer()
    tg.fail = lambda *_: None
    await done("send", n=n)
    assert [x.message for x in tg.queue[OLENA]] == ["ще", "раз"]
    n = await approved(tg, "edit", OLENA, later=6, text="два")
    failing(tg, "messages.EditMessageRequest", ConnectionError(), taken=True)
    await w.answer()
    tg.fail = lambda *_: None
    await done("edit", n=n)
    assert [x.message for x in tg.queue[OLENA]] == ["ще", "два"] and await DB.fetchval("SELECT count(*) FROM audit WHERE text LIKE '%змінено відкладене%s6%'") == 1


async def scheduled_ahead() -> None:
    """What is still to be sent when the owner takes writing away or hides the chat: how many there are, and they are cancelled wherever they
    are and however long there was no connection."""
    tg, col, w = await written(OLENA, TEAM, OTHER)
    for chat in (OLENA, TEAM):
        await permits.allow(DB, chat, "", True)
    day = hence(1440)
    made = [await w.act({"action": "send", "chat": chat, "text": "таємне", "at": day}) for chat in (OLENA, OLENA, TEAM, TEAM)]
    await approved(tg, "send", OTHER, text="підтверджене", at=day)
    await w.answer()
    await w.act({"action": "undo", "change": made[1]["change"]})
    moved = await w.act({"action": "edit", "chat": TEAM, "later": 6, "at": hence(10), "text": "таємне друге"})

    async def there() -> list[tuple]:
        return [(r["chat_id"], json.loads(r["ref"])["msg"], r["own"], r["seen"]) for r in await ahead.found(DB)]
    every = [(OLENA, 5, True, True), (TEAM, 5, True, True), (TEAM, 6, True, True), (OTHER, 5, False, True)]
    assert await there() == every, await there()
    # its time as it was left last
    with patch.object(ahead, "datetime", SimpleNamespace(fromisoformat=datetime.fromisoformat, now=lambda tz: datetime.now(tz) + timedelta(minutes=20))):
        assert await there() == [x for x in every if x[1] != 6]
    await sight.choose(DB, [TEAM], "", True)
    await sight.only(DB, True)
    assert [x[3] for x in await there()] == [False, True, True, False]
    await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", TEAM)
    assert not any(x[3] for x in await there())
    # what is saved of the chat is deleted: the words go, and it can still be told and cancelled
    await DB.execute("DELETE FROM chat_rules")
    await DB.execute("INSERT INTO purge_requests (chat_id) VALUES ($1)", TEAM)
    await until_sleep(col.poll_loop())
    assert (await journal_of(moved["change"]))["was"] is None and not await DB.fetchval("SELECT count(*) FROM audit WHERE chat_id = $1 AND concat(text, was, became) LIKE '%таємне%'", TEAM)
    assert [x[:2] for x in await there()] == [x[:2] for x in every]
    # the journal is kept 90 days, a message may wait for a year
    await DB.execute("UPDATE audit SET sent_at = now() - interval '91 days'")
    with patch.object(notify, "send", AsyncMock()):
        await notify.send_audit(DB)
    assert await DB.fetchval("SELECT count(*) FROM audit") == 5 and [x[:2] for x in await there()] == [x[:2] for x in every]
    # he is asked first; left alone they stay
    left = await ahead.found(DB)
    try:
        await ahead.settle(DB, left, None, "panel")
        raise AssertionError("not asked")
    except ahead.Ahead as e:
        assert e.n == 4 and "4" in str(e)
    assert await ahead.settle(DB, left, False, "panel") == 0 == await DB.fetchval("SELECT count(*) FROM requests WHERE kind = 'undo'")
    # cancelled though writing is off, the chat is closed or hidden, the text is another one since, and Telegram was away for days
    await permits.set_level(DB, "off")
    tg.queue[OLENA][0].message = "інше"
    for _ in range(2):   # and once more does nothing more
        assert await ahead.settle(DB, left, True, "panel") == 4
    assert await DB.fetchval("SELECT count(*) FROM requests WHERE kind = 'undo'") == 4
    await DB.execute("UPDATE requests SET decided_at = now() - interval '3 days' WHERE kind = 'undo'")
    await confirm.tidy(DB)
    w.made[True].extend([time.monotonic()] * writes.PACE)   # as many as there are, at once
    failing(tg, "messages.DeleteScheduledMessagesRequest", errors.FloodWaitError(None, 7))
    assert not await w.answer(), "put off, not given up"
    assert await w.answer() and not any(tg.queue.values()), tg.queue
    assert await DB.fetchval("SELECT count(*) FROM requests WHERE kind = 'undo' AND status = 'done'") == 4 and not await there()
    # an ordinary message of a closed chat stays out of reach, as before
    await permits.set_level(DB, "send")
    await DB.execute("DELETE FROM chosen_only")
    await permits.allow(DB, OLENA, "", True)   # as it was hidden, it was taken off the list
    r = await w.act({"action": "send", "chat": OLENA, "text": "звичайне"})
    await DB.execute("INSERT INTO closed_chats (chat_id) VALUES ($1)", OLENA)
    await refused(w.undo(r["change"], owner=True), "закрив")


async def write_undone_told() -> None:
    """What somebody could have read before it was deleted is told all the same: to whom, and the words."""
    tg, col, w = await written(OLENA)
    await permits.allow(DB, OLENA, "", True)

    async def bot() -> list[str]:
        with patch.object(notify, "send", AsyncMock()) as send:
            await notify.send_audit(DB)
        return [html.unescape(ln.split(" ", 2)[2]).replace("\u2060", "") for ln in send.call_args[0][0].split("\n")[1:]]
    r = await w.act({"action": "send", "chat": OLENA, "text": "[рахунок](https://example.com/pay) на іншу картку", "markdown": True})
    await w.act({"action": "undo", "change": r["change"]})
    line, = await bot()
    assert line.startswith('зроблено і скасовано: Telegram, "Олена"') and line.endswith(': повідомлення [6] "[посилання] рахунок на іншу картку"'), line
    r = await w.act({"action": "send", "chat": OLENA, "text": "ще раз"})
    assert "ще раз" in (await bot())[0]
    await w.act({"action": "undo", "change": r["change"]})
    line, = await bot()
    assert re.fullmatch(rf"""скасовано #{r['change']}: Telegram, "Олена".*: повідомлення \[\d\]""", line) and len(tg.chats[OLENA]) == 1, line

    # the chat has got another name in between: the same change all the same
    async def called(name: str) -> None:
        for table in ("chats", "dialogs"):
            await DB.execute(f"UPDATE {table} SET title = $2 WHERE id = $1", OLENA, name)
    r = await w.act({"action": "archive", "chat": OLENA})
    await called("Олена Нова")
    await w.act({"action": "undo", "change": r["change"]})
    line, = await bot()
    assert line.startswith('зроблено і скасовано: Telegram, "Олена"') and "Нова" not in line, line
    r = await w.act({"action": "archive", "chat": OLENA})
    await bot()
    await called("Олена")
    await w.act({"action": "undo", "change": r["change"]})
    line, = await bot()
    assert line.startswith(f"""скасовано #{r['change']}: Telegram, "Олена Нова\""""), line
    await called("Олена\nі Ко")   # one line all the same
    r = await w.act({"action": "archive", "chat": OLENA})
    await w.act({"action": "undo", "change": r["change"]})
    line, = await bot()
    assert line.startswith('зроблено і скасовано: Telegram, "Олена і Ко"'), line
    # a chat named so that what is done in it reads as an undoing: it is done, and he is told so
    await called("А: б")
    for told_first in (False, True):
        r = await w.act({"action": "archive", "chat": OLENA})
        if told_first:
            await bot()
        await w.undo(r["change"], owner=True)
        text = await DB.fetchval("SELECT text FROM audit WHERE id = $1", r["change"])
        await called(f"""А: скасовано зміну #{r['change']}: {text.split('"', 2)[0]}"А: б""")
        r = await w.act({"action": "archive", "chat": OLENA})
        assert await DB.fetchval("SELECT text FROM audit WHERE id = $1", r["change"]) == f'Telegram, "А: скасовано зміну #{r["change"] - 2}: {text}', "or the test is of nothing"
        got = await bot()
        assert not any(x.startswith("скасовано #") or x.startswith("зроблено і скасовано") for x in got) and got[-1].startswith('Telegram, "А: скасовано зміну'), got
        await w.undo(r["change"], owner=True)
        await called("А: б")
    # of a change that was only counted he has not been told: its undoing says it whole
    await called("Олена")
    w.made[False].clear()
    for i in range(17):
        r = await w.act({"action": "send", "chat": OLENA, "text": f"слово номер {i}"})
    got = await bot()
    assert len(got) == 16 and "слово номер 16" not in " ".join(got), got
    await w.act({"action": "undo", "change": r["change"]})
    line, = await bot()
    assert line.startswith(f"скасовано #{r['change']}: Telegram") and line.endswith('"слово номер 16"'), line


async def write_forgotten() -> None:
    """What is saved of a chat is deleted: with it go the words of that chat in the requests and in the journal, those of others stay."""
    tg, col, w = await written(OLENA, TEAM)
    for chat in (OLENA, TEAM):
        await permits.allow(DB, chat, "", True)
        await w.act({"action": "send", "chat": chat, "text": "таємне"})
        tg.chats[chat][0].out = True
        await approved(tg, "edit", chat, msg_id=tg.chats[chat][0].id, text="таємне")
        await w.act({"action": "draft", "chat": chat, "text": "таємне"})
        await w.act({"action": "archive", "chat": chat})
    await approved(tg, "forward", TEAM, msg_id=5, from_chat=OLENA)
    await w.answer()
    tg.chats[OLENA][0].message = "чуже таємне"
    await w.act({"action": "forward", "chat": OLENA, "msg_id": tg.chats[OLENA][0].id, "to": TEAM})
    assert await DB.fetchval("SELECT count(*) FROM audit WHERE text LIKE '%чуже таємне%'") == 1
    # one he is still asked about goes too, one that is being done is soon over
    await DB.execute("INSERT INTO requests (account_id, kind, payload, chat_id) VALUES (1, 'send', '{}', $1)", OLENA)
    await DB.execute("INSERT INTO requests (account_id, kind, payload, chat_id, from_chat) VALUES (1, 'forward', '{}', $1, $2)", TEAM, OLENA)
    doing = await DB.fetchval("INSERT INTO requests (account_id, kind, payload, chat_id, status, decided_at) VALUES (1, 'send', '{}', $1, 'approved', now()) RETURNING id", OLENA)
    await DB.execute("UPDATE chat_rules SET mode = 'exclude' WHERE chat_id = $1", OLENA)
    await DB.execute("INSERT INTO purge_requests (chat_id) VALUES ($1)", OLENA)
    await until_sleep(col.poll_loop())
    left = [tuple(r) for r in await DB.fetch("SELECT chat_id, from_chat FROM requests WHERE id <> $1", doing)]
    assert left == [(TEAM, None)] and await DB.fetchval("SELECT count(*) FROM requests WHERE id = $1", doing) == 1, left
    assert not await DB.fetchval("SELECT count(*) FROM audit WHERE text LIKE '%чуже таємне%'")
    kinds = {(r["chat_id"], json.loads(r["ref"])["what"]): (r["kind"], r["was"], r["became"]) for r in await DB.fetch("SELECT * FROM audit WHERE ref LIKE '%what%'")}
    assert kinds[OLENA, "text"] == kinds[OLENA, "draft"] == (None, None, None), kinds
    assert kinds[OLENA, "archived"][0] == "telegram" and "таємне" in kinds[TEAM, "text"][2] and "таємне" in kinds[TEAM, "draft"][2], kinds
    texts = {r["chat_id"]: r["t"] for r in await DB.fetch("SELECT chat_id, string_agg(text, ' ') AS t FROM audit WHERE ref LIKE '%\"message\"%' GROUP BY 1")}
    assert "таємне" in texts[TEAM] and "таємне" not in texts[OLENA] and "повідомлення [" in texts[OLENA], texts


async def write_asked() -> None:
    """Over the internal API: what the tools get."""
    tg, col, _ = await written(OLENA, level="self")
    async with served(col) as ask:
        r = await ask("/act", action="note", text="запис")
        assert r.status_code == 200 and r.json()["change"] and "запис" not in r.json()["text"], r.text
        assert (await ask("/act", action="undo", change=r.json()["change"])).status_code == 200 and tg.chats[ME] == []
        r = await ask("/act", action="read", chat=OLENA)
        assert r.status_code == 403 and "вимкнено" in r.json()["error"]
        r = await ask("/act", action="draft", chat=OLENA)
        assert r.status_code == 400
        assert (await ask("/act", action="undo", change=404)).status_code == 400
        # a message to ask the owner about
        tg.chats[OLENA][0].message = "Перший\u202e рядок\nдругий"
        tg.chats[OLENA][0].entities = [T.MessageEntityTextUrl(0, 6, "https://інше.example/шлях")]
        r = (await ask("/message", chat=OLENA, msg_id=5, quote=300)).json()
        assert r["said"] == '5 ("Олена"): "[посилання: https://інше.example/шлях] Перший рядок другий"' and len(r["mark"]) == 64, r
        assert "said" not in (await ask("/message", chat=OLENA, msg_id=5)).json()
        r = (await ask("/message", chat=OLENA, msg_id=5, quote=3)).json()
        assert r["said"] == '5 ("Олена"): "[по…" (і ще символів: 55)', r


CHECKS = (which_chats, closed_chats, closed_group_grew, reading, quiet_chats, told_to_wait, edits, links_kept, quotes_kept, reactions_kept,
          polls_kept, rich_kept, reaction_is_no_edit, reaction_on_its_own, silence_reactions, read_once_more, files, one_broken_chat,
          room, asked_to_forget, replaced_photo, replaced_meanwhile,
          replaced_same_size, replaced_big, progress, deeper, deletions, deletion_takes_all, new_before_old, history_in_turns, deletions_in_the_digest, deleted_while_off, deleted_while_reading, edited_and_deleted, grown_group, grown_wakes, grown_before, grown_team, heartbeat,
          silence, silence_cut_short, silence_short_chat, silence_all_gone, silence_many_gone, silence_meanwhile,
          silence_busy_chat, file_trouble, seen_once, limits_raised, stored_while_cleaning, changed_while_downloading, downloaded_and_changed_at_once, full_disk, asked_once, flood, unreadable_chats, unreadable_again, database_away, telegram_away,
          new_chat_hiccup, asked_in_the_pause, list_refused, lost_login, account_process, foreign_session, login_gone, without_login, busy_start,
          whose_log, login_folder, live_reads, public_search, chosen_live, media_search, one_topic, unread_everywhere,
          write_guard, write_sent_once, write_for_oneself, write_brings_back_whole, write_formatted, write_files, write_files_broken_off, write_files_at_once, files_held, write_refused, chosen_writes, write_confirmed, write_as_shown, write_broken_off,
          write_kept_in_step, write_taken_back, write_at_once, write_in_doubt, write_scheduled, scheduled_touched, write_scheduled_confirmed, scheduled_ahead, write_undone_told, write_forgotten, write_asked)


async def main() -> None:
    logging.disable(logging.CRITICAL)   # most checks are about failures: their tracebacks would look like one of the test
    for check in CHECKS:
        await check()
    print("collector checks passed")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
