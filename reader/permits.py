# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""What agents may do in Telegram itself: the level of writing and the chats where they write at once. Only the owner changes
either, in the panel or, in the light edition, in his terminal; an agent cannot even ask for it. Read from the database at the
moment of every act, never from memory: what he takes back is taken back at once."""
import re
import unicodedata

from . import schema
from .config import WRITES, cfg
from .lang import ALLOWING, tr

LEVELS = WRITES   # each may do what the one before it may
MESSAGE = 3000    # characters: the owner reads the whole of it before he confirms it
CAPTION = 1024    # as many Telegram takes under a file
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


async def direct(con, chat_id: int) -> bool:
    """Whether agents write there at once. A chat hidden since it was allowed is none of them. Closed and opened again, it is off the list
    (chats.reopen); chosen again, it is not."""
    return bool(await con.fetchval(f"SELECT 1 FROM direct_chats WHERE chat_id = $1 AND {schema.visible('chat_id')}", chat_id))


async def allow(con, chat_id: int, title: str, on: bool) -> bool:
    """Lets agents write there at once, or takes that back. False: it was so before."""
    if not on:
        return bool(await con.fetchval("DELETE FROM direct_chats WHERE chat_id = $1 RETURNING 1", chat_id))
    return bool(await con.fetchval("INSERT INTO direct_chats (chat_id, title) VALUES ($1, $2) ON CONFLICT DO NOTHING RETURNING 1", chat_id, title))
