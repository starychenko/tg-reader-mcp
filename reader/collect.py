# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Collector: the owner's account as a Telegram client that reads, and writes only by a permit (writes.py). The only process that holds the session.

What is saved: chats of the folders READ_FOLDERS plus chats the owner added through the MCP (chat_rules
"include"), minus chats he excluded ("exclude"). New messages come by polling each saved chat from a watermark
that only polling advances, so a restart never leaves a gap. Live events are used only for edits, reactions and deletions;
those of a time when nobody listened are looked for among the last messages of every chat.
Attachments of saved chats (photos, voice, round videos and documents, up to MEDIA_MAX_MB; no plain videos, gifs
or stickers) are downloaded to /media/acc_<id>.

Live access for the MCP (search and read any chat of the account, download an attachment) is served on the
internal network only (internal.py), through the same client.

That nothing is changed in Telegram is enforced, not just intended: ReadOnlyClient refuses every request that is not a read. The few
that change something (WRITES) pass one by one, each permitted by writes.py after it has looked at what the owner allows.
"""
import asyncio
import contextlib
import errno
import json
import logging
import math
import os
import platform
import re
import shutil
import socket
import sys
import time
from collections import ChainMap
from collections.abc import Container, Mapping
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import asyncpg
from telethon import TelegramClient, events, errors, utils
from telethon.sessions import StringSession
from telethon.tl.custom import Dialog
from telethon.tl.functions.messages import GetDialogFiltersRequest, GetForumTopicsRequest, GetPeerDialogsRequest
from telethon.tl.functions.updates import GetStateRequest
from telethon.tl.types import (
    Channel, ChannelForbidden, Chat, ChatEmpty, ChatForbidden, User, UserEmpty, DialogFilter, DialogFilterChatlist,
    InputDialogPeer, InputPeerSelf, PeerChannel,
    MessageMediaPhoto, MessageMediaDocument, MessageMediaWebPage,
    MessageMediaGeo, MessageMediaContact, MessageMediaPoll, MessageMediaToDo, MessageActionChatMigrateTo, UpdateDialogFilter, UpdateDialogFilters,
    UpdateMessageReactions, UpdateNewMessage,
)

from . import confirm, content, schema, sessions, settings, sight
from .crypto import CryptoError, seal
from .common import MaskSecrets, alert_key, get_state, raise_alert, set_state
from .config import SERVICE_CHATS, cfg
from .lang import SIGN_IN, tr

log = logging.getLogger("collect")

# Exactly the reads this program makes ("module.Name": names repeat across namespaces). Anything else is refused.
ALLOWED = {
    "messages.GetHistoryRequest", "messages.SearchRequest", "messages.SearchGlobalRequest",
    "messages.GetMessagesRequest", "channels.GetMessagesRequest", "messages.GetDialogsRequest",
    "messages.GetPeerDialogsRequest", "messages.GetDialogFiltersRequest", "messages.GetChatsRequest",
    "messages.GetForumTopicsRequest",   # names of forum topics, read only
    "messages.GetRepliesRequest",       # the messages of one topic
    "messages.GetScheduledHistoryRequest",   # what waits for its time in a chat
    "channels.GetChannelsRequest", "users.GetUsersRequest", "contacts.ResolveUsernameRequest",
    # what there is in Telegram besides the owner's chats: by name, by the words of posts (while that is free), like a given channel
    "contacts.SearchRequest", "channels.SearchPostsRequest", "channels.CheckSearchPostsFloodRequest",
    "channels.GetChannelRecommendationsRequest",
    "upload.GetFileRequest", "upload.GetCdnFileRequest", "upload.GetCdnFileHashesRequest",
    "updates.GetStateRequest", "updates.GetDifferenceRequest", "updates.GetChannelDifferenceRequest",
    "help.GetConfigRequest", "help.GetNearestDcRequest",
    "auth.ExportAuthorizationRequest",  # how Telethon reaches files kept on another Telegram data centre
}
LOGIN_REQUESTS = {"auth.SendCodeRequest", "auth.ResendCodeRequest", "auth.SignInRequest",
                  "auth.CheckPasswordRequest", "account.GetPasswordRequest"}
# What agents may do in Telegram if the owner lets them (writes.py). QUIET: nobody else sees it
QUIET = {"messages.SaveDraftRequest", "messages.UpdateDialogFilterRequest", "folders.EditPeerFoldersRequest", "account.UpdateNotifySettingsRequest"}
WRITES = QUIET | {
    "messages.SendMessageRequest", "messages.ForwardMessagesRequest", "messages.EditMessageRequest", "messages.DeleteMessagesRequest",
    "channels.DeleteMessagesRequest", "messages.SendReactionRequest", "messages.ReadHistoryRequest", "channels.ReadHistoryRequest",
    "messages.ReadDiscussionRequest", "messages.SendMediaRequest", "upload.SaveFilePartRequest", "messages.DeleteScheduledMessagesRequest"}
# Telegram turns a voice message into text (lite/reading.py). It changes nothing in a chat, yet it is no mere read: Telegram works on
# the sound and may count it as one of the few free ones. So it is in neither list, and the level of writing does not decide it
HEAR = "messages.TranscribeAudioRequest"

permit: ContextVar[tuple | None] = ContextVar("permit", default=None)   # (the request, the level it is permitted at: "self", "send"; "hear")
for_agent: ContextVar[bool] = ContextVar("for_agent", default=False)   # the request answers the agent, who waits (internal.py)
AGENT_WAITS = 20   # seconds: when Telegram asks for more, the agent is told so instead of being left in silence


def request_name(r) -> str:
    return f"{type(r).__module__.rsplit('.', 1)[-1]}.{type(r).__name__}"


def request_allowed(name: str, login: bool, allowed: set[str] = ALLOWED) -> bool:
    return name in allowed or (login and name in LOGIN_REQUESTS)


def costs(request) -> bool:
    """Telegram may take the owner's stars for it: for a search past the free ones, for a message to who charges for them."""
    return getattr(request, "allow_paid_stars", None) is not None


def write_allowed(request) -> bool:
    """Only the very object that was permitted, not one like it. At the level "self" it is looked at once more where it goes: a
    mistake in the code above must not reach another person, nor a note open an address: Telegram looks at a page to show it."""
    given, level = permit.get() or (None, "")
    name = request_name(request)
    if level == "hear":
        return request is given and name == HEAR
    if request is not given or name not in WRITES or level not in ("self", "send"):
        return False
    if level == "send" or name in QUIET:
        return True
    if name == "messages.SendMessageRequest" and request.no_webpage is not True:
        return False
    to = {"messages.SendMessageRequest": "peer", "messages.ForwardMessagesRequest": "to_peer"}.get(name)
    return isinstance(getattr(request, to), InputPeerSelf) if to else name == "messages.DeleteMessagesRequest" and not request.revoke


class ReadOnlyClient(TelegramClient):
    allowed = ALLOWED     # another set only in reader/connector.py, whose client cannot read chats
    writes = True         # not there either
    login_mode = False
    paced = 0.0           # see pace()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.seen: dict[int, str] = {}   # names of people and chats that came along with the messages

    @TelegramClient.flood_sleep_threshold.getter
    def flood_sleep_threshold(self):
        if permit.get():
            return 0   # said at once: what is done later is done unseen
        return min(self._flood_sleep_threshold, AGENT_WAITS) if for_agent.get() else self._flood_sleep_threshold

    # Telethon asks again when something fails inside Telegram, and then says only how many times it did. A message may have been
    # taken all the same: writes.py has to know, and it is the one to repeat it
    @property
    def _request_retries(self):
        return 0 if permit.get() else self._retries

    @_request_retries.setter
    def _request_retries(self, n) -> None:
        self._retries = n

    @property
    def _raise_last_call_error(self):
        return bool(permit.get()) or self._raise_last

    @_raise_last_call_error.setter
    def _raise_last_call_error(self, on) -> None:
        self._raise_last = on

    async def pace(self) -> None:
        """Ten histories at once, then one a second: 40 in half a minute, of some 60 that Telegram allows. Past them it lets
        nobody read a history for as long, and the agent would wait for what the collector has read."""
        now = time.monotonic()
        self.paced = max(self.paced, now - 10) + 1
        if self.paced > now:
            await asyncio.sleep(self.paced - now)

    async def _call(self, sender, request, ordered=False, flood_sleep_threshold=None):
        """Where every request of Telethon passes, __call__ included: files are downloaded past that one."""
        if utils.is_list_like(request):
            request = list(request)   # looking at a generator would use it up
        for r in (request if isinstance(request, list) else (request,)):
            name = request_name(r)
            if costs(r):
                raise PermissionError(f"{name}: nothing is paid for")
            if not request_allowed(name, self.login_mode, self.allowed) and not (self.writes and r is request and write_allowed(r)):
                log.error("refused Telegram request %s", name)
                raise PermissionError(f"read-only client: {name} is not allowed")
            if name == "messages.GetHistoryRequest" and not for_agent.get():
                await self.pace()
        return self.heard(await super()._call(sender, request, ordered, flood_sleep_threshold))

    def heard(self, answer):
        """Telethon gives a message its sender and its chat; who reacted to it is known by name only from here."""
        self.meet((*(getattr(answer, "users", None) or ()), *(getattr(answer, "chats", None) or ())))
        return answer

    def meet(self, entities) -> None:
        self.seen.update((utils.get_peer_id(e), name) for e in entities if isinstance(e, (User, Chat, Channel)) and (name := person_name(e)))
        while len(self.seen) > SEEN_MAX:
            del self.seen[next(iter(self.seen))]


BACKFILL_BATCH = 400
MARK_EVERY = 100          # new messages between two records of how far a chat is read
CHANNELS = -1000000000000   # ids from here down: supergroups and channels, each with message numbers of its own
SILENCE = timedelta(minutes=10)   # so long without a heartbeat: what was edited and deleted meanwhile is looked for
WELL_AGAIN = timedelta(hours=1)   # a chat read for so long is well again; one that comes and goes is one and the same trouble
REREAD = 100              # the last messages of a chat read again then: one request
SEEN_MAX = 20000          # names kept in memory
ROOM_CHECK = 100 * 1024 ** 2   # downloaded between two looks at MEDIA_MAX_GB
# all of these are siblings in Telethon: none is a kind of another
FLOOD = (errors.FloodWaitError, errors.FloodPremiumWaitError)
# a new sign-in is needed. Not AuthKeyError itself: to Telethon every 406 it does not know is one, a closed topic for one
LOST = (errors.AuthKeyDuplicatedError, errors.UnauthorizedError, errors.AuthKeyNotFound)
# one text however the login was lost: a second one would look like another trouble. Not the command `login`: it signs in
# account 1, whichever account this is
NO_LOGIN_ALERT = tr(f'The program is not signed in to Telegram (the session has been ended or there is none): the owner signs in {SIGN_IN}.',
                    f'Програма не увійшла в Telegram (сесію завершено або її немає): власник входить {SIGN_IN}.') if cfg.lite else \
    tr('The chat reader is not signed in to Telegram (the session has been ended or there is none). '
       'Sign in again in the panel, on the page of accounts.',
       'Читач чатів не увійшов у Telegram (сесію завершено або її немає). '
       'Потрібен новий вхід: панель, Акаунти, "Увійти знову".')


def read_secret(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def make_client(session: str = "", api_id: int = 0, api_hash: str = "", cls: type[ReadOnlyClient] = ReadOnlyClient,
                flood_sleep: int = 60) -> ReadOnlyClient:
    if not api_id and cfg.tg_api_id and cfg.tg_api_hash:
        api_id, api_hash = cfg.tg_api_id, cfg.tg_api_hash
    if not api_id:   # .env without them: the file `login` left
        parts = read_secret(cfg.session_file + ".api").split()
        api_id, api_hash = (int(parts[0]), parts[1]) if len(parts) == 2 else (0, "")
    # what the owner sees in the list of his devices
    device, system, lang = ("Reader (server)", "Linux", "uk") if not cfg.lite else ("Reader (tg-reader-mcp)", platform.system() or "PC", cfg.lang)
    return cls(StringSession(session), api_id, api_hash, device_model=device, system_version=system, app_version="3.0",
               lang_code=lang, system_lang_code=lang, flood_sleep_threshold=flood_sleep)


def chat_kind(entity) -> str:
    if isinstance(entity, User):
        return "bot" if entity.bot else "user"
    if isinstance(entity, Chat):
        return "group"
    if isinstance(entity, Channel):
        return "supergroup" if entity.megagroup else "channel"
    return "other"


def person_name(entity) -> str | None:
    if entity is None:
        return None
    if isinstance(entity, User):
        n = " ".join(x for x in (entity.first_name, entity.last_name) if x)
        return n or entity.username or str(entity.id)
    return getattr(entity, "title", None)


def media_info(msg, me_id: int = 0, names: Mapping[int, str] = {}) -> tuple[str | None, str | None, int | None, str | None]:
    """(label, kind, size, ext). kind: photo|voice|round|doc|video|other|None. names: of those who may be in the label."""
    m = msg.media
    if m is None or isinstance(m, MessageMediaWebPage):
        return None, None, None, None
    f = msg.file
    size = f.size if f else None
    ext = (f.ext if f else None) or ""
    if isinstance(m, MessageMediaPhoto):
        return tr("photo", "фото"), "photo", size, ext or ".jpg"
    if isinstance(m, MessageMediaDocument):
        if msg.voice or m.voice:   # by its flag: one opened once has no document any more
            return tr("voice message", "голосове"), "voice", size, ext or ".ogg"
        if msg.video_note or m.round:
            return tr("video message", "відеоповідомлення"), "round", size, ext or ".mp4"
        if msg.video or msg.gif or m.video:
            return ("gif" if msg.gif else tr("video", "відео")), "video", size, ext
        if msg.sticker:
            return tr("sticker", "стікер"), "other", size, ext
        name = f.name if f else None
        return (tr(f"file: {name}", f"файл: {name}") if name else tr("file", "файл")), "doc", size, ext
    if isinstance(m, MessageMediaPoll):
        return content.poll_label(m), None, None, None
    if isinstance(m, MessageMediaToDo):
        return content.todo_label(m, me_id, names), None, None, None
    if isinstance(m, MessageMediaGeo):
        return tr("location", "геолокація"), None, None, None
    if isinstance(m, MessageMediaContact):
        return tr("contact", "контакт"), None, None, None
    return tr("attachment", "вкладення"), "other", size, ext


def media_id(msg) -> int | None:
    """The number of the photo or document: another file has another one, also when it is of the same size."""
    return getattr(getattr(msg.media, "photo", None) or getattr(msg.media, "document", None), "id", None)


def media_status(kind: str | None, size: int | None, date: datetime | None = None) -> str | None:
    if kind is None:
        return None
    if kind in ("video", "other"):
        return "skipped"
    if date is not None and date < datetime.now(timezone.utc) - timedelta(days=cfg.retention_days):
        return "expired"   # older than files are kept: text only (get_attachment fetches the file live)
    if size and size > cfg.media_max_mb * 1024 * 1024:
        return "too_big"
    return "pending"


def flood_wait(e) -> str:
    if e.seconds <= 90:
        return tr(f"asks to wait {e.seconds} s", f"просить зачекати {e.seconds} с")
    return tr(f"asks to wait {math.ceil(e.seconds / 60)} min", f"просить зачекати {math.ceil(e.seconds / 60)} хв")


def away(e: Exception) -> bool:
    """No connection to the database or to Telegram: no chat is to blame."""
    return isinstance(e, (ConnectionError, TimeoutError, socket.gaierror, asyncpg.InterfaceError, asyncpg.PostgresConnectionError,
                          asyncpg.CannotConnectNowError, asyncpg.AdminShutdownError, asyncpg.CrashShutdownError))


def reply_fields(msg) -> tuple[int | None, int | None]:
    """(reply_to, topic_id). Replies to other chats and stories are not kept as replies, only the topic they are in."""
    r = msg.reply_to
    if r is None or getattr(r, "reply_to_peer_id", None) is not None:
        return None, getattr(r, "reply_to_top_id", None) if getattr(r, "forum_topic", False) else None
    reply_to = getattr(r, "reply_to_msg_id", None)
    topic_id = None
    if getattr(r, "forum_topic", False):
        top = getattr(r, "reply_to_top_id", None)
        topic_id = top or reply_to
        if not top:
            reply_to = None
    return reply_to, topic_id


def forward_name(msg) -> str | None:
    if not msg.fwd_from:
        return None
    fwd = msg.forward
    name = person_name(fwd.sender) or person_name(fwd.chat) if fwd else None
    return name or msg.fwd_from.from_name or tr("forwarded", "переслано")


UPSERT = """
INSERT INTO messages (chat_id, msg_id, date, sender_id, sender_name, mentioned, text, media, reply_to, topic_id,
                      fwd_from, edited_at, out, media_kind, media_size, media_status, media_id, quote, links, reactions, edit_hide)
VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19,$20,$21)
ON CONFLICT (chat_id, msg_id) DO UPDATE SET
    text = EXCLUDED.text, media = EXCLUDED.media, edited_at = EXCLUDED.edited_at,
    mentioned = messages.mentioned OR EXCLUDED.mentioned,
    sender_name = COALESCE(EXCLUDED.sender_name, messages.sender_name),
    -- news for the digest; not so when nobody edited it and only the program has learned to read such messages
    stored_at = CASE WHEN messages.text IS DISTINCT FROM EXCLUDED.text AND messages.edited_at IS DISTINCT FROM EXCLUDED.edited_at
                     THEN now() ELSE messages.stored_at END,
    media_status = CASE WHEN messages.media_kind IS DISTINCT FROM EXCLUDED.media_kind
                        THEN EXCLUDED.media_status ELSE messages.media_status END,
    media_kind = EXCLUDED.media_kind, media_size = EXCLUDED.media_size, media_id = EXCLUDED.media_id,
    quote = EXCLUDED.quote, links = EXCLUDED.links, reactions = EXCLUDED.reactions, edit_hide = EXCLUDED.edit_hide,
    deleted = false
WHERE messages.edited_at IS NULL OR EXCLUDED.edited_at >= messages.edited_at   -- never over a newer edit
"""


def media_path(chat_id: int, msg_id: int, file_id: int | None, ext: str) -> Path:
    """With the number of the file: what was read of another one, before an edit, is known by its path (doc_files.source)."""
    # the extension is the sender's: Windows has no files with : or ? in the name
    ext = ext if re.fullmatch(r"\.\w{1,10}", ext or "") else ""
    return Path(cfg.media_dir) / str(chat_id) / f"{msg_id}{f'_{file_id}' if file_id else ''}{ext}"


def remove(path: Path) -> None:
    """Windows does not delete a file that somebody has open: a parser, an antivirus, Excel. What the database says of it
    goes all the same, and the light edition sweeps such files later (reader/lite/reading.py)."""
    try:
        path.unlink(missing_ok=True)
    except PermissionError:
        if os.name != "nt":
            raise
        log.warning("a file is in use, it will be deleted later")


class NotYet(ValueError):
    """The list of chats has not come from Telegram: where the chat is cannot be told now, and will be in a minute."""

    def __init__(self):
        super().__init__(tr("Telegram has not given the list of chats yet, ask again in a minute", "Telegram ще не віддав список чатів, спитай ще раз за хвилину"))


class Collector:
    def __init__(self, pool: asyncpg.Pool, client: ReadOnlyClient, me_id: int = 0, account_id: int = 1):
        self.pool = pool
        self.me_id, self.account_id = me_id, account_id
        self.problems: dict[str, str] = {}   # shown to the agent until resolved
        self.client = client
        self.peers: dict[int, object] = {}       # saved chats: chat_id -> InputPeer
        self.all_peers: dict[int, object] = {}   # every dialog of the account (for live access and includes)
        self.names: dict[int, str] = {}
        self.failing: dict[int, str] = {}        # chats the last pass could not read, and why
        self.failing_again: set[int] = set()     # those the pass before could not read either
        self.told: list[int] = []                # those the owner knows of, in the order of the alert
        self.well: dict[int, datetime] = {}      # since when a chat is read without a failure
        self.folder_peers: dict[str, dict[int, object]] = {}
        self.dialogs_at = datetime.min.replace(tzinfo=timezone.utc)
        self.folders_changed = asyncio.Event()   # in Telegram, just now: the list of chats is read again without delay
        self.forums: set[int] = set()            # dialogs that are forums (have topics)
        self.topics_due = False
        self.downloaded = 0                      # bytes since the last look at MEDIA_MAX_GB
        self.to_reread: dict[int, int] = {}      # after a silence, see beat(): chat -> the last message stored before it
        self.gone: set[tuple[int | None, int]] = set()   # deleted since the last catch_up() began; chat: as in the event
        self.joined: dict[int, datetime] = {}    # supergroup or channel -> since when the account is in it
        self.may_look_back = True                # see poll_chats(); the light edition puts it off
        self.looked_back = 0.0                   # seconds the last pass gave to the old messages
        self.past_fails: set[int] = set()        # chats whose new messages can be read, and the old ones cannot

    async def dialog(self, chat_id: int | None = None):
        """The peer of a chat in the list. The light edition, asked a second after its start, waits here for the list."""
        return self.all_peers.get(chat_id)

    # ---------- storing ----------
    async def sender_name(self, msg) -> str | None:
        sender = msg.sender  # comes with the same response; no network call
        name = person_name(sender)
        if sender is not None and name and msg.sender_id is not None:
            if self.names.get(msg.sender_id) != name:
                await self.pool.execute(
                    "INSERT INTO people (id, name, username) VALUES ($1,$2,$3) ON CONFLICT (id) DO UPDATE "
                    "SET name = EXCLUDED.name, username = EXCLUDED.username",
                    msg.sender_id, name, getattr(sender, "username", None))
                self.names[msg.sender_id] = name
            return name
        if msg.sender_id is None:
            return None
        if msg.sender_id not in self.names:
            row = await self.pool.fetchval("SELECT name FROM people WHERE id = $1", msg.sender_id)
            if row:
                self.names[msg.sender_id] = row
        return self.names.get(msg.sender_id)

    async def save(self, chat_id: int, msg) -> None:
        if msg is None or getattr(msg, "action", None) is not None:  # service messages
            return
        reply_to, topic_id = reply_fields(msg)
        label, kind, size, _ext = media_info(msg, self.me_id, self.people_heard())
        status = media_status(kind, size, msg.date)
        text, links = content.text_links(msg)
        if msg.edit_date:
            await self.drop_replaced(chat_id, msg, kind, size, status)
        await self.pool.execute(
            UPSERT, chat_id, msg.id, msg.date, msg.sender_id, await self.sender_name(msg), bool(msg.mentioned),
            text, label, reply_to, topic_id, forward_name(msg), msg.edit_date, bool(msg.out),
            kind, size, status, media_id(msg) if kind else None, content.quote(msg), links,
            await self.reactions(chat_id, msg.id, msg.reactions), bool(msg.edit_hide))
        event_chat = chat_id if chat_id <= CHANNELS else None   # a deletion elsewhere does not say which chat it is
        if (event_chat, msg.id) in self.gone:   # deleted between the answer with it and this row
            await self.forget([msg.id], event_chat)

    def people_heard(self) -> Mapping[int, str]:
        """Names of people by their numbers, as far as they have been heard: nobody is asked."""
        return ChainMap(self.client.seen, self.names)

    async def reactions(self, chat_id: int, msg_id: int, r) -> str | None:
        """As they are stored: JSON, NULL for none."""
        mine = ()
        if r is not None and r.min:
            old = await self.pool.fetchval("SELECT reactions FROM messages WHERE chat_id = $1 AND msg_id = $2", chat_id, msg_id)
            mine = [x["emoji"] for x in json.loads(old or "[]") if x.get("mine")]
        got = content.reactions(r, chat_id, self.me_id, self.people_heard(), mine)
        return json.dumps(got, ensure_ascii=False) if got else None

    async def react(self, chat_id: int, msg_id: int, r) -> None:
        """Only the reactions of a message that is stored: it is no edit, no news and no reason to bring back a deleted one."""
        await self.pool.execute("UPDATE messages SET reactions = $3 WHERE chat_id = $1 AND msg_id = $2 AND NOT deleted "
                                "AND reactions IS DISTINCT FROM $3", chat_id, msg_id, await self.reactions(chat_id, msg_id, r))

    async def drop_replaced(self, chat_id: int, msg, kind: str | None, size: int | None, status: str | None) -> None:
        """An edit may bring another file: the old copy goes with all that was read from it, also when only the text is
        left of it, and the new one is downloaded, parsed and recognized as any other."""
        new = media_id(msg) if kind else None
        async with self.pool.acquire() as con, con.transaction():
            # locked: the download of the old file may be ending right now. Not FOR UPDATE, which the indexer would wait for
            # (doc_files refers to this row) while this waits for the indexer
            old = await con.fetchrow("SELECT media_path, media_kind, media_size, media_id FROM messages WHERE chat_id = $1 "
                                     "AND msg_id = $2 AND (media_size IS NOT NULL OR media_id IS NOT NULL) "
                                     "AND (edited_at IS NULL OR edited_at <= $3) FOR NO KEY UPDATE", chat_id, msg.id, msg.edit_date)
            if old is None:
                return
            # stored before the numbers were kept, or no file any more: by kind and size
            same = old["media_id"] == new if old["media_id"] and new else (old["media_kind"], old["media_size"]) == (kind, size)
            if same:
                return
            if old["media_path"]:
                remove(Path(cfg.media_dir) / old["media_path"])
            await con.execute("UPDATE messages SET media_path = NULL, media_status = $3, media_tries = 0, recognized = '', "
                              "media_id = $4 WHERE chat_id = $1 AND msg_id = $2", chat_id, msg.id, status, new)
            for table in ("doc_files", "recognition"):
                await con.execute(f"DELETE FROM {table} WHERE chat_id = $1 AND msg_id = $2", chat_id, msg.id)

    async def forget(self, ids: list[int], chat_id: int | None) -> None:
        """Deleted in Telegram. In supergroups and channels the words and the file go. In private chats and basic groups
        (chat_id None: an event does not say which one, their numbers are one row for the whole account) see hide()."""
        if chat_id is None or chat_id > CHANNELS:
            await self.hide(ids, [chat_id] if chat_id else
                            [r["id"] for r in await self.pool.fetch("SELECT id FROM chats WHERE id > $1", CHANNELS)])
            return
        for r in await self.pool.fetch(
                "UPDATE messages SET deleted = true, text = '', recognized = '', media = NULL, media_status = NULL, "
                "links = '', quote = NULL, reactions = NULL, media_name = NULL "
                "WHERE chat_id = $1 AND msg_id = ANY($2::bigint[]) RETURNING media_path", chat_id, ids):
            if r["media_path"]:
                remove(Path(cfg.media_dir) / r["media_path"])

    async def hide(self, ids: list[int], chats: list[int]) -> None:
        """Gone, but maybe only for the owner: clearing a chat for himself alone looks the same as a deletion. The words and
        the file stay until their time."""
        await self.pool.execute("UPDATE messages SET deleted = true WHERE chat_id = ANY($1::bigint[]) "
                                "AND msg_id = ANY($2::bigint[])", chats, ids)

    # ---------- which chats ----------
    def peer_id(self, p) -> int | None:
        if isinstance(p, InputPeerSelf):
            return self.me_id
        try:
            return utils.get_peer_id(p)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def in_folder(f, d, pid: int, ids: dict) -> bool:
        """Telegram folder rules: listed chats always; otherwise by chat type, minus excluded/muted/archived.
        "exclude read" is ignored: it changes with every read and would make saving flap."""
        if pid in ids["include"]:
            return True
        if pid in ids["exclude"] or not isinstance(f, DialogFilter):
            return False
        e = d.entity
        if isinstance(e, User):
            match = (e.bot and f.bots) or (not e.bot and (f.contacts if e.contact else f.non_contacts))
        elif isinstance(e, Chat) or (isinstance(e, Channel) and e.megagroup):
            match = f.groups
        elif isinstance(e, Channel):
            match = f.broadcasts
        else:
            match = False
        if not match:
            return False
        if f.exclude_archived and d.archived:
            return False
        mute = getattr(getattr(d.dialog, "notify_settings", None), "mute_until", None)
        if f.exclude_muted and mute and mute > datetime.now(timezone.utc):
            return False
        return True

    async def sync_dialogs(self) -> None:
        """Every dialog of the account into `dialogs` (the MCP lists them), with the folders it is in."""
        res = await self.client(GetDialogFiltersRequest())
        filters = []
        for f in getattr(res, "filters", res):
            if isinstance(f, (DialogFilter, DialogFilterChatlist)):
                title = (getattr(f.title, "text", f.title) or "").strip()
                inc = {self.peer_id(p) for p in [*getattr(f, "pinned_peers", []), *f.include_peers]}
                exc = {self.peer_id(p) for p in getattr(f, "exclude_peers", [])}
                filters.append((title, f, {"include": inc - {None}, "exclude": exc - {None}}))
        rows, all_peers, folder_peers, forums, grown, joined = [], {}, {t.lower(): {} for t, _, _ in filters}, set(), [], {}
        async for d in self.client.iter_dialogs():
            pid = utils.get_peer_id(d.entity)
            if getattr(d.entity, "forum", False):
                forums.add(pid)
            if isinstance(d.entity, Channel) and d.entity.date:
                joined[pid] = d.entity.date
            if moved := getattr(getattr(d.entity, "migrated_to", None), "channel_id", None):
                grown.append((pid, utils.get_peer_id(PeerChannel(moved)), d.name or ""))
            peer = utils.get_input_peer(d.entity)
            all_peers[pid] = peer
            in_folders = []
            for title, f, ids in filters:
                if self.in_folder(f, d, pid, ids):
                    in_folders.append(title)
                    folder_peers[title.lower()][pid] = peer
            rows.append((pid, d.name or "", chat_kind(d.entity), getattr(d.entity, "username", None),
                         in_folders, d.date, d.unread_count, bool(d.archived)))
        async with self.pool.acquire() as con, con.transaction():
            await con.execute("DELETE FROM dialogs")
            await con.executemany(
                "INSERT INTO dialogs (id, title, kind, username, folders, last_date, unread, archived) "
                "VALUES ($1,$2,$3,$4,$5,$6,$7,$8)", rows)
        await self.carry_rules([(*g, joined.get(g[1])) for g in grown if g[1] in all_peers])
        self.all_peers = all_peers
        self.folder_peers = folder_peers
        self.forums = forums
        self.joined = joined
        self.topics_due = True
        self.dialogs_at = datetime.now(timezone.utc)
        await set_state(self.pool, "folders", json.dumps(sorted(t for t, _, _ in filters), ensure_ascii=False))

    async def carry_rules(self, grown: list[tuple[int, int, str, datetime | None]]) -> None:
        """A basic group that became a supergroup goes on under another id (old, new, title, since when), and the owner's
        rule goes over to it. Once for a group: from then on the rule of the new chat is his, taken off it must not come
        back. Closed to the agent they are both or none: the old one keeps what was written before, under the same title.
        From here on the panel closes and opens the two together. If it wakes apps (events.py), the new one goes
        on doing so; an app that asked for the old id alone is refused when it renews, instead of hearing nothing for ever."""
        for old, new, title, since in grown:
            async with self.pool.acquire() as con, con.transaction():
                if not await con.fetchval("INSERT INTO state (key, value) VALUES ($1, $2) ON CONFLICT DO NOTHING RETURNING true",
                                          f"migrated:{old}", str(new)):
                    continue
                # set after the supergroup came and while it was saved, the rule is about the dead group alone. The date is
                # not enough: it is when the account joined, and a chat turned off must not be saved for a wrong one
                mode = await con.fetchval("INSERT INTO chat_rules (chat_id, mode, note) SELECT $2, mode, note FROM chat_rules "
                                          "WHERE chat_id = $1 AND (created_at > $3::timestamptz AND EXISTS (SELECT 1 FROM chats "
                                          "WHERE id = $2 AND enabled)) IS NOT TRUE ON CONFLICT DO NOTHING RETURNING mode",
                                          old, new, since)
                closed = await con.fetchval("INSERT INTO closed_chats (chat_id, title) SELECT id, $2 FROM unnest($1::bigint[]) AS id "
                                            "WHERE EXISTS (SELECT 1 FROM closed_chats WHERE chat_id = ANY($1)) "
                                            "ON CONFLICT DO NOTHING RETURNING true", [old, new], title)
                wakes = not cfg.lite and await con.fetchval(
                    "WITH gone AS (DELETE FROM wake_chats WHERE chat_id = $1 RETURNING title, at) INSERT INTO wake_chats (chat_id, title, at) "
                    "SELECT $2, title, at FROM gone ON CONFLICT DO NOTHING RETURNING true", old, new)
                if closed or mode or wakes:
                    said = [tr("it is closed to the agent too", "вона теж закрита для агента")] if closed else []
                    if mode:
                        rule = tr("save", "зберігати") if mode == "include" else tr("do not save", "не зберігати")
                        said.append(tr(f'the rule "{rule}" goes on with it', f'правило "{rule}" перейшло на неї'))
                    if wakes:
                        said.append(tr("a new message there wakes connected apps as before",
                                       "нове повідомлення там і далі будить підключені застосунки"))
                    group = " ".join(title.split())[:60]
                    await con.execute("INSERT INTO audit (text) VALUES ($1)", tr(
                        f'not the agent but the chat reader itself: the group "{group}" has become a supergroup ({new}), {", ".join(said)}',
                        f'не агент, а сам читач чатів: група "{group}" стала супергрупою ({new}), {", ".join(said)}'))

    async def closed(self) -> set[int]:
        """The chats an agent never gets: those the owner closed in the panel and Telegram's own."""
        return SERVICE_CHATS | {r["chat_id"] for r in await self.pool.fetch("SELECT chat_id FROM closed_chats")}

    async def sight(self) -> sight.Sight:
        """What agents see now."""
        return await sight.now(self.pool)

    async def to_look_again(self) -> bool:
        """Whether the list of chats and the rules wait to be read again: the owner has changed something, here or in Telegram."""
        return self.folders_changed.is_set() or bool(await self.pool.fetchval("SELECT value FROM state WHERE key = 'rules_changed'"))

    async def resolve_saved(self) -> None:
        """Saved chats = chats of READ_FOLDERS + include rules - exclude rules - closed chats."""
        wanted: dict[int, object] = {}
        missing = [f for f in cfg.folders if f.lower() not in self.folder_peers]
        for f in cfg.folders:
            wanted.update(self.folder_peers.get(f.lower(), {}))
        rules = await self.pool.fetch("SELECT chat_id, mode FROM chat_rules")
        closed = await self.closed()
        lost = []
        for r in rules:
            if r["mode"] == "include" and r["chat_id"] not in closed:
                peer = self.all_peers.get(r["chat_id"])
                if peer is not None:
                    wanted[r["chat_id"]] = peer
                else:
                    title = await self.pool.fetchval("SELECT title FROM chats WHERE id = $1", r["chat_id"])
                    lost.append(f'"{title[:60]}" ({r["chat_id"]})' if title else str(r["chat_id"]))
        for r in rules:
            if r["mode"] == "exclude":
                wanted.pop(r["chat_id"], None)
        for chat_id in closed:
            wanted.pop(chat_id, None)
        titles = {r["id"]: r for r in await self.pool.fetch(
            "SELECT id, title, kind FROM dialogs WHERE id = ANY($1::bigint[])", list(wanted))}
        for chat_id in wanted:
            d = titles.get(chat_id)
            # coming back after a pause: start again from the last BACKFILL_DAYS instead of an old watermark
            await self.pool.execute(
                "INSERT INTO chats (id, title, kind, enabled) VALUES ($1,$2,$3,true) ON CONFLICT (id) DO UPDATE "
                "SET title = COALESCE(NULLIF(EXCLUDED.title, ''), chats.title), kind = EXCLUDED.kind, "
                "synced_msg_id = CASE WHEN chats.enabled THEN chats.synced_msg_id END, "
                "backfill_done = CASE WHEN chats.enabled THEN chats.backfill_done ELSE false END, "
                "enabled = true, updated_at = now()",
                chat_id, d["title"] if d else "", d["kind"] if d else "")
        await self.pool.execute("UPDATE chats SET enabled = (id = ANY($1::bigint[]))", list(wanted))
        self.peers = wanted
        self.problem("folders", tr(f"Folders not found in Telegram: {', '.join(missing)}",
                                   f"Немає в Telegram папок: {', '.join(missing)}") if missing else "")
        self.problem("rules", tr(f"Chats with a rule that are not among the dialogs of the account: {', '.join(lost)}",
                                 f"Чатів з правил немає серед діалогів акаунта: {', '.join(lost)}") if lost else "")

    async def forum_topics(self, peer, pages: int = 10) -> tuple[list, bool]:
        """The topics of a forum, the latest first, up to a hundred in a page, and whether these are all of them."""
        out, seen, offset_date, offset_id, offset_topic = [], 0, None, 0, 0
        for _ in range(pages):
            res = await self.client(GetForumTopicsRequest(peer, offset_date, offset_id, offset_topic, 100))
            page = [t for t in getattr(res, "topics", []) if hasattr(t, "top_message")]   # not of one just deleted
            out += page
            seen += len(getattr(res, "topics", []))
            if not page or seen >= res.count:
                return out, True
            last = page[-1]
            # the order is by the last messages: the day a topic was made would pass over those that are alive
            dates = {m.id: m.date for m in res.messages if getattr(m, "date", None)}
            offset_date = last.date if res.order_by_create_date else dates.get(last.top_message, last.date)
            offset_id, offset_topic = last.top_message, last.id
        return out, False

    async def sync_topics(self) -> None:
        """Names of the topics of saved forum chats (refreshed with the dialogs)."""
        for chat_id in self.forums & set(self.peers):
            rows = [(chat_id, t.id, t.title) for t in (await self.forum_topics(self.peers[chat_id]))[0]]
            if rows:
                await self.pool.executemany(
                    "INSERT INTO topics (chat_id, topic_id, title) VALUES ($1, $2, $3) ON CONFLICT (chat_id, topic_id) "
                    "DO UPDATE SET title = EXCLUDED.title, updated_at = now()", rows)

    async def let_go(self) -> None:
        """The rules by the list of chats as it was last read, while there is none from Telegram: chats are only turned
        off and what the owner asked to delete goes. To turn one on takes Telegram."""
        folders = {f.lower() for f in cfg.folders}
        rules = dict(await self.pool.fetch("SELECT chat_id, mode FROM chat_rules"))
        wanted = {r["id"] for r in await self.pool.fetch("SELECT id, folders FROM dialogs")
                  if folders & {f.lower() for f in r["folders"]}} | {c for c, mode in rules.items() if mode == "include"}
        wanted -= {c for c, mode in rules.items() if mode == "exclude"} | await self.closed()
        await self.pool.execute("UPDATE chats SET enabled = false WHERE enabled AND NOT id = ANY($1::bigint[])", list(wanted))
        await self.purge(wanted)

    async def purge(self, saved: Container[int] | None = None) -> None:
        """Delete what is stored of chats the owner asked to forget (purge_requests). Never a chat being saved (self.peers,
        or those given): turned on again, its request is dropped. Repeated for 15 minutes, for a download that was under
        way."""
        saved = self.peers if saved is None else saved
        for r in await self.pool.fetch("SELECT chat_id, asked_at < now() - interval '15 minutes' AS last FROM purge_requests"):
            chat_id = r["chat_id"]
            if chat_id not in saved:
                gone = await self.pool.execute("DELETE FROM messages WHERE chat_id = $1", chat_id)   # parsed rows cascade
                await self.pool.execute("DELETE FROM items WHERE chat_id = $1", chat_id)
                # its words are in what agents asked for and changed there too
                await self.pool.execute("DELETE FROM requests WHERE account_id = $1 AND (chat_id = $2 OR from_chat = $2) AND kind <> 'purge' "
                                        "AND status <> 'approved'", self.account_id, chat_id)   # one he is still asked about goes too, one being done is soon over
                await self.pool.execute("UPDATE audit SET kind = NULL, was = NULL, became = NULL WHERE account_id = $1 AND chat_id = $2 "
                                        "AND kind = 'telegram' AND (ref LIKE '%\"what\": \"draft\"%' OR ref LIKE '%\"what\": \"text\"%')", self.account_id, chat_id)
                # of a scheduled one the words are only in what it was before an edit. The rest tells what is still to be sent (ahead.py)
                await self.pool.execute("UPDATE audit SET kind = NULL, was = NULL WHERE account_id = $1 AND chat_id = $2 "
                                        "AND kind = 'telegram' AND ref LIKE '%\"what\": \"scheduled\"%' AND was <> 'null'", self.account_id, chat_id)
                for a in await self.pool.fetch("SELECT id, text FROM audit WHERE account_id = $1 AND chat_id = $2 AND text LIKE 'Telegram, %'", self.account_id, chat_id):
                    if (said := a["text"].split("\n")[0]) != a["text"]:   # writes._quoted()
                        await self.pool.execute("UPDATE audit SET text = $2 WHERE id = $1", a["id"], said)
                await asyncio.to_thread(shutil.rmtree, Path(cfg.media_dir) / str(chat_id), ignore_errors=True)
                if gone != "DELETE 0":
                    log.info("chat %s: purged, %s", chat_id, gone)
                if not r["last"]:
                    continue
            await self.pool.execute("DELETE FROM purge_requests WHERE chat_id = $1", chat_id)

    async def sync_activity(self) -> None:
        """Once a day: on how many of the last 30 days the owner and a person whose chat is not saved wrote to each
        other. Only the number is stored. Counting stops at regular_days: that is already "regular"."""
        tz, since = ZoneInfo(cfg.tz), datetime.now(timezone.utc) - timedelta(days=30)
        rows = await self.pool.fetch(
            "SELECT d.id FROM dialogs d LEFT JOIN chats c ON c.id = d.id AND c.enabled LEFT JOIN activity a ON a.chat_id = d.id "
            "WHERE d.kind = 'user' AND c.id IS NULL AND d.last_date > $1 AND d.id <> $2 AND NOT d.id = ANY($3::bigint[]) "
            "AND (a.checked_at IS NULL OR a.checked_at < now() - interval '24 hours') ORDER BY d.last_date DESC LIMIT 15",
            since, self.me_id, list(SERVICE_CHATS))
        for r in rows:
            peer = self.all_peers.get(r["id"])
            if peer is None:
                continue
            days = set()
            async for m in self.client.iter_messages(peer, limit=3000):
                if m.date < since:
                    break
                days.add(m.date.astimezone(tz).date())
                if len(days) >= cfg.regular_days:
                    break
            await self.pool.execute(
                "INSERT INTO activity (chat_id, days30, capped) VALUES ($1, $2, $3) ON CONFLICT (chat_id) DO UPDATE "
                "SET days30 = EXCLUDED.days30, capped = EXCLUDED.capped, checked_at = now()",
                r["id"], len(days), len(days) >= cfg.regular_days)
            await self.beat()
            await asyncio.sleep(1)
        await self.pool.execute("DELETE FROM activity WHERE checked_at < now() - interval '3 days'")

    def problem(self, key: str, text: str) -> None:
        if text:
            self.problems[key] = text
        else:
            self.problems.pop(key, None)

    # ---------- polling ----------
    async def dialogs_of(self, peers: list, alone: bool = False) -> list[Dialog]:
        """The dialogs with these chats as they are now, a hundred in a request. Not here: those Telegram says nothing of, and
        the whole hundred when it refuses the request, for one of them it may be. They are to be asked for one by one.
        alone: it is one chat, and why it is refused goes to the caller."""
        out = []
        for at in range(0, len(peers), 100):
            part = [InputDialogPeer(p) for p in peers[at:at + 100]]
            try:
                r = await self.client(GetPeerDialogsRequest(part))
            except LOST:
                raise
            except Exception as e:  # noqa: BLE001 - what is wrong is found out chat by chat
                if alone:
                    raise
                log.warning("%s dialogs at once: %r", len(part), e)
                continue
            entities = {utils.get_peer_id(e): e for e in [*r.users, *r.chats]
                        if not isinstance(e, (UserEmpty, ChatEmpty)) and not getattr(e, "min", False)}
            messages = {(utils.get_peer_id(m.peer_id), m.id): m for m in r.messages if m.peer_id}
            out += [Dialog(self.client, d, entities, messages.get((c, d.top_message))) for d in r.dialogs
                    if (c := utils.get_peer_id(d.peer)) in entities]
        return out

    async def last_messages(self) -> dict[int, int]:
        """The number of the last message of every saved chat that can be read. Not here, so read the old way: the chats
        that failed the last time, one of which would spoil its hundred again, and those the account was put out of."""
        found = await self.dialogs_of([p for chat_id, p in self.peers.items() if chat_id not in self.failing])
        return {d.id: d.dialog.top_message for d in found
                if not isinstance(d.entity, (ChannelForbidden, ChatForbidden)) and not getattr(d.entity, "left", False)}

    async def catch_up(self, chat_id: int, peer) -> int:
        """Everything of one chat: what is new and a part of the history."""
        return await self.read_new(chat_id, peer) + await self.read_back(chat_id, peer)

    async def read_new(self, chat_id: int, peer, last: int | None = None) -> int:
        """New messages from the watermark. A chat just chosen gets one: all that is before it is its history.
        last: the number of the last message, when it is known: nothing is asked for up to the watermark."""
        self.gone.clear()   # what is read from here on comes without them
        synced, n = await self.pool.fetchval("SELECT synced_msg_id FROM chats WHERE id = $1", chat_id), 0
        if synced is None:
            newest = await self.client.get_messages(peer, limit=1)
            top = newest[0].id if newest else 0
            await self.pool.execute(
                "UPDATE chats SET synced_msg_id = $2, backfill_low = $3, backfill_done = $4 WHERE id = $1",
                chat_id, top, top + 1, top == 0)
            return 0
        top = synced
        if last is None or last > synced:   # lower than the watermark: the last ones were deleted
            async for msg in self.client.iter_messages(peer, min_id=synced, reverse=True):
                await self.save(chat_id, msg)
                top = max(top, msg.id)
                n += 1
                if n % MARK_EVERY == 0:   # oldest first, so no gap: after a failure the next pass goes on from here
                    await self.pool.execute("UPDATE chats SET synced_msg_id = $2 WHERE id = $1", chat_id, top)
                    await self.beat()
                if last is not None and msg.id >= last:   # one more request would only say so; the next pass sees what came since
                    break
        if top != synced:
            await self.pool.execute("UPDATE chats SET synced_msg_id = $2 WHERE id = $1", chat_id, top)
        return n

    async def read_back(self, chat_id: int, peer) -> int:
        """The first BACKFILL_DAYS go back in batches with saved progress, so a restart or a FloodWait never starts a long
        backfill over and one big chat never blocks the rest."""
        self.gone.clear()   # as in read_new()
        row = await self.pool.fetchrow("SELECT coalesce(backfill_low, synced_msg_id + 1) AS low FROM chats WHERE id = $1 AND NOT backfill_done "
                                       "AND synced_msg_id IS NOT NULL", chat_id)
        if row is None:
            return 0
        since = datetime.now(timezone.utc) - timedelta(days=backfill_days())
        low, done, got, n = row["low"], False, 0, 0
        async for msg in self.client.iter_messages(peer, offset_id=low, limit=BACKFILL_BATCH):
            got += 1
            if msg.date < since:
                done = True
                break
            await self.save(chat_id, msg)
            low = min(low, msg.id)
            n += 1
        done = done or got < BACKFILL_BATCH
        await self.pool.execute("UPDATE chats SET backfill_low = $2, backfill_done = $3 WHERE id = $1", chat_id, low, done)
        return n

    async def beat(self) -> bool:
        """Alive: at least once a minute, in the pause between passes too. The first beat after a silence leaves a list of
        the chats to read again, in one statement with itself: it is the only one that sees the silence, and the process
        may end at any moment after it. True: this was that beat."""
        new, left = await self.pool.fetchrow(
            "WITH was AS (SELECT updated_at FROM state WHERE key = 'heartbeat'), "
            "beat AS (INSERT INTO state (key, value, updated_at) VALUES ('heartbeat', $1, now()) "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()), "
            "again AS (INSERT INTO state (key, value, updated_at) SELECT 'reread', (SELECT coalesce(json_object_agg(id, synced_msg_id), "
            "'{}')::text FROM chats WHERE enabled AND synced_msg_id > 0), now() FROM was WHERE updated_at < now() - $2::interval "
            "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now() RETURNING value) "
            "SELECT (SELECT value FROM again), (SELECT value FROM state WHERE key = 'reread')",
            datetime.now(timezone.utc).isoformat(), SILENCE)
        self.to_reread = {int(chat): last for chat, last in json.loads(new or left or "{}").items()}
        return new is not None

    async def pause(self, seconds: int) -> None:
        for left in range(seconds, 0, -60):
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.folders_changed.wait(), min(left, 60))
            try:
                await self.beat()
                # the owner has changed something in the panel, which promises him minutes. Not purge_requests: a request
                # stays there for a while after it is done
                if await self.to_look_again():
                    return
            except Exception:  # noqa: BLE001 - the database is away: the next pass says so
                log.exception("heartbeat")

    async def reread(self, chat_id: int, peer) -> None:
        """Edits and deletions come only as live events, those of a silence are lost: the last messages stored before it
        once more. Those that came during it need no second look, however many they are."""
        last, seen, start, silent = self.to_reread[chat_id], [], None, False
        since = datetime.now(timezone.utc) - timedelta(days=backfill_days())
        async for msg in self.client.iter_messages(peer, limit=REREAD, offset_id=last + 1):
            seen.append(msg.id)
            if msg.date < since:
                break
            # votes and reactions change without a date of an edit
            if msg.edit_date or isinstance(msg.media, (MessageMediaPoll, MessageMediaToDo)):
                await self.save(chat_id, msg)
            else:
                await self.react(chat_id, msg.id, msg.reactions)
        else:
            if len(seen) < REREAD:   # that was all of the chat: its first messages may be gone too
                # but not those of before the account joined: a group may hide them from it, and that is no deletion
                start = max(since, self.joined.get(chat_id, since))
        # an empty answer proves nothing, a chat the account has no access to looks the same: unless newer ones were read
        if seen or await self.pool.fetchval("SELECT synced_msg_id > $2 FROM chats WHERE id = $1", chat_id, last):
            first = min(seen, default=last + 1)
            missing = [r["msg_id"] for r in await self.pool.fetch(
                "SELECT msg_id FROM messages WHERE chat_id = $1 AND msg_id <= $2 AND (msg_id > $3 OR date > $4) "
                "AND NOT msg_id = ANY($5::bigint[]) AND NOT deleted", chat_id, last, first, start, seen)]
            # a page may leave out a message that is still there: each is asked for by its number. One request at a time,
            # with a heartbeat after it and what it found kept: there may be thousands
            for at in range(0, len(missing), 100):
                part = missing[at:at + 100]
                there = {m.id for m in await self.client.get_messages(peer, ids=part) if m is not None}
                gone = [i for i in part if i not in there]
                await self.forget([i for i in gone if i > first], chat_id)
                await self.hide([i for i in gone if i < first], [chat_id])   # all that was before: a cleared history
                silent |= await self.beat()
                await asyncio.sleep(1)
        if silent:   # another silence meanwhile: the chat is on the list anew, for what changed during that one
            return
        self.to_reread.pop(chat_id, None)
        await set_state(self.pool, "reread", json.dumps(self.to_reread))

    async def poll_chats(self) -> bool:
        """One pass over the saved chats: what is new in each of them, then a while for the old. False: it did not come to the
        new messages of all, because Telegram asks to wait, there is no connection, or the folders have changed: what agents see
        may go by them, and a pass over many chats takes minutes."""
        for gone in {*self.failing, *self.told} - set(self.peers):   # a chat no longer saved is no longer failing
            self.readable(gone)
        self.looked_back = 0.0
        last = await self.last_messages()
        for chat_id, peer in list(self.peers.items()):
            if self.folders_changed.is_set():
                return False
            try:
                # alive between chats too, whatever became of the last one: a long catch-up, a FloodWait or a row of failures
                # must not look like a dead collector
                await self.beat()
                if n := await self.read_new(chat_id, peer, last.get(chat_id)):
                    log.info("chat %s: +%s", chat_id, n)
                if chat_id not in self.past_fails:
                    self.readable(chat_id)
            except LOST:
                raise
            except Exception as e:  # noqa: BLE001 - one broken chat never blocks the others
                if self.failed(chat_id, e):
                    why = f"Telegram {flood_wait(e)}" if isinstance(e, FLOOD) else tr("no connection", "немає зв'язку")
                    self.problem("wait", tr(f"New messages are not being read for now: {why}",
                                            f"Нові повідомлення поки не читаються: {why}"))
                    return False
        self.problem("wait", "")
        if self.may_look_back:
            began = time.monotonic()
            await self.look_back(began + cfg.poll_sec)
            self.looked_back = time.monotonic() - began
        return True

    async def look_back(self, until: float) -> None:
        """What was left by a silence and the history of the chats where it is still to be read: seconds for each of them. What
        has come meanwhile waits no longer than until, and what the owner has changed no longer than one chat."""
        again = True
        for left_by_silence in (True, False):
            for chat_id in list(self.to_reread) if left_by_silence else await self.unfinished():
                peer = self.peers.get(chat_id)
                if peer is None or chat_id in self.failing and chat_id not in self.past_fails or left_by_silence and not again:
                    continue
                try:
                    await self.beat()
                    if time.monotonic() > until or await self.to_look_again():
                        return
                    if not left_by_silence:
                        log.info("chat %s: +%s old", chat_id, await self.read_back(chat_id, peer))
                    elif chat_id in self.to_reread:
                        try:
                            await self.reread(chat_id, peer)
                        except FLOOD as e:   # each kind of request has a limit of its own: the history may still be read
                            log.warning("chat %s is read again later: %r", chat_id, e)
                            again = False
                        await asyncio.sleep(1)   # not all the chats in one burst
                    self.readable(chat_id)
                except LOST:
                    raise
                except Exception as e:  # noqa: BLE001 - as in poll_chats()
                    if self.failed(chat_id, e):   # the next pass goes on with it
                        return
                    self.past_fails.add(chat_id)

    async def unfinished(self) -> list[int]:
        """The chats whose history is still to be read, the one known for the shortest time first: all of them grow back evenly."""
        try:
            return [r["id"] for r in await self.pool.fetch(
                "SELECT id FROM chats c WHERE enabled AND NOT backfill_done AND synced_msg_id IS NOT NULL ORDER BY "
                "(SELECT min(date) FROM messages m WHERE m.chat_id = c.id) DESC NULLS FIRST")]
        except Exception as e:  # noqa: BLE001 - the database is away: the next pass meets it too, and says so
            log.warning("unfinished chats: %r", e)
            return []

    def failed(self, chat_id: int, e: Exception) -> bool:
        """Notes a chat that cannot be read. True: it is not of this chat alone, the others would get the same."""
        if isinstance(e, FLOOD) or away(e):
            log.warning("pass stopped at chat %s: %r", chat_id, e)
            return True
        log.error("chat %s", chat_id, exc_info=e)
        if chat_id in self.failing:
            self.failing_again.add(chat_id)
        self.failing[chat_id] = type(e).__name__
        self.well.pop(chat_id, None)
        return False

    def readable(self, chat_id: int) -> None:
        self.past_fails.discard(chat_id)
        self.failing.pop(chat_id, None)
        self.failing_again.discard(chat_id)
        self.told = [c for c in self.told if c != chat_id]
        self.well.setdefault(chat_id, datetime.now(timezone.utc))

    async def tell_unreadable(self, through: bool) -> None:
        """An alert about the chats two passes in a row could not read: one hiccup is not worth it. All of them in one
        text, as it takes the place of the last one, which the owner may not have got yet. through: the pass came to every
        chat. One that did not proves nothing of the rest: neither that they are well nor that their trouble is over. The
        same goes for one without a list of chats, which had none to come to."""
        now = datetime.now(timezone.utc)
        back = [f"({c}): " for c, since in self.well.items() if now - since > WELL_AGAIN]   # as unreadable() names them
        if through and back:   # should one of them fail again, that is news, not the alert the owner had within 12 hours
            await self.pool.execute("DELETE FROM state WHERE key LIKE 'alert:sent:chats:%' "
                                    "AND EXISTS (SELECT 1 FROM unnest($1::text[]) AS c WHERE strpos(value, c) > 0)", back)
        # one not delivered yet may be of the process before this: what it says of a chat that fails now too still holds
        left = await self.pool.fetchval("SELECT value FROM state WHERE key = $1", alert_key("chats")) or ""
        told = [*self.told, *(c for c in self.failing if c not in self.told and f"({c}): " in left)]
        new = self.failing_again - set(told)
        told = [*new, *told]
        text = await self.unreadable(told) if told else ""
        if new:
            await raise_alert(self.pool, text, "chats")
        elif through and self.all_peers:   # over the night for one: it says what is true now or nothing
            await self.pool.execute("UPDATE state SET value = $2, updated_at = now() WHERE key = $1 AND value NOT IN ('', $2)",
                                    alert_key("chats"), text)
        self.told = told

    async def unreadable(self, chats: list[int], most: int = 10) -> str:
        titles = {r["id"]: r["title"] for r in await self.pool.fetch(
            "SELECT id, title FROM chats WHERE id = ANY($1::bigint[])", chats[:most])}
        # a title is anyone's text: short
        names = [f'"{" ".join(str(titles.get(c) or c).split())[:60]}" ({c}): {self.failing[c]}' for c in chats[:most]]
        more = tr(f"; ... and {len(chats) - most} more", f"; ... і ще {len(chats) - most}") if len(chats) > most else ""
        what = tr("chat", "чат") if len(chats) == 1 else tr("chats:", "чати:")
        return tr(f"Cannot read {what} {'; '.join(names)}{more}", f"Не можу прочитати {what} {'; '.join(names)}{more}")

    async def poll_loop(self) -> None:
        last_cleanup = datetime.min.replace(tzinfo=timezone.utc)
        while True:
            try:
                await self.beat()
                await settings.load(self.pool)
                await extend_backfill(self.pool)
            except Exception:  # noqa: BLE001 - the last known settings stay
                log.exception("settings")
            try:
                if datetime.now(timezone.utc) - self.dialogs_at > timedelta(minutes=cfg.dialogs_min) or await self.to_look_again():
                    self.folders_changed.clear()
                    await set_state(self.pool, "rules_changed", "")
                    try:
                        await self.sync_dialogs()
                    except LOST:
                        raise
                    except Exception:   # it may be refused for hours, and the rules hold all the same
                        if self.all_peers:
                            await self.resolve_saved()
                            await self.purge()
                        else:
                            await self.let_go()
                        raise
                await self.resolve_saved()
                await self.purge()   # right after: self.peers is what the rules say now
                if getattr(self, "topics_due", False):
                    self.topics_due = False
                    try:
                        await self.sync_topics()
                    except LOST:
                        raise
                    except Exception:  # noqa: BLE001 - topic names are a nicety, never a reason to stop
                        log.exception("topics")
                self.problem("dialogs", "")   # recovered: the agent stops seeing the warning
            except LOST:
                raise
            except Exception as e:  # noqa: BLE001 - keep polling the last known set
                log.exception("dialogs / rules")
                self.dialogs_at = datetime.min.replace(tzinfo=timezone.utc)   # rules_changed is already off: look again
                why = f"Telegram {flood_wait(e)}" if isinstance(e, FLOOD) else type(e).__name__
                self.problem("dialogs", tr(f"The list of chats is not being updated: {why}",
                                           f"Не оновлюється список чатів: {why}"))
            through = await self.poll_chats()
            try:
                await self.beat()
                await self.tell_unreadable(through)
                await set_state(self.pool, "failing", json.dumps(list(self.failing)))
                # in the order of the alert: word for word the same, it is shown once to the agent, who gets both
                chats = [*self.told, *(c for c in self.failing if c not in self.told)]
                self.problem("chats", await self.unreadable(chats) if chats else "")
                await set_state(self.pool, "problems", json.dumps(list(self.problems.values()), ensure_ascii=False))
                if datetime.now(timezone.utc) - last_cleanup > timedelta(hours=1):
                    await self.cleanup()
                    last_cleanup = datetime.now(timezone.utc)
            except Exception:  # noqa: BLE001
                log.exception("heartbeat / cleanup")
            try:
                if through:
                    await self.sync_activity()
            except LOST:
                raise
            except Exception:  # noqa: BLE001 - a hint for the panel, never a reason to stop
                log.exception("activity")
            await self.pause(max(cfg.poll_sec - int(self.looked_back), 1))   # from new messages to new messages

    # ---------- attachments ----------
    async def media_loop(self) -> None:
        """Download pending attachments of saved chats, newest first, in batches per chat."""
        while True:
            wait = 30
            try:
                if self.downloaded > ROOM_CHECK:
                    await self.keep_budget()
                rows = await self.pool.fetch(
                    "SELECT m.chat_id, m.msg_id, m.edited_at, m.media_size, m.media_id FROM messages m "
                    "JOIN chats c ON c.id = m.chat_id WHERE c.enabled AND m.media_status = 'pending' AND NOT m.deleted "
                    "ORDER BY m.date DESC LIMIT 20")
                by_chat: dict[int, dict[int, asyncpg.Record]] = {}
                for r in rows:
                    by_chat.setdefault(r["chat_id"], {})[r["msg_id"]] = r
                for chat_id, wanted in by_chat.items():
                    if self.downloaded > ROOM_CHECK:
                        break
                    peer = self.peers.get(chat_id)
                    if peer is None:
                        continue
                    wait = 2
                    try:
                        msgs = await self.client.get_messages(peer, ids=list(wanted))  # same order as ids, None if gone
                    except (*LOST, OSError, *FLOOD):
                        raise
                    except Exception as e:  # noqa: BLE001 - one chat never stalls the queue
                        log.warning("media chat %s: %s", chat_id, type(e).__name__)
                        await self.pool.execute(
                            "UPDATE messages SET media_tries = media_tries + 1, media_status = CASE WHEN "
                            "media_tries >= 2 THEN 'failed' ELSE media_status END "
                            "WHERE chat_id = $1 AND msg_id = ANY($2::bigint[])", chat_id, list(wanted))
                        continue
                    by_id = {m.id: m for m in msgs if m is not None}  # Telegram may skip ids: match by id
                    for mid, r in wanted.items():
                        if self.downloaded > ROOM_CHECK:
                            break   # there may be no room for the rest: the queue is read anew after the look at it
                        await self.download_one(chat_id, mid, by_id.get(mid), r)
                self.problem("media", "")
            except LOST:
                raise
            except FLOOD as e:
                wait = e.seconds + 1
                self.problem("media", tr(f"Files are not being downloaded for now: Telegram {flood_wait(e)}",
                                         f"Файли поки не завантажуються: Telegram {flood_wait(e)}"))
                log.warning("media: flood wait %s s", e.seconds)
            except OSError as e:   # not one of a single file: download_one keeps those to itself
                wait = 60
                full = tr("the disk is full", "на диску немає місця")
                closed = tr("no rights to the folder of files", "немає прав на теку файлів")
                why = {errno.ENOSPC: full, errno.EDQUOT: full, errno.EACCES: closed}.get(
                    e.errno, tr("no connection", "немає зв'язку"))
                self.problem("media", tr(f"Files are not being downloaded for now: {why}",
                                         f"Файли поки не завантажуються: {why}"))
                log.warning("media: %r", e)
            except Exception:  # noqa: BLE001
                log.exception("media loop")
            await asyncio.sleep(wait)

    async def download_one(self, chat_id: int, msg_id: int, msg, row) -> None:
        """row: the message in the database before the download. What is not the file's fault goes up to media_loop."""
        if msg is None or msg.media is None:
            await self.pool.execute("UPDATE messages SET media_status = 'gone' WHERE chat_id=$1 AND msg_id=$2",
                                    chat_id, msg_id)
            return
        _label, kind, size, ext = media_info(msg)
        status = media_status(kind, size)
        if status != "pending":   # with the size it was refused for: cleanup compares it with the limit
            await self.pool.execute("UPDATE messages SET media_status = $3, media_size = $4 WHERE chat_id=$1 AND msg_id=$2",
                                    chat_id, msg_id, status, size)
            return
        path = media_path(chat_id, msg_id, media_id(msg), ext)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        try:
            await self.client.download_media(msg, file=str(tmp))
            os.replace(tmp, path)
            size = path.stat().st_size
            self.downloaded += size
            # an edit or a deletion that came meanwhile changed the row: this file is no longer the message's. The row is
            # compared with itself and not with msg: it knows nothing of an edit that was missed. For the same reason the
            # number it has stays: by it the edit is still seen when it is read at last. A reaction (edit_hide) is no such edit
            if not await self.pool.fetchval(
                    "UPDATE messages SET media_status = 'stored', media_path = $3, media_size = $4, media_mime = $5, "
                    "media_name = $6, media_id = coalesce(media_id, $10) WHERE chat_id=$1 AND msg_id=$2 "
                    "AND media_status = 'pending' AND NOT deleted AND (edited_at IS NOT DISTINCT FROM $7 OR edit_hide) "
                    "AND media_size IS NOT DISTINCT FROM $8 AND media_id IS NOT DISTINCT FROM $9 RETURNING true",
                    chat_id, msg_id, path.relative_to(cfg.media_dir).as_posix(), size, msg.file.mime_type if msg.file else None,
                    msg.file.name if msg.file else None, row["edited_at"], row["media_size"], row["media_id"], media_id(msg)):
                remove(path)
        except Exception as e:  # noqa: BLE001
            remove(tmp)
            if isinstance(e, (*LOST, ConnectionError, *FLOOD)) \
                    or isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT):
                raise
            log.warning("media %s/%s: %s", chat_id, msg_id, type(e).__name__)
            await self.pool.execute(  # a few tries, then give up until tomorrow (get_attachment can still fetch it live)
                "UPDATE messages SET media_tries = media_tries + 1, media_status = CASE WHEN media_tries >= 2 "
                "THEN 'failed' ELSE 'pending' END WHERE chat_id=$1 AND msg_id=$2", chat_id, msg_id)

    async def keep_budget(self) -> None:
        """The files of the account stay within MEDIA_MAX_GB: the oldest go first."""
        self.downloaded = 0
        total = await self.pool.fetchval("SELECT coalesce(sum(media_size), 0)::bigint FROM messages WHERE media_status='stored'")
        budget = cfg.media_max_gb * 1024 ** 3
        over = total > budget
        while over and total > budget * 0.9:
            out = []
            for r in await self.pool.fetch(
                    "SELECT chat_id, msg_id, media_path, media_size FROM messages WHERE media_status = 'stored' "
                    "ORDER BY date LIMIT 2000"):
                if total <= budget * 0.9:
                    break
                remove(Path(cfg.media_dir) / r["media_path"])
                out.append((r["chat_id"], r["msg_id"]))
                total -= r["media_size"] or 0
            if not out:
                break
            await self.pool.execute(
                "UPDATE messages m SET media_status = 'evicted', media_path = NULL "
                "FROM unnest($1::bigint[], $2::bigint[]) AS o(chat_id, msg_id) WHERE m.chat_id = o.chat_id "
                "AND m.msg_id = o.msg_id AND m.media_status = 'stored'", [c for c, _ in out], [i for _, i in out])
        if total > budget * 0.8:   # as good as full: what is older than a file that had to go would be the next to go
            await self.pool.execute("UPDATE messages SET media_status = 'evicted' WHERE media_status = 'pending' "
                                    "AND date < (SELECT max(date) FROM messages WHERE media_status = 'evicted')")
        if (room := int(budget * 0.9) - total) > 0:   # after a raised limit, for one: the newest of those that had no room
            # only as many as fit together with those that wait: more would have to go again, downloaded for nothing
            await self.pool.execute(
                "UPDATE messages m SET media_status = 'pending', media_tries = 0 FROM (SELECT f.chat_id, f.msg_id, "
                "sum(coalesce(f.media_size, 0)) OVER (ORDER BY f.date DESC, f.chat_id, f.msg_id) AS upto "
                "FROM messages f JOIN chats c ON c.id = f.chat_id WHERE c.enabled AND f.media_status IN ('pending', 'evicted') "
                "AND NOT f.deleted) q WHERE m.chat_id = q.chat_id AND m.msg_id = q.msg_id "
                "AND m.media_status = 'evicted' AND q.upto <= $1", room)

    async def cleanup(self) -> None:
        days = cfg.retention_days
        # files (and their parsed rows, the bulk of the database) for RETENTION_DAYS; the text for longer
        old = [r["media_path"] for r in await self.pool.fetch(
            "SELECT media_path FROM messages WHERE date < now() - make_interval(days => $1) AND media_path IS NOT NULL",
            days)]
        for path in old:
            remove(Path(cfg.media_dir) / path)
        # not those stored meanwhile: a file whose path is forgotten would stay on the disk for good
        await self.pool.execute(
            "UPDATE messages SET media_path = NULL, media_status = 'expired' WHERE date < now() - make_interval(days => $1) "
            "AND media_status IN ('stored', 'pending', 'failed', 'evicted') AND (media_path IS NULL OR media_path = ANY($2))",
            days, old)
        await self.pool.execute(
            "DELETE FROM doc_files f USING messages m WHERE m.chat_id = f.chat_id AND m.msg_id = f.msg_id "
            "AND m.date < now() - make_interval(days => $1)", days)
        await self.pool.execute("DELETE FROM messages WHERE date < now() - make_interval(days => $1)",
                                cfg.text_retention_days)
        await self.pool.execute("DELETE FROM items WHERE created_at < now() - make_interval(days => $1)", days)
        await self.pool.execute("DELETE FROM digests WHERE created_at < now() - make_interval(days => $1)", days)
        # per-alert and per-digest-slot markers pile up one per day: keep a month
        await self.pool.execute("DELETE FROM state WHERE (key LIKE 'alert:sent:%' OR key LIKE 'digest:%') "
                                "AND updated_at < now() - interval '30 days'")
        await self.pool.execute("DELETE FROM alerts_sent WHERE sent_at < now() - make_interval(days => $1)", days)
        await self.pool.execute("DELETE FROM tool_calls WHERE at < now() - interval '90 days'")
        # another chance: files the raised limits let in, and once a day those that failed
        await self.pool.execute(
            "UPDATE messages SET media_status = 'pending', media_tries = 0 WHERE NOT deleted "
            "AND date > now() - make_interval(days => $1) AND (media_status = 'expired' "
            "OR media_status = 'too_big' AND media_size <= $2)", days, cfg.media_max_mb * 1024 * 1024)
        await self.pool.execute(
            "WITH due AS (INSERT INTO state (key, value) VALUES ('media:retried', '') ON CONFLICT (key) DO UPDATE "
            "SET updated_at = now() WHERE state.updated_at < now() - interval '1 day' RETURNING 1) "
            "UPDATE messages SET media_status = 'pending', media_tries = 0 WHERE media_status = 'failed' AND NOT deleted "
            "AND date > now() - make_interval(days => $1) AND EXISTS (SELECT 1 FROM due)", days)
        await self.keep_budget()

    def register(self) -> None:
        in_turn = asyncio.Lock()   # Telethon starts the handlers of one batch together, in its order

        @self.client.on(events.MessageEdited())
        async def on_edit(event):
            async with in_turn:
                if event.chat_id not in self.peers:
                    return
                self.client.meet(event._entities.values())
                if event.message.edit_hide and await self.pool.fetchval(   # a reaction to it was on its way when it was deleted
                        "SELECT deleted FROM messages WHERE chat_id = $1 AND msg_id = $2", event.chat_id, event.message.id):
                    return
                await self.save(event.chat_id, event.message)
                if not event.message.edit_date:   # save() takes such a one for a copy from before the edit it has
                    await self.react(event.chat_id, event.message.id, event.message.reactions)

        @self.client.on(events.Raw(UpdateMessageReactions))
        async def on_reaction(update):
            """No event of Telethon has these: in supergroups and channels they are no edit of the message."""
            async with in_turn:
                if (chat_id := utils.get_peer_id(update.peer)) in self.peers:
                    self.client.meet(update._entities.values())
                    await self.react(chat_id, update.msg_id, update.reactions)

        @self.client.on(events.MessageDeleted())
        async def on_delete(event):
            self.gone.update((event.chat_id, i) for i in event.deleted_ids)
            async with in_turn:   # not before an edit of the same message: that would bring it back
                # of a chat not saved now as well: it may come back, and with it all that is stored of it
                await self.forget(list(event.deleted_ids), event.chat_id)

        @self.client.on(events.Raw((UpdateDialogFilter, UpdateDialogFilters)))
        async def on_folders(_update):
            self.folders_changed.set()

        @self.client.on(events.Raw(UpdateNewMessage))
        async def on_new(update):
            """A group becomes a supergroup: closed to the agent, it is so under the new id at once."""
            if isinstance(action := getattr(update.message, "action", None), MessageActionChatMigrateTo):
                old = utils.get_peer_id(update.message.peer_id)
                title = await self.pool.fetchval("SELECT title FROM dialogs WHERE id = $1", old)
                await self.carry_rules([(old, utils.get_peer_id(PeerChannel(action.channel_id)), title or "", None)])
                self.dialogs_at = datetime.min.replace(tzinfo=timezone.utc)   # the next pass reads the list again


def backfill_days() -> int:
    """How far back a chat is read: BACKFILL_DAYS, never past what is kept."""
    return min(cfg.backfill_days, cfg.text_retention_days)


async def extend_backfill(pool) -> None:
    """BACKFILL_DAYS raised (or the text kept longer): saved chats are read further back, from where they stopped. An archive
    from before links, quotes and reactions were kept: BACKFILL_DAYS of it once more, from the newest message."""
    if not await get_state(pool, "backfill:content"):
        await pool.execute("UPDATE chats SET backfill_done = false, backfill_low = synced_msg_id + 1 WHERE enabled AND synced_msg_id > 0")
        await set_state(pool, "backfill:content", "1")
    prev = await get_state(pool, "backfill:days")
    days = backfill_days()
    was = int(prev["value"] if prev else 90)   # 90: what every chat was read with before this was recorded
    if days > was:
        # from the oldest message of the last `was` days, the part read without gaps. Not the old backfill_low: the
        # cleanup has since removed what is above it. Not the oldest of all: an edit saves an old message on its own,
        # and a chat turned off for long has a gap below its last days
        n = await pool.fetchval(
            "WITH u AS (UPDATE chats c SET backfill_done = false, backfill_low = coalesce("
            "(SELECT min(msg_id) FROM messages m WHERE m.chat_id = c.id AND m.date > now() - make_interval(days => $1)), "
            "c.synced_msg_id + 1) "
            "WHERE enabled AND backfill_done AND synced_msg_id IS NOT NULL RETURNING 1) SELECT count(*) FROM u", was)
        log.info("backfill extended to %s days: %s chats", days, n)
    if not prev or int(prev["value"]) != days:
        await set_state(pool, "backfill:days", str(days))


async def account_pool(account_id: int) -> asyncpg.Pool:
    """A pool that works in the account's schemas. The supervisor has applied the schema already."""
    con = await asyncpg.connect(cfg.database_url)
    try:
        if await schema.pending(con):
            raise schema.MigrationPending()
        user_id = await con.fetchval("SELECT user_id FROM core.accounts WHERE id = $1", account_id)
    finally:
        await con.close()
    if user_id is None:
        raise ValueError(f"no account {account_id}")
    return await asyncpg.create_pool(cfg.database_url, min_size=1, max_size=4,
                                     server_settings=schema.path_settings(account_id, user_id))


async def record_login(pool, account_id: int, tg_id: int, name: str | None, username: str | None) -> bool:
    """An account stays with the Telegram it first logged in to. False, with an alert, when the session is of another
    one, or of one already connected as another account."""
    try:
        wrong = "" if await pool.fetchval(
            "UPDATE core.accounts SET tg_id = $2, name = $3 WHERE id = $1 AND (tg_id IS NULL OR tg_id = $2) RETURNING id",
            account_id, tg_id, name or "") else tr("another Telegram, not the one connected to this account",
                                                   "іншому Telegram, не тому, що підключений до цього акаунта")
    except asyncpg.UniqueViolationError:
        wrong = tr("a Telegram that is already connected as another account", "Telegram, який уже підключений іншим акаунтом")
    if wrong:
        log.error("account %s: the session is of another Telegram account", account_id)
        await set_state(pool, "session", "revoked")
        await raise_alert(pool, tr(f"The session of the chat reader belongs to {wrong}. Collecting for this account is stopped, "
                                   "a new sign-in is needed.",
                                   f"Сесія читача чатів належить {wrong}. Збір для цього акаунта зупинено, "
                                   "потрібен новий вхід."))
        return False
    await set_state(pool, "me", json.dumps({"id": tg_id, "name": name, "username": username}, ensure_ascii=False))
    return True


async def without_login(pool, seconds: int = 900, account_id: int = 1) -> None:
    """A quarter of an hour, not at once again: no crash loop against Telegram with a dead key, or while it asks to wait.
    The owner may never sign in here again, so what he turns off or asks to delete, and what is past its time, does not
    wait for it. No heartbeat: nobody reads the chats."""
    col, cleaned = Collector(pool, None, account_id=account_id), False
    for left in range(seconds, 0, -60):
        try:
            await settings.load(pool)   # first: without it a cleanup would go by the days of .env and delete too much
            await col.let_go()
            await confirm.tidy(pool)   # nobody else does what the owner has confirmed
            if not cleaned:
                await col.cleanup()
                cleaned = True
        except Exception:  # noqa: BLE001 - tried again in a minute
            log.exception("rules and cleanup without a login")
        await asyncio.sleep(min(left, 60))


async def run_collector(account_id: int) -> None:
    """One account, in its own process (started by the supervisor): files under MEDIA_ROOT/acc_<id>."""
    from .internal import serve_internal
    from .writes import Writer
    for h in logging.getLogger().handlers:   # the processes of all accounts write to one log
        h.setFormatter(MaskSecrets(f"%(asctime)s %(levelname)s %(name)s[{account_id}]: %(message)s"))
    pool = await account_pool(account_id)
    user_id = await pool.fetchval("SELECT user_id FROM core.accounts WHERE id = $1", account_id)
    cfg.media_dir = f"{cfg.media_root}/acc_{account_id}"
    session, alerted = await sessions.open_session(pool, account_id, Path(cfg.key_dir))
    client = make_client(session) if session else None
    try:
        if client is None:
            raise errors.UnauthorizedError(None, "no session file")
        await client.connect()
        if not await client.is_user_authorized():
            # to Telethon any refusal is a lost login, a FloodWait or a failure inside Telegram too: this one says which
            await client(GetStateRequest())
        me = await client.get_me()
    except LOST as e:
        log.error("not logged in: %s", e)
        await set_state(pool, "session", "revoked" if client else "none")
        if not (client is None and alerted):   # a key or file alert names the real cause: keep it
            await raise_alert(pool, NO_LOGIN_ALERT)
        await without_login(pool, account_id=account_id)
        sys.exit(1)
    except FLOOD as e:   # the login is fine, but of no use until then
        log.error("Telegram asks to wait %s s", e.seconds)
        await without_login(pool, min(e.seconds + 1, 900), account_id)
        sys.exit(1)
    if not await record_login(pool, account_id, me.id, person_name(me), me.username):
        await client.disconnect()   # going on would mix the chats of two Telegram accounts in one archive
        await without_login(pool, account_id=account_id)
        sys.exit(1)
    await set_state(pool, "session", "ok")
    log.info("account %s logged in as %s", account_id, me.id)
    await sessions.clear_login_alert(pool)  # logged in: an old login alert is no longer true
    await settings.load(pool)
    await extend_backfill(pool)
    col = Collector(pool, client, me.id, account_id)
    col.register()
    writer = Writer(col, me.id, account_id)
    tasks = {asyncio.create_task(col.poll_loop(), name="poll"),
             asyncio.create_task(col.media_loop(), name="media"),
             asyncio.create_task(writer.run(), name="requests"),
             asyncio.create_task(serve_internal(col, me.id, account_id, user_id, writer=writer), name="internal"),
             asyncio.create_task(writer.until_disconnected())}
    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for t in done:
        exc = t.exception()
        log.error("stopped: %r", exc)
        if isinstance(exc, LOST):
            await set_state(pool, "session", "revoked")
            await raise_alert(pool, NO_LOGIN_ALERT)
            await without_login(pool, account_id=account_id)
    sys.exit(1)  # the supervisor starts it again; polling resumes from the watermarks


async def login() -> None:
    """Interactive: the owner types the API id/hash, phone, code and 2FA password himself."""
    import getpass

    pub = Path(cfg.key_dir) / "master.pub"
    try:
        seal(b"", pub)   # fail before the phone and the code, not after
    except CryptoError as e:
        print(tr(f"There is no public key {pub} ({e}). Make the keys and run login again.",
                 f"Немає відкритого ключа {pub} ({e}). Створіть ключі й повторіть login."))
        sys.exit(1)
    folder = Path(cfg.session_file).parent
    try:
        folder.mkdir(parents=True, exist_ok=True)
        writable = os.access(folder, os.W_OK)
    except OSError:
        writable = False
    if not writable:   # docker makes a missing folder as root
        print(tr(f"The session cannot be written to the folder {folder}. On the server, in the folder of the project, run: "
                 "chown 10002:10002 data. Then run login again.",
                 f"У теку {folder} не можна записати сесію. На сервері в теці проєкту виконайте: chown 10002:10002 data. "
                 "Після цього повторіть login."))
        sys.exit(1)
    api_id = input("API ID (my.telegram.org): ").strip()
    if not api_id.isdecimal():   # the hash in its place is a secret: not in a traceback
        print(tr("API ID is the number from my.telegram.org, and something else was typed (the API hash, perhaps). Run login again.",
                 "API ID - це число з my.telegram.org, а введено щось інше (може, API hash). Повторіть login."))
        sys.exit(1)
    api_hash = getpass.getpass(tr("API hash (not shown as you type): ", "API hash (не видно при введенні): ")).strip()
    client = make_client("", int(api_id), api_hash)
    client.login_mode = True
    await client.start(phone=lambda: getpass.getpass(tr("Phone (+1..., not shown): ", "Телефон (+380..., не видно): ")).strip(),
                       code_callback=lambda: getpass.getpass(tr("The code from Telegram (not shown): ",
                                                                "Код з Telegram (не видно): ")).strip())
    me = await client.get_me()
    sealed = seal(client.session.save().encode("utf-8"), Path(cfg.key_dir) / "master.pub")
    for path, data in ((cfg.session_file + ".api", f"{int(api_id)} {api_hash}"),
                       (cfg.session_file + ".sealed", sealed)):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.chmod(path, 0o600)   # os.open keeps the mode of a file that already exists
        with os.fdopen(fd, "w") as f:
            f.write(data)
    print(tr(f"OK: signed in as {person_name(me)}. The session is saved.",
             f"OK: увійшли як {person_name(me)}. Сесію збережено."))
    client.login_mode = False
    await client.disconnect()
