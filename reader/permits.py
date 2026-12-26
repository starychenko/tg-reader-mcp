# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""What agents may do in Telegram itself: the level of writing and the chats where they write at once. Only the owner changes
either, in the panel or, in the light edition, in his terminal; an agent cannot even ask for it. Read from the database at the
moment of every act, never from memory: what he takes back is taken back at once."""
import contextlib
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import schema
from .config import WRITES, cfg
from .lang import ALLOWING, tr

LEVELS = WRITES   # each may do what the one before it may
MESSAGE = 3000    # characters: the owner reads the whole of it before he confirms it
CAPTION = 1024    # as many Telegram takes under a file
AHEAD_SEC, AHEAD_DAYS = 60, 365   # how far ahead a message is scheduled: at least, at most
FORMS = ("%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M", "%d.%m.%y %H:%M")   # of its time, as an agent gives it: the later ones are those of the answers in Ukrainian
NEAR_SEC = 15     # what comes nearer than ten seconds Telegram sends at once
ONLINE = datetime.fromtimestamp(0x7FFFFFFE, timezone.utc)   # in the place of a time: when the other side comes online. Only the owner sets it, in Telegram
# what is not drawn at all (Default_Ignorable_Code_Point of Unicode): words can be hidden in it from him who reads
UNSEEN = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufff8"
                    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff]")


class Denied(PermissionError, ValueError):
    """The owner does not let agents do that."""


async def level(con) -> str:
    """off: only reading. self: only what nobody else sees. send: also what others see, at once in the chats of direct(), and in any other
    each time once the owner has confirmed it."""
    value = await con.fetchval("SELECT value FROM owner_settings WHERE key = 'tg_writes'")
    return value if value in LEVELS else cfg.agent_writes


async def set_level(con, to: str) -> str:
    """Returns what it was."""
    if to not in LEVELS:
        raise ValueError(f"tg_writes: {', '.join(LEVELS)}")
    was = await level(con)
    await con.execute("INSERT INTO owner_settings (key, value) VALUES ('tg_writes', $1) ON CONFLICT (key) DO UPDATE "
                      "SET value = EXCLUDED.value, updated_at = now()", to)
    return was


def reaches(have: str, needed: str) -> bool:
    return LEVELS.index(have) >= LEVELS.index(needed)


async def check(con, needed: str) -> None:
    have = await level(con)
    if not reaches(have, needed):
        raise Denied(tr(f"writing in Telegram is off: the owner turns it on, {ALLOWING}", f"запис у Telegram вимкнено: вмикає його власник, {ALLOWING}")
                     if have == "off" else
                     tr(f"sending is off: the owner lets agents make only notes, drafts and order in the chats; he changes that {ALLOWING}",
                        f"відправку вимкнено: власник дозволив лише нотатки, чернетки й лад у чатах; змінює це він {ALLOWING}"))


async def check_chat(con, chat_id: int) -> None:
    if not await direct(con, chat_id):
        raise Denied(tr(f"the owner has not given his permission to write in this chat at once: he gives it {ALLOWING}",
                        f"власник не дав дозволу писати в цей чат одразу: дає він його {ALLOWING}"))


def seen(text: str) -> str:
    """Only what the reader sees. The joiner and the mark that make one emoji of several stay, each after an emoji."""
    out: list[str] = []
    for c in text.replace("\r\n", "\n"):
        if c in "\u200d\ufe0f" and out and (unicodedata.category(out[-1]) in ("So", "Sk") or c == "\u200d" and out[-1] == "\ufe0f"
                                         or c == "\ufe0f" and out[-1] in "0123456789#*"):
            out.append(c)
        elif not UNSEEN.match(c) and (c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cn", "Cs")):
            out.append(c)
    return "".join(out)


def plain(text) -> str:
    """Words of other people inside ours: seen, and in one line."""
    return " ".join(seen(str(text)).split())


def message(value) -> str:
    """The text as it will be sent: what the owner confirms is this very text."""
    text = seen(str(value or "")).strip()
    if not text:
        raise ValueError(tr("the text is empty", "текст порожній"))
    if len(text) > MESSAGE:
        raise ValueError(tr(f"the text is over {MESSAGE} characters", f"текст довший за {MESSAGE} символів"))
    return text


def caption(value) -> str:
    """The same under a file, which may go without a word."""
    text = seen(str(value or "")).strip()
    if len(text) > CAPTION:
        raise ValueError(tr(f"the text under a file is over {CAPTION} characters: send the rest as a message", f"текст під файлом довший за {CAPTION} символи: решту надішли повідомленням"))
    return text


def body(p: dict) -> str:
    """The words of what is sent: of a message or of a file (outgoing.py)."""
    return (caption if "sha256" in p else message)(p.get("text"))


# ---------- the time of a scheduled message ----------
def when(value: str) -> str:
    """As an agent gives it, one of FORMS in the owner's time zone; as it goes to the collector and into a request."""
    there = None
    for form in FORMS:
        with contextlib.suppress(ValueError):
            there = there or datetime.strptime(str(value).strip().replace("T", " "), form)
    if there is None:
        raise ValueError(tr(f"at: YYYY-MM-DD HH:MM is needed, {cfg.tz} time", f"at: потрібно РРРР-ММ-ДД ГГ:ХХ, час {cfg.tz}"))
    it = there.replace(tzinfo=ZoneInfo(cfg.tz))   # an hour that comes twice: the first of them
    if it.astimezone(timezone.utc).astimezone(it.tzinfo).replace(tzinfo=None) != there:
        raise ValueError(tr(f"at: there is no such time in {cfg.tz}, the clocks are put forward then", f"at: такого часу в {cfg.tz} немає, тоді переводять годинник"))
    if not timedelta(seconds=AHEAD_SEC) <= it - (now := datetime.now(timezone.utc)) <= timedelta(days=AHEAD_DAYS):
        here = clock(now.isoformat())   # a model may be wrong about today
        raise ValueError(tr(f"at: from a minute to {AHEAD_DAYS} days ahead, and now it is {here}", f"at: від хвилини до {AHEAD_DAYS} днів наперед, а зараз {here}"))
    return it.isoformat()


def _moment(at: str) -> datetime:
    it = datetime.fromisoformat(at)
    if it.tzinfo is None:
        raise ValueError(f"at: {at}")
    return it.astimezone(timezone.utc)


def still(at: str) -> datetime:
    """The same right before the request: the owner's yes may have come too late."""
    if _moment(at) - datetime.now(timezone.utc) < timedelta(seconds=NEAR_SEC):
        raise ValueError(tr("its time has passed, so it was not done", "його час уже минув, тому не зроблено"))
    return _moment(at)


def clock(at: str) -> str:
    """The same in words."""
    it = _moment(at)
    if it == ONLINE:
        return tr("when they come online", "коли адресат буде в мережі")
    return f"{it.astimezone(ZoneInfo(cfg.tz)):{tr('%Y-%m-%d', '%d.%m.%Y')} %H:%M} ({cfg.tz})"   # 03.02 is the 2nd of March to some


async def direct(con, chat_id: int) -> bool:
    """Whether agents write there at once. A chat hidden since it was allowed is none of them. Whatever the owner himself has hidden or shows
    again is off the list (chats.reopen, sight.py); one that has left a chosen folder in Telegram is on it again when it is back."""
    return bool(await con.fetchval(f"SELECT 1 FROM direct_chats WHERE chat_id = $1 AND {schema.visible('chat_id')}", chat_id))


async def allow(con, chat_id: int, title: str, on: bool) -> bool:
    """Lets agents write there at once, or takes that back. False: it was so before."""
    if not on:
        return bool(await con.fetchval("DELETE FROM direct_chats WHERE chat_id = $1 RETURNING 1", chat_id))
    return bool(await con.fetchval("INSERT INTO direct_chats (chat_id, title) VALUES ($1, $2) ON CONFLICT DO NOTHING RETURNING 1", chat_id, title))
