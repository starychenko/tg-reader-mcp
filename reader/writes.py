# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""What agents do in Telegram itself, through the only client there is (collect.ReadOnlyClient), one request at a time.

For the owner alone (a note, a draft, folders, archive, sound): done at once, act(). So is what others see (a message, an edit, a
reaction, a forward, read marks) in the chats he has chosen for that, permits.direct(). In any other chat, and a deletion in all of
them: only from the table requests, after his yes, answer(). Before each act the level, the chat and what is closed are read again from
the database, and what was before is written to the journal, so that it can be put back. What has been confirmed is looked at once more:
the chat and the message must still be those the owner was shown."""
import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import os
import time
from collections import deque
from datetime import datetime, timedelta, timezone

from telethon import errors, utils
from telethon.errors import rpcbaseerrors
from telethon.extensions import BinaryReader
from telethon.tl.functions import account, channels, folders, messages, upload
from telethon.tl.types import (
    DialogFilter, DialogFilterChatlist, DocumentAttributeFilename, DraftMessage, InputChannel, InputFile, InputFolderPeer, InputMediaUploadedDocument,
    InputMediaUploadedPhoto, InputMessageEntityMentionName, InputNotifyPeer, InputPeerChannel, InputPeerNotifySettings, InputPeerSelf, InputReplyToMessage,
    MessageEmpty, MessageEntityBankCard, MessageEntityBlockquote, MessageEntityBold, MessageEntityBotCommand,
    MessageEntityCashtag, MessageEntityCode, MessageEntityEmail, MessageEntityHashtag, MessageEntityItalic, MessageEntityMention, MessageEntityMentionName,
    MessageEntityPhone, MessageEntityPre, MessageEntityStrike, MessageEntityTextUrl, MessageEntityTonAddress, MessageEntityUrl, MessageMediaPoll, MessageMediaToDo,
    MessageMediaWebPage, ReactionCustomEmoji, ReactionEmoji, UpdateMessageID, UpdateNewChannelMessage, UpdateNewMessage, UpdateNewScheduledMessage,
    UpdateShortSentMessage,
)

from . import ahead, confirm, content, journal, markup, outgoing, permits
from .collect import AGENT_WAITS, CHANNELS, FLOOD, LOST, NotYet, away, flood_wait, media_id, media_info, permit, person_name
from .lang import tr
from .scope import NOT_CHOSEN, OWNER_CLOSED

log = logging.getLogger("writes")
LOOK = 2.0            # seconds between two looks for what the owner has confirmed
AGAIN = 20.0          # and when Telegram could not do it
UNKNOWN = (errors.ServerError, errors.TimedOutError)   # something failed inside Telegram, and it may have been done all the same
BROKEN = (*UNKNOWN, ConnectionError, TimeoutError)     # the same, and the connection that broke meanwhile
ONCE = (messages.SendMessageRequest, messages.SendMediaRequest, messages.ForwardMessagesRequest)   # one more of them makes one more message: _made(). The others are the same done twice
TRIES, BREATH = 3, 1.0
PART = 512 * 1024     # bytes of a file in one request: the most Telegram takes
PACE, WINDOW = 30, 600.0   # as many changes in so many seconds: far below what Telegram takes for a robot. Of agents, and as many of the owner
LATE_MIN = 10         # a yes that nobody could act on for so long is about another moment
SEEN = ("message", "text", "reaction", "scheduled")   # the things other people see
FOREVER = datetime(2038, 1, 19, tzinfo=timezone.utc)
SETTLE = 10.0         # seconds for what was on its way when the connection ended
QUOTED = 200          # characters of what was written without his yes, for the journal and the bot
OPENS = tr("this would put the chat into a folder whose chats the owner lets agents see: only the owner does that, in Telegram itself",
           "так чат потрапив би в теку, чати якої власник дозволив бачити агентам: це робить лише він, у самому Telegram")
GONE = tr("there is no such message among the scheduled ones any more: it was sent or cancelled", "серед відкладених такого повідомлення вже немає: його надіслано або скасовано")
CONFIRMED = ("send", "edit", "delete", "react", "forward", "undo")   # the kinds of requests done here (the others: confirm.HERE)

NO_FILES = tr("files are not allowed in this chat", "у цьому чаті не можна надсилати файли")
WORDS = {
    errors.ChatWriteForbiddenError: tr("the account may not write in this chat", "у цьому чаті акаунту не можна писати"),
    errors.UserBannedInChannelError: tr("the account may not write in groups now", "акаунту зараз не можна писати в групах"),
    errors.ChatAdminRequiredError: tr("only administrators may do that in this chat", "у цьому чаті таке можуть лише адміністратори"),
    errors.PeerFloodError: tr("Telegram has limited this account because of too many messages: do not send anything more now",
                              "Telegram обмежив цей акаунт через забагато повідомлень: зараз більше нічого не надсилай"),
    errors.UserIsBlockedError: tr("this person has blocked the owner", "ця людина заблокувала власника"),
    errors.YouBlockedUserError: tr("the owner has blocked this person", "власник заблокував цю людину"),
    errors.MessageEditTimeExpiredError: tr("the message is too old to be edited", "повідомлення вже застаре, щоб його правити"),
    errors.MessageAuthorRequiredError: tr("it is not the owner's own message", "це не повідомлення власника"),
    errors.MessageDeleteForbiddenError: tr("Telegram does not let it be deleted", "Telegram не дає його видалити"),
    errors.ChatForwardsRestrictedError: tr("forwarding is forbidden in that chat", "у тому чаті заборонено пересилати"),
    errors.ReactionInvalidError: tr("this reaction is not allowed here", "така реакція тут не дозволена"),
    errors.FilterIncludeEmptyError: tr("it is the last chat of the folder, and there are no empty ones", "це останній чат теки, а порожніх не буває"),
    errors.TopicDeletedError: tr("there is no such topic any more", "такої теми вже немає"),
    errors.MediaCaptionTooLongError: tr("the text under the file is too long", "текст під файлом задовгий"),
    errors.EntitiesTooLongError: tr("there is too much formatting in the text", "у тексті забагато форматування"),
    errors.ScheduleTooMuchError: tr("a hundred messages are scheduled in this chat already, and Telegram takes no more", "у цьому чаті вже сто відкладених повідомлень, більше Telegram не приймає"),
    errors.ScheduleDateTooLateError: tr("Telegram does not schedule a message so far ahead", "так далеко наперед Telegram повідомлень не відкладає"),
    errors.ScheduleDateInvalidError: tr("Telegram does not take this time", "Telegram не приймає цього часу"),
    errors.ChatSendMediaForbiddenError: NO_FILES,
    errors.ChatSendPhotosForbiddenError: tr("pictures are not allowed in this chat", "у цьому чаті не можна надсилати зображення"),
    errors.PhotoInvalidDimensionsError: tr("Telegram does not take a picture of this size, send it as a file", "Telegram не приймає зображення такого розміру, надішли його файлом"),
    errors.PhotoSaveFileInvalidError: tr("Telegram cannot read this picture, send it as a file", "Telegram не може прочитати це зображення, надішли його файлом"),
}
# those Telethon has no class for
UNNAMED = {
    "TOPIC_CLOSED": tr("the topic is closed", "тему закрито"),
    "CHAT_SEND_DOCS_FORBIDDEN": NO_FILES,
    "PRIVACY_PREMIUM_REQUIRED": tr("this person takes messages only from their contacts and from Telegram Premium",
                                   "ця людина приймає повідомлення лише від контактів і власників Telegram Premium"),
}


def said(e: Exception) -> str:
    """In words, for the agent and the owner."""
    if isinstance(e, UNKNOWN):
        return confirm.UNSURE
    if isinstance(e, (*FLOOD, errors.SlowModeWaitError)):
        return "Telegram " + flood_wait(e)
    if words := next((words for kind, words in WORDS.items() if isinstance(e, kind)), None):
        return words
    if isinstance(e, (PermissionError, ValueError)):
        return str(e)
    why = str(e.message) if type(e).__module__ == rpcbaseerrors.__name__ else type(e).__name__   # its class alone would say nothing
    return UNNAMED.get(why) or tr(f"Telegram refused: {why}", f"Telegram відмовив: {why}")


# ---------- a message the owner is asked about ----------
FOUND = (MessageEntityUrl, MessageEntityEmail, MessageEntityPhone, MessageEntityMention, MessageEntityHashtag, MessageEntityCashtag, MessageEntityBotCommand,
         MessageEntityBankCard, MessageEntityTonAddress)   # Telegram marks these in plain words by itself
FORMATS = {"bold": MessageEntityBold, "italic": MessageEntityItalic, "strike": MessageEntityStrike, "code": MessageEntityCode, "pre": MessageEntityPre,
           "quote": MessageEntityBlockquote, "link": MessageEntityTextUrl}   # those of markup.py
KINDS = {v: k for k, v in FORMATS.items()}


def _file(m, me_id: int = 0) -> str | None:
    """What is in a message besides words. Of a poll or a list only what is asked: others vote and tick while the owner thinks."""
    names = getattr(m.client, "seen", {})
    if isinstance(m.media, MessageMediaPoll):
        return content.poll_label(m.media, votes_too=False)
    if isinstance(m.media, MessageMediaToDo):
        return content.todo_label(m.media, me_id, names, marks_too=False)
    return media_info(m, me_id, names)[0]


def _under(links: str) -> str:
    """The addresses that words hide. They come before the words: a long message is cut, and one at its end would not be seen."""
    return tr(f"[links: {links}]", f"[посилання: {links}]") if links else ""


def line_of(m, me_id: int, most: int, later: bool = False) -> str:
    """In one line: the number, whose it is and what is in it, a file and the addresses under its words too. later: it waits for its time,
    which is said instead of whose it is."""
    who = tr("the owner's own", "власника") if m.out else confirm.name(permits.plain(person_name(m.sender) or "")[:60])   # in quotation marks: anybody may be called "the owner's own"
    head = f"s{m.id}, {permits.clock(m.date.isoformat())}" + (tr(", repeated", ", повторюється") if m.schedule_repeat_period else "") if later else f"{m.id} ({who})"
    text, links = content.text_links(m)
    parts = [_file(m, me_id), _under(", ".join(line.split(" ", 1)[0] for line in links.split("\n") if line)), text]
    words = permits.plain(" ".join(x for x in parts if x))
    left = len(words) - most
    return f'{head}: "{words[:most]}' + ('"' if left <= 0 else tr(f'…" ({left} characters more)', f'…" (і ще символів: {left})'))


def mark_of(m) -> str:
    """Of all that a message says: edited, it has another one. Not of the page an address leads to: Telegram adds that by itself, later."""
    says = [*content.text_links(m), [bytes(e).hex() for e in m.entities or ()], media_id(m) or getattr(getattr(m.media, "poll", None), "id", None), _file(m)]
    return hashlib.sha256(json.dumps(says).encode()).hexdigest()


# ---------- states ----------
def _kept(thing) -> str:
    """An object of Telegram, for the journal."""
    return base64.b64encode(bytes(thing)).decode()


def _thing(kept: str):
    """None: another version of the library does not know it any more. The words of it are kept apart."""
    try:
        return BinaryReader(base64.b64decode(kept)).tgread_object()
    except Exception as e:  # noqa: BLE001
        log.warning("an old state: %r", e)
        return None


def _same(a: dict | None, b: dict | None) -> bool:
    """raw: how it looked, to be put back whole. It is not a part of what is compared."""
    return a == b if a is None or b is None else {**a, "raw": None} == {**b, "raw": None}


def _reply(topic: int | None, to: int | None) -> InputReplyToMessage | None:
    """General, the first topic of a forum, is the chat itself."""
    topic = topic if topic and topic > 1 else None
    return InputReplyToMessage(reply_to_msg_id=to or topic, top_msg_id=topic) if to or topic else None


def _number(answer, random_id: int, timed: bool) -> tuple:
    """Of the message just made, and the message itself if it waits for its time: those have numbers of their own, and which of the two it
    is the answer says, not what was asked for."""
    if isinstance(answer, UpdateShortSentMessage):
        return answer.id, None
    there = getattr(answer, "updates", ())
    if waits := next((u.message for u in there if isinstance(u, UpdateNewScheduledMessage)), None):
        return waits.id, waits
    if timed and not any(isinstance(u, (UpdateNewMessage, UpdateNewChannelMessage)) for u in there):
        return None, None   # a number, and nothing says of which kind
    return next((u.id for u in there if isinstance(u, UpdateMessageID) and u.random_id == random_id), None), None


def _random(request_id: int, at: datetime) -> int:
    """Always the same for one request: Telegram takes a repeated one for the same message. Its time is there because a database put
    back from a copy counts the requests from an old number again."""
    return int.from_bytes(hashlib.sha256(f"{request_id} {at.timestamp()}".encode()).digest()[:8], "big", signed=True) or 1


def _emoji(reaction) -> str:
    return reaction.emoticon if isinstance(reaction, ReactionEmoji) else f"id:{reaction.document_id}" if isinstance(reaction, ReactionCustomEmoji) else ""


def _reaction(emoji: str):
    return ReactionCustomEmoji(int(emoji[3:])) if emoji.startswith("id:") else ReactionEmoji(emoji.replace("\ufe0f", ""))   # Telegram takes it without the mark


def _line(title: str) -> str:
    """The name of a topic as the tools may show it: mcp_server.titled()."""
    return permits.plain(title).replace("|", "/")


def _quoted(text: str, found: list = (), p: dict = {}) -> str:
    """What nobody has confirmed the owner is told, on a line of its own: with the archive of the chat that line goes too (Collector.purge).
    p: what was sent, its file comes first."""
    file = f"{p['file_name']}, {outgoing.weight(p['size'])}." if "sha256" in p else ""
    words = permits.plain(f"{file} {_under(', '.join(extra for kind, *_, extra in found if kind == 'link'))} {text}")
    return f"\n{confirm.name(words[:QUOTED] + '…' * (len(words) > QUOTED))}"


def _sum(text: str | None) -> str:
    """To know again whether the words are still those: what an agent has written the owner may have rewritten since."""
    return hashlib.sha256((text or "").encode()).hexdigest()[:8]


def _entities(found: list) -> list:
    """The formatting of markup.py as Telegram takes it."""
    return [FORMATS[kind](start, n, *([extra or ""] if kind in ("link", "pre") else ())) for kind, start, n, extra in found]


def _marks(entities) -> dict:
    """The formatting in a state; nothing for plain words, for which there is nothing either in the entries of the journal made before."""
    found = [(KINDS.get(type(e)) or type(e).__name__, e.offset, e.length, next((str(v) for k, v in e.to_dict().items() if v and k not in ("_", "offset", "length")), None))
             for e in entities or () if not isinstance(e, FOUND)]
    return {"marks": markup.ranges(found)} if found else {}


def _new_text(text: str, found: list, now: dict) -> dict:
    """The text of an agent as a state: the picture stands where it stood."""
    entities = _entities(found)
    return {"text": text, "plain": not found, **_marks(entities), "raw": {"entities": [_kept(e) for e in entities], "page": False, "above": now["raw"]["above"]}}


def _wording(text: str, entities) -> str:
    return _sum(json.dumps([text, _marks(entities)]))


def _waiting(m) -> dict:
    """A scheduled message as a state."""
    return {"said": _wording(m.message or "", m.entities), "at": m.date.isoformat(), "file": media_id(m), "repeat": m.schedule_repeat_period, "raw": {
        "text": m.message or "", "entities": [_kept(e) for e in m.entities or ()], "page": isinstance(m.media, MessageMediaWebPage), "above": bool(m.invert_media)}}


def _anew(p: dict, now: dict) -> dict:
    """The same with the text or the time an agent has given."""
    to = dict(now)
    if "text" in p:
        text, found = markup.of(p)
        entities = _entities(found)
        to |= {"said": _wording(text, entities), "raw": {**now["raw"], "text": text, "entities": [_kept(e) for e in entities], "page": False}}
    return to | ({"at": permits.still(p["at"]).isoformat()} if "at" in p else {})


def _with_file(p: dict, text: str):
    """Whether a message is the one with this file. Telegram makes a photo of its own of a picture, without a name."""
    def same(m) -> bool:
        there = media_info(m)[1] == "photo" if p["picture"] else m.file is not None and (m.file.name, m.file.size) == (p["file_name"], p["size"])
        return there and m.message == text
    return same


def _plain_layout(m) -> None:
    if m.rich_message is not None:
        raise PermissionError(tr("a message laid out as a page is edited only in Telegram itself", "повідомлення, зверстане як сторінка, правлять лише в самому Telegram"))


def _copy_of(source):
    """Whether a message is this one, forwarded."""
    return lambda m: m.fwd_from is not None and (m.message, media_id(m)) == (source.message, media_id(source))


async def open_peer(col, chat, owner: bool = False, closed: bool = False):
    """Where to send a request about the chat. One hidden from agents is refused here; read on every call: without the list nothing is
    read or written. owner: his own click, to which a chat that he has not chosen for agents is as good as any; closed: one he has closed too."""
    if isinstance(chat, str) and chat.startswith("@"):
        await col.dialog()
        peer = await col.client.get_input_entity(chat)
    else:
        chat_id = int(chat)
        peer = await col.dialog(chat_id)
        if peer is None:
            try:
                peer = await col.client.get_input_entity(chat_id)
            except ValueError:   # not met yet
                if col.all_peers:
                    raise
                raise NotYet from None
    if (why := (await col.sight()).why(col.peer_id(peer))) and not (owner and why == NOT_CHOSEN or closed and why == OWNER_CLOSED):
        raise PermissionError(why)
    return peer


class Over(NotYet):
    def __init__(self):
        ValueError.__init__(self, tr("there is no connection to Telegram now, so it was not done: ask again in a minute",
                                     "звʼязку з Telegram зараз немає, тому не зроблено: попроси ще раз за хвилину"))


class Writer:
    """A thing that can be changed is named by a ref: {"what", "chat", ...}. Its state is read by _is_<what>, put by _put_<what>."""

    def __init__(self, col, me_id: int, account_id: int):
        self.col, self.pool, self.client, self.me_id, self.account_id = col, col.pool, col.client, me_id, account_id
        self.made: dict[bool, deque[float]] = {True: deque(), False: deque()}   # when the last changes were made, those the owner has said yes to and the others
        self.lock = asyncio.Lock()          # one at a time: what was before must be what this change has changed. Taken by turn()
        self.over = False                   # the connection has ended for good
        self.owners = False                 # the act going on is the owner's own click, not something an agent has asked for
        self.confirmed: int | None = None   # or it is that, and he has said yes: the number of the request
        self.again = False                  # which was begun before, and nobody knows how that ended
        self.there: int | None = None       # the chat an agent writes in at once: whether it still may is asked before every request
        self.begun = False                  # a request of this act has left

    # ---------- the way out ----------
    async def until_disconnected(self) -> None:
        """The connection is gone for good, and whoever waits for this ends with it: first what was on its way comes to its end, and
        the owner is told how."""
        try:
            await self.client.run_until_disconnected()
        except asyncio.CancelledError:
            raise
        except Exception:
            await self._settled()
            raise
        await self._settled()

    async def _settled(self) -> None:
        self.over = True
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(SETTLE), self.lock:
                pass

    @contextlib.asynccontextmanager
    async def turn(self):
        """One at a time. Whoever has waited for it until the connection has ended does nothing, and is told so."""
        async with self.lock:
            if self.over:
                raise Over
            yield

    async def _allowed(self, needed: str) -> None:
        if not self.owners:
            await permits.check(self.pool, needed)
            if self.there is not None:
                await permits.check_chat(self.pool, self.there)

    async def _let(self, request, needed: str):
        """Lets one request through the client, this very object."""
        token = permit.set((request, needed))
        try:
            return await self.client(request)
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            raise ConnectionError("closed while waiting for the answer") from None   # not this task: Telethon has let go of the request
        except (errors.AuthKeyNotFound, errors.InvalidBufferError) as e:   # what ends a connection is no answer to a request
            raise ConnectionError("ended while waiting for the answer") from e
        finally:
            permit.reset(token)

    async def write(self, request, needed: str, again: bool = False):
        """The only way out for what changes something. again: the same one once more, which is no other change."""
        again = again or self.again
        await self._allowed(needed)
        now, made = time.monotonic(), self.made[self.owners or self.confirmed is not None]
        while made and made[0] < now - WINDOW:
            made.popleft()
        if len(made) >= PACE and not again:
            left = int((made[0] + WINDOW - now) / 60) + 1
            raise PermissionError(tr(f"{PACE} changes in {WINDOW / 60:.0f} minutes are the most: go on in {left} min",
                                     f"не більше {PACE} змін за {WINDOW / 60:.0f} хвилин: далі за {left} хв"))
        if not again:
            made.append(now)
        if self.confirmed is not None and not self.again:   # from here on nobody may say that it was not done
            await self.pool.execute("UPDATE requests SET tried_at = now() WHERE id = $1 AND tried_at IS NULL", self.confirmed)
        first = None   # how it failed when it may have been done
        for left in range(0 if isinstance(request, ONCE) else TRIES - 1, -1, -1):
            try:
                if first is not None:
                    await self._allowed(needed)
                self.begun = True
                return await self._let(request, needed)
            except (*LOST, errors.MessageNotModifiedError):   # the second one says that it is done
                raise
            except Exception as e:  # noqa: BLE001
                first = first or e
                if not isinstance(first, UNKNOWN):
                    raise
                if not left or not isinstance(e, UNKNOWN):   # why it is not repeated says nothing of the first time
                    raise first from (e if e is not first else None)
            await asyncio.sleep(BREATH)

    async def _upload(self, p: dict) -> InputFile:
        """The bytes, before the message that names them. Nobody sees a part of a file: it is no change to be counted, and one that fails
        has done nothing. Asked before every part: what the owner forbids meanwhile goes no further."""
        data, number = await outgoing.take(self.pool, p), int.from_bytes(os.urandom(8), "big", signed=True)
        parts, patience = range(0, len(data), PART), AGENT_WAITS
        for i, start in enumerate(parts):
            left = TRIES
            while True:
                await self._allowed("send")
                try:
                    await self._let(upload.SaveFilePartRequest(number, i, data[start:start + PART]), "send")
                    break
                except LOST:
                    raise
                except FLOOD as e:   # without Premium Telegram asks for it in the middle of any file
                    patience -= e.seconds
                    if patience < 0:
                        raise
                    await asyncio.sleep(e.seconds)
                except BROKEN as e:
                    log.warning("a part of a file: %r", e)
                    left -= 1
                    if not left:
                        raise Over from e
                    await asyncio.sleep(BREATH)
        return InputFile(number, len(parts), f"picture.{p['looks']}" if p["picture"] else p["file_name"], hashlib.md5(data, usedforsecurity=False).hexdigest())

    async def _saying(self, p: dict, peer, text: str, found: list, **more) -> tuple:
        """The request that sends the words, with their file if there is one; how to know its message again; what it is called. No page an
        address leads to: the owner has seen none. Its time is looked at last: a file takes a while."""
        entities = _entities(found) or None

        def timed(what: str) -> str:
            if "at" in p:
                more["schedule_date"] = permits.still(p["at"])
            return what + (tr(f" for {permits.clock(p['at'])}", f" на {permits.clock(p['at'])}") if "at" in p else "")
        if "sha256" not in p:
            what = timed(tr("a message", "повідомлення"))
            return messages.SendMessageRequest(peer, text, no_webpage=True, entities=entities, **more), lambda m: m.message == text, what
        file = await self._upload(p)
        media, what = (InputMediaUploadedPhoto(file), tr("a picture", "зображення")) if p["picture"] else \
            (InputMediaUploadedDocument(file, p["mime"], [DocumentAttributeFilename(p["file_name"])], force_file=True), tr("a file", "файл"))
        what = timed(what)
        return messages.SendMediaRequest(peer, media, text, entities=entities, **more), _with_file(p, text), what

    # ---------- the things ----------
    async def _dialog(self, peer):
        found = await self.col.dialogs_of([peer], alone=True)
        if not found:
            raise PermissionError(tr("Telegram tells nothing of this chat now", "Telegram зараз нічого не каже про цей чат"))
        return found[0]

    async def _topic(self, peer, topic: int):
        found = next((t for t in (await self.col.forum_topics(peer))[0] if t.id == topic), None) if isinstance(peer, InputPeerChannel) else None
        if found is None:
            raise ValueError(tr(f"there is no topic {topic} in this chat", f"у цьому чаті немає теми {topic}"))
        return found

    async def _message(self, peer, msg_id: int, own: bool = False):
        """ValueError: there is none, and nothing else is said by it."""
        msg_id = int(msg_id)
        try:
            m = await self.client.get_messages(peer, ids=msg_id)
        except ValueError as e:   # so Telethon says that Telegram has failed several times
            raise PermissionError(tr("Telegram does not show this message now, try again later", "Telegram зараз не показує це повідомлення, спробуй пізніше")) from e
        if m is None or getattr(m, "action", None) is not None:
            raise ValueError(tr(f"there is no message {msg_id} in this chat", f"повідомлення {msg_id} у цьому чаті немає"))
        if own and not (m.out or isinstance(peer, InputPeerSelf)):
            raise PermissionError(tr("it is not the owner's own message", "це не повідомлення власника"))
        return m

    async def _is_draft(self, ref: dict, peer) -> dict | None:
        topic = ref.get("topic")
        d = (await self._topic(peer, topic)).draft if topic else (await self._dialog(peer)).dialog.draft
        if not isinstance(d, DraftMessage):
            return None
        to = getattr(d.reply_to, "reply_to_msg_id", None)
        to = to if to != topic else None
        if not (d.message or to or d.media or d.rich_message):
            return None
        return {"text": d.message, "reply_to": to, "raw": _kept(d), **_marks(d.entities)} | ({"rich": True} if d.rich_message else {})

    async def _put_draft(self, ref: dict, peer, to: dict | None) -> None:
        """The owner's own comes back whole, and so does formatting; that of an agent opens no page."""
        to = to or {"text": "", "reply_to": None}
        reply = _reply(ref.get("topic"), to["reply_to"])
        if d := _thing(to["raw"]) if to.get("raw") else None:
            request = messages.SaveDraftRequest(peer, d.message, no_webpage=d.no_webpage, invert_media=d.invert_media, reply_to=d.reply_to or reply,
                                                entities=await self._sent_so(d.entities), media=d.media, effect=d.effect, suggested_post=d.suggested_post)
        else:
            request = messages.SaveDraftRequest(peer, to["text"], no_webpage=True if to["text"] else None, reply_to=reply)
        await self.write(request, "self")

    async def _sent_so(self, got) -> list | None:
        """As they are sent: a person mentioned without a @name is named there in another way than in what comes."""
        out = []
        for e in got or ():
            if isinstance(e, MessageEntityMentionName):
                try:
                    e = InputMessageEntityMentionName(e.offset, e.length, utils.get_input_user(await self.client.get_input_entity(e.user_id)))
                except (TypeError, ValueError):
                    continue   # the words stay
            out.append(e)
        return out or None

    async def _is_archived(self, _ref: dict, peer) -> dict:
        return {"archived": bool((await self._dialog(peer)).archived)}

    async def _put_archived(self, _ref: dict, peer, to: dict) -> None:
        if not to["archived"]:
            d = await self._dialog(peer)
            await self._not_opened(d, lambda: setattr(d, "archived", False))
        await self.write(folders.EditPeerFoldersRequest([InputFolderPeer(peer, int(to["archived"]))]), "self")

    async def _is_muted(self, _ref: dict, peer) -> dict:
        """None: the chat has no word of its own and goes by those of its kind; "on": it has, and it is not muted."""
        until = (await self._dialog(peer)).dialog.notify_settings.mute_until
        return {"until": None if until is None else until.isoformat() if until > datetime.now(timezone.utc) else "on"}

    async def _put_muted(self, _ref: dict, peer, to: dict) -> None:
        """Telegram takes the settings of a chat whole: the rest of them goes back as it was."""
        d, until = await self._dialog(peer), to["until"]
        s = d.dialog.notify_settings
        if until in (None, "on") or datetime.fromisoformat(until) < FOREVER:   # for a time: then the sound comes back by itself
            await self._not_opened(d, lambda: setattr(s, "mute_until", None))
        await self.write(account.UpdateNotifySettingsRequest(InputNotifyPeer(peer), InputPeerNotifySettings(
            mute_until=None if until is None else 0 if until == "on" else datetime.fromisoformat(until), show_previews=s.show_previews, silent=s.silent, sound=s.other_sound,
            stories_muted=s.stories_muted, stories_hide_sender=s.stories_hide_sender, stories_sound=s.stories_other_sound)), "self")

    async def _folders(self) -> list[tuple[str, DialogFilter | DialogFilterChatlist]]:
        """With their names, which may be the same."""
        got = await self.client(messages.GetDialogFiltersRequest())
        return [((getattr(f.title, "text", f.title) or "").strip(), f) for f in getattr(got, "filters", got) if isinstance(f, (DialogFilter, DialogFilterChatlist))]

    async def _shown(self) -> set[str]:
        """The folders whose chats the owner has chosen for agents to see. None for his own click: he may put there what he likes."""
        return set() if self.owners else {r["name"].lower() for r in await self.pool.fetch("SELECT name FROM chosen_folders")}

    async def _not_opened(self, d, change) -> None:
        """A folder may leave out what is muted or archived. change: of the dialog as it was read. An agent does not bring a chat into a
        folder that is chosen, nor when the mode is off: with it on, the chat would be seen."""
        if not (names := await self._shown()):
            return
        there = [f for title, f in await self._folders() if title.lower() in names]
        out = [f for f in there if not self._inside(f, d)]
        change()
        if any(self._inside(f, d) for f in out):
            raise PermissionError(OPENS)

    async def _folder(self, name: str) -> DialogFilter:
        every = await self._folders()
        f = next((f for title, f in every if title.lower() == name.strip().lower()), None)
        if isinstance(f, DialogFilterChatlist):
            raise PermissionError(tr(f'the folder "{name}" is shared with other people: only the owner changes it',
                                     f'тека "{name}" спільна з іншими людьми: її міняє лише власник'))
        if f is None:
            if not self.owners and (await self.col.sight()).chosen is not None:   # what folders there are says something of the chats in them
                raise ValueError(tr(f'there is no folder "{name}"', f'теки "{name}" немає'))
            there = ", ".join(title for title, f in every if isinstance(f, DialogFilter)) or "-"
            raise ValueError(tr(f'there is no folder "{name}"; there are: {there}', f'теки "{name}" немає; є: {there}'))
        return f

    def _inside(self, f: DialogFilter | DialogFilterChatlist, d) -> bool:
        ids = {"include": {self.col.peer_id(p) for p in (*f.pinned_peers, *f.include_peers)}, "exclude": {self.col.peer_id(p) for p in getattr(f, "exclude_peers", ())}}
        return self.col.in_folder(f, d, d.id, ids)

    async def _is_folder(self, ref: dict, peer) -> dict:
        f, d = await self._folder(ref["folder"]), await self._dialog(peer)
        return {"in": self._inside(f, d), "raw": {"pinned": next((i for i, p in enumerate(f.pinned_peers) if self.col.peer_id(p) == d.id), None)}}

    async def _put_folder(self, ref: dict, peer, to: dict) -> None:
        """A folder holds chats by a list and by their kind: what the list alone cannot do is said by the list of exceptions."""
        if to["in"] and ref["folder"].strip().lower() in await self._shown():
            raise PermissionError(OPENS)
        f, d, pinned = await self._folder(ref["folder"]), await self._dialog(peer), (to.get("raw") or {}).get("pinned")

        def without(peers: list) -> list:
            return [p for p in peers if self.col.peer_id(p) != d.id]
        if to["in"]:
            f.exclude_peers = without(f.exclude_peers)
            if pinned is not None:   # it was, at this place
                rest = without(f.pinned_peers)
                f.pinned_peers, f.include_peers = [*rest[:pinned], peer, *rest[pinned:]], without(f.include_peers)
            if not self._inside(f, d):
                f.include_peers = [*f.include_peers, peer]
        else:
            f.pinned_peers, f.include_peers = without(f.pinned_peers), without(f.include_peers)
            if self._inside(f, d):
                f.exclude_peers = [*f.exclude_peers, peer]
        await self.write(messages.UpdateDialogFilterRequest(f.id, f), "self")

    async def _is_message(self, ref: dict, peer) -> dict | None:
        """One the agent has made."""
        try:
            m = await self._message(peer, ref["msg"], own=True)
        except ValueError:
            return None
        return {"id": ref["msg"], "said": _sum(m.message)}

    async def _put_message(self, ref: dict, peer, to: dict | None) -> None:
        if to is not None:
            raise ValueError(tr("a deleted message does not come back", "видалене повідомлення не повернути"))
        await self._delete(peer, ref["msg"])

    async def _delete(self, peer, msg_id: int) -> None:
        if isinstance(peer, InputPeerChannel):
            await self.write(channels.DeleteMessagesRequest(InputChannel(peer.channel_id, peer.access_hash), [msg_id]), "send")
        elif isinstance(peer, InputPeerSelf):
            await self.write(messages.DeleteMessagesRequest([msg_id], revoke=False), "self")
        else:
            await self.write(messages.DeleteMessagesRequest([msg_id], revoke=True), "send")

    @contextlib.contextmanager
    def archive(self):
        """Telethon tells nobody of what it has changed itself, so what is stored is corrected here. It is done in Telegram already: a
        failure of this is no failure of that."""
        try:
            yield
        except LOST:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("the archive: %r", e)

    async def _stored(self, peer, chat: int, msg_id: int) -> None:
        with self.archive():
            if chat in self.col.peers and (m := await self.client.get_messages(peer, ids=msg_id)):
                await self.col.save(chat, m)
                await self.col.react(chat, msg_id, m.reactions)

    async def _is_text(self, ref: dict, peer) -> dict:
        m = await self._message(peer, ref["msg"], own=True)
        _plain_layout(m)
        page = isinstance(m.media, MessageMediaWebPage)
        return {"text": m.message or "", "plain": not page and all(isinstance(e, FOUND) for e in m.entities or ()), **_marks(m.entities),
                "raw": {"entities": [_kept(e) for e in m.entities or ()], "page": page, "above": bool(m.invert_media)}}

    async def _put_text(self, ref: dict, peer, to: dict) -> None:
        """The agent's text shows no page: the owner has not seen one. What he had written comes back as it was."""
        raw = to["raw"]
        entities = [e for kept in raw["entities"] if (e := _thing(kept))]
        await self.write(messages.EditMessageRequest(peer, ref["msg"], no_webpage=None if raw["page"] else True, invert_media=raw["above"] or None, message=to["text"],
                                                     entities=await self._sent_so(entities)), "send")

    async def _queue(self, peer) -> list:
        """What waits for its time in the chat, the first to go on top. Not iter_messages(scheduled=True): that one ends where the numbers
        do not go down, and they stand here in no order."""
        try:
            got = await self.client(messages.GetScheduledHistoryRequest(peer, 0))
        except ValueError as e:   # as in _message()
            raise PermissionError(tr("Telegram does not show the scheduled messages now, try again later", "Telegram зараз не показує відкладених повідомлень, спробуй пізніше")) from e
        people, out = {utils.get_peer_id(e): e for e in (*got.users, *got.chats)}, [m for m in got.messages if not isinstance(m, MessageEmpty)]
        for m in out:
            m._finish_init(self.client, people, None)
        return sorted(out, key=lambda m: (m.date, m.id))

    async def queue(self, peer) -> list[tuple]:
        """The same, each with whether an agent changes it at once: only what it has scheduled itself and nobody has touched since."""
        there, chat = await self._queue(peer), self.col.peer_id(peer)
        own = {json.loads(r["ref"])["msg"]: json.loads(r["became"]) for r in (await ahead.found(self.pool) if there else ())
               if r["own"] and (r["account_id"], r["chat_id"]) == (self.account_id, chat)}
        return [(m, _same(own.get(m.id), _waiting(m))) for m in there]

    async def _scheduled(self, peer, n: int, edit: bool = False) -> tuple:
        """One of them."""
        found = next((x for x in await self.queue(peer) if x[0].id == n), None)
        if found is None:
            raise ValueError(GONE)
        if edit:
            _plain_layout(found[0])
        return found

    async def _is_scheduled(self, ref: dict, peer) -> dict | None:
        return next((_waiting(m) for m in await self._queue(peer) if m.id == ref["msg"]), None)

    async def _put_scheduled(self, ref: dict, peer, to: dict | None) -> None:
        """Without its time Telegram would take the number for that of an ordinary message. What the owner cancels is not counted: he may
        cancel all there is at once."""
        if to is None:
            await self.write(messages.DeleteScheduledMessagesRequest(peer, [ref["msg"]]), "send", again=self.owners)
            return
        raw, at = to["raw"], permits.still(to["at"])
        entities = [e for kept in raw["entities"] if (e := _thing(kept))]
        await self.write(messages.EditMessageRequest(peer, ref["msg"], no_webpage=None if raw["page"] else True, invert_media=raw["above"] or None, message=raw["text"],
                                                     entities=await self._sent_so(entities), schedule_date=at, schedule_repeat_period=to["repeat"]), "send")

    async def _is_reaction(self, ref: dict, peer) -> dict:
        r = (await self._message(peer, ref["msg"])).reactions
        mine = sorted((x for x in (r.results if r else ()) if x.chosen_order is not None), key=lambda x: x.chosen_order)
        return {"emoji": [e for x in mine if (e := _emoji(x.reaction))]}

    async def _put_reaction(self, ref: dict, peer, to: dict) -> None:
        await self.write(messages.SendReactionRequest(peer, ref["msg"], reaction=[_reaction(e) for e in to["emoji"]]), "send")

    async def state(self, ref: dict, peer):
        return await getattr(self, "_is_" + ref["what"])(ref, peer)

    async def put(self, ref: dict, peer, to) -> None:
        try:
            await getattr(self, "_put_" + ref["what"])(ref, peer, to)
        except errors.MessageNotModifiedError:
            pass   # it is so
        except UNKNOWN:
            if not await self._is_so(ref, peer, to):
                raise
        await self.follow(ref, peer)

    async def _is_so(self, ref: dict, peer, to) -> bool:
        """After a failure; Telegram may be of no help here either."""
        try:
            return _same(await self.state(ref, peer), to)
        except LOST:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("the state after a failure: %r", e)
            return False

    async def follow(self, ref: dict, peer) -> None:
        """What is stored here goes after what was done there."""
        if ref["what"] in ("archived", "folder"):   # the list of dialogs in the database is read again
            await self.pool.execute("SELECT request_rules_refresh()")
        elif ref["what"] in ("text", "reaction"):
            await self._stored(peer, ref["chat"], ref["msg"])
        elif ref["what"] == "message":
            with self.archive():
                self.col.gone.add((ref["chat"] if ref["chat"] <= CHANNELS else None, ref["msg"]))
                await self.col.forget([ref["msg"]], ref["chat"])

    # ---------- the journal ----------
    async def _title(self, chat: int) -> str | None:
        return await self.pool.fetchval("SELECT title FROM dialogs WHERE id = $1", chat)

    async def _name(self, chat: int) -> str:
        return await self._title(chat) or str(chat)   # an account that was deleted has no name

    async def _account(self) -> str:
        """Empty when the owner has one."""
        return await confirm.account(self.pool, self.account_id)

    async def title(self, chat: int) -> str:
        """With the account, when the owner has several."""
        name, of = tr("Saved Messages", "Збережене") if chat == self.me_id else await self._name(chat), await self._account()
        name = " ".join(name.split())   # an entry has its words on lines of their own: _quoted()
        return f'"{name}"' + (tr(f' (account "{of}")', f' (акаунт "{of}")') if of else "")

    async def record(self, ref: dict, was, became, text: str, owner: bool = False, about: int | None = None) -> int:
        """about: the chat it tells of, when that is not where the thing is."""
        if ref["what"] == "scheduled" and became:   # its words are kept only where they are needed to be put back
            became = {k: v for k, v in became.items() if k != "raw"}
        return await journal.write(self.pool, f"Telegram, {await self.title(ref['chat'])}: {text}", "telegram", json.dumps(ref, ensure_ascii=False, sort_keys=True),
                                   was, became, account_id=self.account_id, chat_id=about or ref["chat"], owner=owner, by_collector=True)

    async def tell(self, chat: int, text: str, owner: bool = False, to: int | None = None) -> None:
        """Of what cannot be put back. The words in it go with the archive of the chat, as those of record() do. to: another chat it names."""
        await journal.told(self.pool, f"Telegram, {await self.title(chat)}: {text}", owner, account_id=self.account_id, chat_id=chat, to=to)

    @contextlib.asynccontextmanager
    async def doubtful(self, chat: int, text: str, to: int | None = None):
        """What others see and an agent does at once: when nobody knows whether it was done, the owner hears of that too."""
        try:
            yield
        except BROKEN as e:
            if self.there is not None and self.begun:
                what, _, words = text.partition("\n")   # _quoted(): on a line of its own
                try:
                    # shorter than UNSURE: the bot shows the beginning of an entry, and the words matter more
                    await self.tell(chat, what + tr(": not known whether it was done, look in the chat", ": невідомо, чи зроблено, глянь у чаті") + (f"\n{words}" if words else ""), to=to)
                except Exception as x:  # noqa: BLE001 - the agent is told all the same
                    log.warning("telling of %r: %r", e, x)
            raise

    async def change(self, ref: dict, peer, to, text: str, owner: bool = False) -> int | None:
        """The number of the change; none when it is so already."""
        was = await self.state(ref, peer)
        if _same(was, to):
            return None
        async with self.doubtful(ref["chat"], text):
            await self.put(ref, peer, to)
        return await self.record(ref, was, to, text, owner)

    # ---------- at once ----------
    async def act(self, b: dict) -> dict:
        """What an agent does without a question: {"text": what was done, "change": its number in the journal, "msg_id"}."""
        do = {"note": self._note, "draft": self._draft, "archive": self._organize, "unarchive": self._organize, "mute": self._organize,
              "unmute": self._organize, "add_to_folder": self._organize, "remove_from_folder": self._organize, "send": self._say, "edit": self._mend,
              "cancel": self._mend, "react": self._mend, "forward": self._pass, "read": self._read, "undo": self._undo}.get(b.get("action"))
        if do is None:
            raise ValueError(f"action: {b.get('action')}")
        async with self.turn():
            self.begun = False
            try:
                return await do(b)
            except LOST:
                raise
            except errors.RPCError as e:
                raise PermissionError(said(e)) from e
            except Exception as e:
                if self.begun and away(e):   # the database too: what has left cannot be written down
                    raise PermissionError(confirm.UNSURE) from e
                raise
            finally:
                self.there = None

    async def _note(self, b: dict) -> dict:
        text = permits.message(b.get("text"))
        request = messages.SendMessageRequest(InputPeerSelf(), text, no_webpage=True)
        return await self._new(InputPeerSelf(), request, request.random_id, self.me_id, lambda m: m.message == text, tr("a note", "нотатка"), said=text)

    async def _direct(self, chat) -> tuple:
        """A chat where the owner lets agents write at once, or his Saved Messages, which nobody else sees."""
        peer = await open_peer(self.col, chat)
        await permits.check(self.pool, "send")
        if (chat := self.col.peer_id(peer)) != self.me_id:
            await permits.check_chat(self.pool, chat)
            self.there = chat
        return peer, chat

    async def _say(self, b: dict) -> dict:
        if "sha256" in b:
            outgoing.fits(b)
        (text, found), topic, to = markup.of(b), int(b.get("topic") or 0) or None, int(b.get("reply_to") or 0) or None
        peer, chat = await self._direct(b["chat"])
        if topic:
            await self._topic(peer, topic)
        if to:
            await self._message(peer, to)
        request, same, what = await self._saying(b, peer, text, found, reply_to=_reply(topic, to))
        done = await self._new(peer, request, request.random_id, chat, same, what, said=text, needed="send", quote=_quoted(text, found, b))
        return self._sent(done, chat, "at" in b)

    async def _pass(self, b: dict) -> dict:
        """A message of any open chat: to Saved Messages, where nobody sees it, or on to a chat where agents write at once."""
        peer = await open_peer(self.col, b["chat"])
        source, m = self.col.peer_id(peer), await self._message(peer, b["msg_id"])
        if b.get("to"):
            there, chat = await self._direct(b["to"])
            request = messages.ForwardMessagesRequest(peer, [m.id], there)
            # from where and what, in an entry of that chat: closed or forgotten, it takes its name and its words along
            told = tr(f"message {m.id} forwarded to {await self.title(chat)}", f"повідомлення {m.id} переслано в {await self.title(chat)}") + \
                _quoted(" ".join(x for x in (_file(m, self.me_id), m.message) if x))
            async with self.doubtful(source, told, to=chat):
                done = await self._new(there, request, request.random_id[0], chat, _copy_of(m), tr("a forwarded message", "переслане повідомлення"), said=m.message, needed="send")
            await self.tell(source, told, to=chat)
            return self._sent(done, chat)
        request, title = messages.ForwardMessagesRequest(peer, [m.id], InputPeerSelf()), await self.title(source)
        return await self._new(InputPeerSelf(), request, request.random_id[0], self.me_id, _copy_of(m),
                               tr(f"a message from {title}", f"повідомлення з {title}"), said=m.message, about=source)

    @staticmethod
    def _went(done: dict, chat: int, timed: bool) -> tuple[str, str]:
        """In one word, and its number, if Telegram has said it: what waits for its time is never called sent."""
        if done["msg_id"] or not timed:
            return tr("sent", "надіслано"), f" [{chat}/{done['msg_id']}]" if done["msg_id"] else ""
        return tr("scheduled", "відкладено"), f" [s{done['scheduled']}]" if done.get("scheduled") else ""

    def _sent(self, done: dict, chat: int, timed: bool = False) -> dict:
        how, number = self._went(done, chat, timed)
        return {**done, "text": f"{how}, {done['text']}{number}"}

    async def _mend(self, b: dict) -> dict:
        """The owner's own message gets another text, or any message his reaction."""
        if "later" in b:
            return await self._remake(b)
        text, found = markup.of(b) if b["action"] == "edit" else ("", [])
        peer, chat = await self._direct(b["chat"])
        n = int(b["msg_id"])
        ref = {"what": "text" if text else "reaction", "chat": chat, "msg": n}
        if text:
            words, to = tr(f"message {n} edited", f"змінено повідомлення {n}"), _new_text(text, found, await self.state(ref, peer))
        else:
            emoji = str(b.get("emoji") or "").replace("\ufe0f", "")
            words, to = tr(f"reaction {emoji or '-'} to message {n}", f"реакція {emoji or '-'} на повідомлення {n}"), {"emoji": [emoji] if emoji else []}
        return self._told(words, await self.change(ref, peer, to, words + (_quoted(text, found) if text else "")))

    async def _remake(self, b: dict) -> dict:
        """Another text or time for a scheduled message, or it is cancelled."""
        peer, chat = await self._direct(b["chat"])
        ref = {"what": "scheduled", "chat": chat, "msg": int(b["later"])}
        m, own = await self._scheduled(peer, ref["msg"], edit=b["action"] == "edit")
        if not own:
            raise PermissionError(tr("an agent changes at once only what it has scheduled itself: ask again, for the owner to confirm it",
                                     "одразу агент міняє лише те, що відклав сам: попроси ще раз, щоб підтвердив власник"))
        if b["action"] == "cancel":
            return {"text": await self._cancel(ref, peer), "change": None}
        words = self._remade(ref, b)
        return self._told(words, await self.change(ref, peer, _anew(b, _waiting(m)), words + (_quoted(*markup.of(b)) if "text" in b else "")))

    @staticmethod
    def _remade(ref: dict, p: dict) -> str:
        moved = tr(f", now for {permits.clock(p['at'])}", f", тепер на {permits.clock(p['at'])}") if "at" in p else ""
        return tr(f"scheduled message s{ref['msg']} edited{moved}", f"змінено відкладене повідомлення s{ref['msg']}{moved}")

    async def _cancel(self, ref: dict, peer, note: str = "", owner: bool = False) -> str:
        """It does not come back, and the entry of its scheduling has nothing more to undo."""
        words = tr(f"scheduled message s{ref['msg']} cancelled{note}", f"скасовано відкладене повідомлення s{ref['msg']}{note}")
        async with self.doubtful(ref["chat"], words):
            await self.put(ref, peer, None)
        await self.tell(ref["chat"], words, owner)
        await self.pool.execute("UPDATE audit SET undone_at = now(), undone_by = $2 WHERE id = $1 AND undone_at IS NULL", await self._entry(ref), "owner" if owner else "agent")
        return words

    async def _entry(self, ref: dict) -> int:
        """Of its scheduling, if an agent did that: 0 otherwise."""
        return await self.pool.fetchval(f"SELECT max(id) FROM audit WHERE account_id = $1 AND {ahead.ENTRY} AND ref = $2 AND was = 'null'",
                                        self.account_id, json.dumps(ref, sort_keys=True)) or 0

    async def _still_that(self, change_id: int, ref: dict, now: dict) -> None:
        """What the owner cancels he may have changed himself since, its words or its time. Both, or a time that has passed: that is
        another message, which has got the number of one that is sent."""
        left = json.loads(await self.pool.fetchval(f"SELECT became FROM audit WHERE account_id = $1 AND {ahead.ENTRY} AND ref = $2 ORDER BY id DESC LIMIT 1",
                                                   self.account_id, json.dumps(ref, sort_keys=True)))
        if _same(now, left):
            return
        if datetime.fromisoformat(left["at"]) <= datetime.now(timezone.utc):
            raise ValueError(f"#{change_id}: {GONE}")
        if now["at"] != left["at"] and (now["said"], now["file"]) != (left["said"], left.get("file")):
            raise ValueError(journal.changed_since(change_id))

    async def _new(self, peer, request, random_id: int, chat: int, same, text: str, *, said: str, needed: str = "self", owner: bool = False,
                   since: datetime | None = None, about: int | None = None, quote: str = "") -> dict:
        """same: whether a message is the one this request makes; since: it cannot be older; said: its words; quote: _quoted()."""
        async with self.doubtful(chat, text + quote):
            mid, waits = await self._made(peer, request, random_id, same, needed, since or datetime.now(timezone.utc))
        if not mid:   # made, and Telegram has not said which one it is
            await self.tell(chat, text + quote, owner)
            return {"text": text, "change": None, "msg_id": None}
        if waits:
            done = await self.record({"what": "scheduled", "chat": chat, "msg": mid}, None, _waiting(waits), f"{text} [s{mid}]{quote}", owner, about)
            return {"text": text, "change": done, "msg_id": None, "scheduled": mid}
        done = await self.record({"what": "message", "chat": chat, "msg": mid}, None, {"id": mid, "said": _sum(said)}, f"{text} [{mid}]{quote}", owner, about)
        return {"text": text, "change": done, "msg_id": mid}

    async def _made(self, peer, request, random_id: int, same, needed: str, since: datetime) -> tuple:
        """What _number() says of the new message. When something fails inside Telegram it may have been taken all the same: repeated under the same
        random number it is not made twice. What is done at once is repeated here, once, and what the owner has confirmed by answer()."""
        at = getattr(request, "schedule_date", None)
        first = None   # how the first time ended, when it may have been taken
        for last in (self.confirmed is not None, True):
            try:
                return _number(await self.write(request, needed, again=first is not None), random_id, at is not None)
            except errors.RandomIdDuplicateError:
                try:
                    if at and (waits := next((m for m in reversed(await self._queue(peer)) if m.date == at and same(m)), None)):
                        return waits.id, waits
                    async for m in self.client.iter_messages(peer, limit=20):
                        if (m.out or isinstance(peer, InputPeerSelf)) and m.date > since - timedelta(minutes=1) and same(m):
                            return m.id, None
                except LOST:
                    raise
                except Exception as e:  # noqa: BLE001 - it is there, that is what matters
                    log.warning("the number of a message: %r", e)
                return None, None
            except LOST:
                raise
            except Exception as e:  # noqa: BLE001
                if first is not None:   # why it is not repeated says nothing of the first time
                    raise first from e
                if last or not self.begun or not isinstance(e, BROKEN):
                    raise
                first = e

    async def _draft(self, b: dict) -> dict:
        replace, topic, to = bool(b.get("replace")), int(b.get("topic") or 0) or None, int(b.get("reply_to") or 0) or None
        # an empty one takes the draft away. In the input field nobody sees where words lead: an address is written out there
        text, found = markup.of(b, links=False) if str(b.get("text") or "").strip() or not replace else ("", [])
        peer = await open_peer(self.col, b["chat"])
        ref = {"what": "draft", "chat": self.col.peer_id(peer)} | ({"topic": topic} if topic else {})
        new, was = {"text": text, "reply_to": to} if text else None, await self.state(ref, peer)
        if found:
            whole = DraftMessage(text, datetime.now(timezone.utc), no_webpage=True, reply_to=_reply(topic, to), entities=_entities(found))
            new |= {**_marks(whole.entities), "raw": _kept(whole)}
        if was and not _same(was, new) and not replace:
            there = was["text"][:500] or tr("no words, a reply or a file", "без слів, відповідь або файл")
            raise PermissionError(tr(f'there is a draft already: "{there}". To write over it: replace=true, if the owner wants that',
                                     f'там уже є чернетка: "{there}". Замінити її - replace=true, якщо власник цього хоче'))
        if was and was.get("rich"):
            raise PermissionError(tr("there is a draft laid out as a page, and it could not be put back: only the owner changes it",
                                     "там чернетка, зверстана як сторінка, і повернути її не вийде: міняє її лише власник"))
        words = tr("a draft", "чернетка") if text else tr("the draft is taken away", "чернетку прибрано")
        return self._told(words, await self.change(ref, peer, new, words))

    async def _organize(self, b: dict) -> dict:
        peer, action = await open_peer(self.col, b["chat"]), b["action"]
        ref = {"what": "folder" if "folder" in action else "muted" if "mute" in action else "archived", "chat": self.col.peer_id(peer)}
        folder, hours = str(b.get("folder") or "").strip(), b.get("hours")
        if ref["what"] == "folder":
            if not folder:
                raise ValueError(tr("folder: its name is needed", "folder: потрібна назва теки"))
            ref["folder"] = folder
        if action == "mute" and hours is not None and not 0 < float(hours) <= 8760:
            raise ValueError(tr("hours: more than 0 and up to 8760, a year; without hours it is for good, and unmute brings the sound back",
                                "hours: більше 0 і до 8760, це рік; без hours - назавжди, а звук повертає unmute"))
        until = FOREVER if not hours else (datetime.now(timezone.utc) + timedelta(hours=float(hours))).replace(microsecond=0)
        to, words = {
            "archive": ({"archived": True}, tr("archived", "в архіві")), "unarchive": ({"archived": False}, tr("out of the archive", "повернуто з архіву")),
            "mute": ({"until": until.isoformat()}, tr("muted", "без звуку") + (tr(f" for {float(hours):g} h", f" на {float(hours):g} год") if hours else "")),
            "unmute": ({"until": "on"}, tr("sound is on", "зі звуком")),
            "add_to_folder": ({"in": True}, tr(f'added to the folder "{folder}"', f'додано в теку "{folder}"')),
            "remove_from_folder": ({"in": False}, tr(f'taken out of the folder "{folder}"', f'прибрано з теки "{folder}"'))}[action]
        return self._told(words, await self.change(ref, peer, to, words))

    @staticmethod
    def _told(words: str, change: int | None) -> dict:
        return {"text": words if change else tr(f"nothing to change, it is so already: {words}", f"змінювати нічого, вже так: {words}"), "change": change}

    async def _read(self, b: dict) -> dict:
        """Others see it, and it cannot be undone."""
        (peer, chat), topic = await self._direct(b["chat"]), int(b.get("topic") or 0)
        d = await self._dialog(peer)
        if topic:
            t = await self._topic(peer, topic)
            request, unread = messages.ReadDiscussionRequest(peer, topic, t.top_message), t.unread_count
        elif getattr(d.entity, "forum", False):
            raise ValueError(tr("it is a forum: say which topic", "це форум: вкажи тему (topic)"))
        elif isinstance(peer, InputPeerChannel):
            request, unread = channels.ReadHistoryRequest(InputChannel(peer.channel_id, peer.access_hash), d.dialog.top_message), d.unread_count
        else:
            request, unread = messages.ReadHistoryRequest(peer, d.dialog.top_message), d.unread_count
        words = tr(f"marked as read ({unread})", f"позначено прочитаним ({unread})")
        async with self.doubtful(chat, words):
            await self.write(request, "send")
        await self.tell(chat, words)
        return {"text": words, "change": None}

    async def _undo(self, b: dict) -> dict:
        return {"text": await self.undo(int(b["change"]), locked=True), "change": None}

    async def _hidden(self, ref: dict, about: int) -> bool:
        """Whether the entry is of a chat agents do not see. A note in Saved Messages is their own: they write there without seeing it."""
        seen, own = await self.col.sight(), self.me_id if ref["what"] == "message" else None
        return any((why := seen.why(c)) and not (c == own and why == NOT_CHOSEN) for c in {ref["chat"], about})

    async def undo(self, change_id: int, owner: bool = False, locked: bool = False) -> str:
        """Puts one change back; returns its text, empty when that was done before. An agent takes back only what an agent has done, and
        what others see only where it may write at once now."""
        if not locked:
            async with self.turn():
                return await self.undo(change_id, owner, locked=True)
        r = await self.pool.fetchrow("SELECT * FROM audit WHERE id = $1 AND kind = 'telegram' AND account_id = $2", change_id, self.account_id)
        ref = json.loads(r["ref"]) if r else {}
        # an entry the collector has not written says what the one who made it up wanted
        if r is None or not r["by_collector"] or not owner and (r["made_by"] != "agent" or await self._hidden(ref, r["chat_id"])):
            raise journal.missing(change_id)
        if r["undone_at"]:
            return ""
        if ref["chat"] == self.me_id:
            peer = InputPeerSelf()
        elif owner or ref["what"] not in SEEN:
            peer = await open_peer(self.col, ref["chat"], owner, closed=ref["what"] == "scheduled")   # it would be sent all the same
        else:
            peer, _ = await self._direct(ref["chat"])
        was, became, now = json.loads(r["was"]), json.loads(r["became"]), await self.state(ref, peer)
        # and not "so already": it may have been sent, and its number given to another one
        if ref["what"] == "scheduled" and (now is None or change_id < await self._entry(ref)):
            raise ValueError(f"#{change_id}: {GONE}")
        if ref["what"] == "scheduled" and was is None and owner:
            await self._still_that(change_id, ref, now)
            became = now
        if ref["what"] == "message" and now and (owner or "said" not in became):   # the owner knows what he has written in it since
            now, became = {"id": now["id"]}, {"id": became["id"]}
        if not _same(now, became) and not _same(now, was):
            raise ValueError(journal.changed_since(change_id))
        what = r["text"].split("\n")[0]   # without the words: _quoted()
        words = journal.undoing(change_id, what)
        self.owners = owner   # they may have turned writing off since: that is about agents
        try:
            if _same(now, was):   # by the owner himself, or a moment ago, when the answer did not come
                await self.follow(ref, peer)
            else:
                async with self.doubtful(ref["chat"], words):
                    await self.put(ref, peer, was)
        finally:
            self.owners = False
        if was is None and ref["what"] in ("message", "scheduled"):   # one that is gone does not come back
            await journal.told(self.pool, words, owner, account_id=self.account_id, chat_id=ref["chat"])
        else:
            await self.record(ref, now if ref["what"] == "scheduled" else became, was, words, owner)
        await self.pool.execute("UPDATE audit SET undone_at = now(), undone_by = $2 WHERE id = $1", change_id, "owner" if owner else "agent")
        return r["text"]

    # ---------- after the owner's yes ----------
    async def perform(self, r) -> str:
        """One confirmed request; returns what came of it."""
        p, note = confirm.read(r), tr(f"request r{r['id']}", f"запит r{r['id']}")
        if r["kind"] == "undo":
            if not await self.undo(int(p["change"]), owner=True):
                raise ValueError(tr("it was undone before", "це вже скасовано"))
            return ""
        async with self.turn():
            peer = await open_peer(self.col, p["chat_id"])
            chat = self.col.peer_id(peer)
            await permits.check(self.pool, "send")
            if (p["title"], p["which"], p["account"]) != (await self._title(chat), await confirm.which(self.pool, chat), await self._account()):
                raise ValueError(confirm.CHANGED)
            self.confirmed, self.again = r["id"], r["tried_at"] is not None
            try:
                if r["kind"] in ("send", "forward"):
                    return await self._send(r, p, peer, chat, note)
                if "later" in p:
                    return await self._later(r["kind"], p, peer, {"what": "scheduled", "chat": chat, "msg": p["later"]}, note)
                return await self._change(r["kind"], p, peer, {"chat": chat, "msg": int(p["msg_id"])}, note)
            finally:
                self.confirmed, self.again = None, False

    async def _as_shown(self, kind: str, p: dict, peer, msg_id: int):
        """The message a request is about, if it is still the one the owner has read."""
        m = await self._message(peer, msg_id, own=kind in ("edit", "delete"))
        if (p["said"], p["mark"]) != (line_of(m, self.me_id, confirm.quoted(kind)), mark_of(m)):
            raise ValueError(confirm.CHANGED)
        return m

    async def _send(self, r, p: dict, peer, chat: int, note: str) -> str:
        random_id, topic = _random(r["id"], r["at"]), p.get("topic")
        if topic and _line((await self._topic(peer, topic)).title) != _line(p["topic_title"]):
            raise ValueError(confirm.CHANGED)
        if r["kind"] == "send":
            if p.get("reply_to"):
                await self._as_shown("send", p, peer, p["reply_to"])
            said_there, found = markup.of(p)
            request, same, what = await self._saying(p, peer, said_there, found, reply_to=_reply(topic, p.get("reply_to")), random_id=random_id)
            words = f"{what}, {note}"
        else:
            source = await open_peer(self.col, p["from_chat"])
            origin = self.col.peer_id(source)
            if (p["from_title"], p["from_which"]) != (await self._title(origin), await confirm.which(self.pool, origin)):
                raise ValueError(confirm.CHANGED)
            m = await self._as_shown("forward", p, source, p["msg_id"])
            request = messages.ForwardMessagesRequest(source, [m.id], peer, random_id=[random_id])
            said_there, same, words = m.message, _copy_of(m), tr(f"a forwarded message, {note}", f"переслане повідомлення, {note}")
        done = await self._new(peer, request, random_id, chat, same, words, said=said_there, needed="send", owner=True, since=r["at"])
        how, number = self._went(done, chat, "at" in p)
        return how + number if "at" in p else number.strip()   # "done" alone an agent would take for "sent"

    async def _change(self, kind: str, p: dict, peer, ref: dict, note: str) -> str:
        """A program that was stopped in the middle may have done it: what is so already is not done again."""
        n = ref["msg"]
        if kind == "delete":
            gone, ref = await self.client.get_messages(peer, ids=n) is None, {"what": "message", **ref}
            if gone:
                await self.follow(ref, peer)
            else:
                await self._as_shown(kind, p, peer, n)
                await self.put(ref, peer, None)
            if gone and not self.again:
                return tr("it is not there any more", "його там уже немає")
            await journal.told(self.pool, f"Telegram, {await self.title(ref['chat'])}: " + tr(f"message {n} deleted, {note}", f"видалено повідомлення {n}, {note}"), owner=True)
            return ""
        if kind == "edit":
            ref, words = {"what": "text", **ref}, tr(f"message {n} edited, {note}", f"змінено повідомлення {n}, {note}")
        else:
            emoji = p["emoji"].replace("\ufe0f", "")
            ref, to, words = {"what": "reaction", **ref}, {"emoji": [emoji] if emoji else []}, tr(f"reaction to message {n}, {note}", f"реакція на повідомлення {n}, {note}")
        now = await self.state(ref, peer)
        if kind == "edit":
            to = _new_text(*markup.of(p), now)
        if not _same(now, to):
            await self._as_shown(kind, p, peer, n)
            await self.change(ref, peer, to, words, owner=True)
        elif self.again:   # done the first time, and what was before is not known any more
            await self.follow(ref, peer)
            await journal.told(self.pool, f"Telegram, {await self.title(ref['chat'])}: {words}", owner=True)
        return ""

    async def _later(self, kind: str, p: dict, peer, ref: dict, note: str) -> str:
        """The same of a scheduled message. One that is not there any more may have been sent, so that is never "done", nor the second time."""
        m, _ = await self._scheduled(peer, ref["msg"], edit=kind == "edit")
        now = _waiting(m)
        words, to = f"{self._remade(ref, p)}, {note}", _anew(p, now) if kind == "edit" else None
        if _same(now, to):
            if self.again:   # done the first time, and what was before is not known any more
                await self.tell(ref["chat"], words, owner=True)
            return ""
        if (p["said"], p["mark"]) != (line_of(m, self.me_id, confirm.quoted(kind), later=True), mark_of(m)):
            raise ValueError(confirm.CHANGED)
        if kind == "delete":
            await self._cancel(ref, peer, f", {note}", owner=True)
        else:
            await self.change(ref, peer, to, words, owner=True)
        return ""

    async def answer(self) -> bool:
        """What the owner has confirmed since the last look. False: something of it waits until Telegram can do it."""
        done = True
        for r in await self.pool.fetch(   # what cancels goes first: a message may be sent while another one fails again and again
                f"SELECT id, at, kind, payload, tried_at, decided_at < now() - make_interval(mins => $3) AND NOT {confirm.PATIENT} AS late FROM requests "
                f"WHERE account_id = $1 AND status = 'approved' AND kind = ANY($2::text[]) ORDER BY {confirm.PATIENT} DESC, id", self.account_id, list(CONFIRMED), LATE_MIN):
            status, result = "done", ""
            try:
                if r["late"]:
                    raise PermissionError(confirm.UNSURE if r["tried_at"] else tr("confirmed too long ago, so it was not done: ask again", "підтверджено надто давно, тому не виконано: попроси ще раз"))
                result = await self.perform(r)
            except LOST:
                raise
            except Exception as e:  # noqa: BLE001 - told to the agent and the owner
                # tried again: a message sent twice under one number is one message, and taking back many at once Telegram may put off
                if away(e) or isinstance(e, (NotYet, *UNKNOWN)) or r["kind"] == "undo" and isinstance(e, FLOOD):
                    log.warning("request %s: %r", r["id"], e)
                    if not isinstance(e, UNKNOWN):
                        return False
                    done = False
                    continue
                if not isinstance(e, (PermissionError, ValueError, errors.RPCError)):
                    log.exception("request %s", r["id"])
                status, result = "failed", said(e)
                if r["tried_at"]:   # this time it is refused, but what of the time before
                    log.warning("request %s, tried before: %s", r["id"], result)
                    result = confirm.UNSURE
            async with self.pool.acquire() as con, con.transaction():
                await con.execute("UPDATE requests SET status = $2, result = $3, done_at = now() WHERE id = $1 AND status = 'approved'", r["id"], status, result)
                await outgoing.drop(con, r["payload"])
        return done

    async def run(self) -> None:
        tidied = 0.0
        while True:
            pause = LOOK
            try:
                pause = LOOK if await self.answer() else AGAIN
                if time.monotonic() - tidied > 60:
                    await confirm.tidy(self.pool)
                    tidied = time.monotonic()
            except LOST:
                raise
            except Exception as e:  # noqa: BLE001 - the loop goes on
                if not away(e):
                    log.exception("requests")
                await asyncio.sleep(10)
            await asyncio.sleep(pause)

