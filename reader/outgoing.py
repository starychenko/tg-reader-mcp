# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Files agents send. The bytes wait in the table outgoing, from the call of a tool until they have gone to Telegram; a request names
them by their hash, so the owner agrees to these very bytes and to no others. What they are is told by the bytes, never by the name an
agent gives, and is looked at twice: when they come, for the owner to read, and before they go, for what he has read to be true."""
import asyncio
import hashlib
import os
import re
from mimetypes import MimeTypes
from pathlib import Path

from . import docs, permits
from .lang import tr

MOST = 10 * 2 ** 20               # bytes, as in the table: past it Telegram wants another way of sending
ROWS, TOGETHER = 20, 50 * 2 ** 20   # held at once
SPARE_MIN = 2                     # a file no request names is somebody's who is about to ask
KEEP_MIN = 60                     # and after so long nobody's
NAME = 100
HEAD = 300                        # characters of a text shown to the owner
FILE = {"sha256": str, "file_name": str, "size": int, "mime": str, "picture": bool, "looks": str, "head": str}   # in what is asked for: all or none
NAMED = "EXISTS (SELECT 1 FROM requests WHERE status IN ('waiting', 'approved') AND strpos(payload, sha256) > 0)"

# by the first bytes. "": none of these
STARTS = ((b"PK\x03\x04", "zip"), (b"PK\x05\x06", "zip"), (b"%PDF-", "pdf"), (b"\xff\xd8\xff", "jpeg"), (b"\x89PNG\r\n\x1a\n", "png"), (b"GIF87a", "gif"),
          (b"GIF89a", "gif"), (b"OggS", "ogg"), (b"ID3", "mp3"))
LOOKS = {"zip": tr("a ZIP archive or a file of Office", "архів ZIP або файл Office"), "pdf": "PDF", "jpeg": "JPEG", "png": "PNG", "gif": "GIF", "webp": "WEBP",
         "ogg": "OGG", "mp3": "MP3", "mp4": "MP4", "text": tr("plain text", "звичайний текст"), "": tr("of an unknown type", "невідомий тип")}
SAID = {ext: looks for looks, exts in {
    "zip": "zip docx docm xlsx xlsm pptx pptm odt ods odp epub", "pdf": "pdf", "jpeg": "jpg jpeg", "png": "png", "gif": "gif", "webp": "webp", "ogg": "ogg oga opus",
    "mp3": "mp3", "mp4": "mp4 m4a m4v mov", "text": "txt csv tsv md json xml html htm log sql yaml yml"}.items() for ext in exts.split()}
PICTURES = ("jpeg", "png")
STILL = (b"heic", b"heix", b"mif1", b"msf1", b"avif")   # photos in the wrapping of a video: of an unknown type, as their names are
CONTROL = re.compile("[\x00-\x08\x0e-\x1a\x1c-\x1f]")   # not in a text. Without \x1b: logs are coloured with it
TYPES = MimeTypes()   # the table of Python alone: that of the system is another one on every computer
for mime, exts in {   # and what only a new Python knows, or none: the type is not to depend on it
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx", "application/vnd.ms-word.document.macroEnabled.12": "docm",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx", "application/vnd.ms-excel.sheet.macroEnabled.12": "xlsm",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx", "application/vnd.ms-powerpoint.presentation.macroEnabled.12": "pptm",
        "application/vnd.oasis.opendocument.text": "odt", "application/vnd.oasis.opendocument.spreadsheet": "ods", "application/vnd.oasis.opendocument.presentation": "odp",
        "application/epub+zip": "epub", "application/rtf": "rtf", "application/vnd.rar": "rar", "application/x-7z-compressed": "7z", "application/yaml": "yaml yml",
        "image/webp": "webp", "audio/ogg": "ogg oga", "audio/mp4": "m4a", "video/x-m4v": "m4v"}.items():
    for ext in exts.split():
        TYPES.add_type(mime, f".{ext}")
one = asyncio.Lock()  # what is held is counted by one call at a time


class Full(ValueError):
    pass


# ---------- what it is ----------
def called(name) -> str:
    """The name the other side will see."""
    name = permits.plain(name)
    if not 1 <= len(name) <= NAME or re.search(r"[/\\]", name) or not name.strip(". "):
        raise ValueError(tr(f"the name of a file: up to {NAME} characters, without / and \\", f"назва файлу: до {NAME} символів, без / і \\"))
    return name


def look(data: bytes) -> dict:
    """{"looks": one of LOOKS, "head": the beginning of a text}."""
    looks = next((looks for start, looks in STARTS if data.startswith(start)), "")
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        looks = "webp"
    elif data[4:8] == b"ftyp" and data[8:12] not in STILL:
        looks = "mp4"
    elif len(data) > 1 and data[0] == 0xff and data[1] in (0xfb, 0xfa, 0xf3, 0xf2, 0xe3, 0xe2):   # without a tag in front
        looks = "mp3"
    if looks or CONTROL.search(text := docs.decode(data)):
        return {"looks": looks, "head": ""}
    return {"looks": "text", "head": permits.plain(text[:10 * HEAD])[:HEAD]}


def weight(n: int) -> str:
    if n < 2 ** 20:
        return tr(f"{n} bytes", f"{n} байт") if n < 2 ** 10 else tr(f"{n // 2 ** 10} KB", f"{n // 2 ** 10} КБ")
    return f"{n / 2 ** 20:.1f}".removesuffix(".0") + tr(" MB", " МБ")


def about(name: str, held: dict, picture: bool) -> dict:
    """FILE, of what keep() or known() gave."""
    mime, packed = TYPES.guess_type(name)
    p = {**held, "file_name": called(name), "mime": mime if mime and not packed else "application/octet-stream", "picture": picture}
    if picture and p["looks"] not in PICTURES:
        raise ValueError(tr("picture: only JPEG and PNG are sent as a picture, send this one as a file", "picture: зображенням надсилається лише JPEG або PNG, надішли як файл"))
    return p


def fits(p: dict) -> None:
    """ValueError: a request of somebody who has taken over the server of the tools, and not one of ours."""
    if not re.fullmatch(r"[0-9a-f]{64}", p["sha256"]) or not 1 <= p["size"] <= MOST or p["file_name"] != called(p["file_name"]) or p["looks"] not in LOOKS or \
            not re.fullmatch(r"[\w.+-]+/[\w.+-]+", p["mime"], re.ASCII) or len(p["head"]) > HEAD or p["picture"] and p["looks"] not in PICTURES:
        raise ValueError


def said(name: str) -> str | None:
    """One of LOOKS, by the name alone."""
    return SAID.get(name.rpartition(".")[2].lower()) if "." in name else None


def unlike(p: dict) -> str:
    """Said when the bytes are not what the name says; one that says nothing of itself is unlike everything but a text, which is shown."""
    named = said(p["file_name"])
    if p["looks"] == named or named is None and p["looks"] in ("", "text"):
        return ""
    return tr(f"Attention, by its contents it is {LOOKS[p['looks']]}", f"Увага, за вмістом це {LOOKS[p['looks']]}")


# ---------- the table ----------
async def keep(con, data: bytes) -> dict:
    """Holds the bytes; Full: too much is held already."""
    if not data:
        raise ValueError(tr("the file is empty", "файл порожній"))
    if len(data) > MOST:
        raise ValueError(tr(f"the file is over {weight(MOST)}", f"файл більший за {weight(MOST)}"))
    held = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data), **await asyncio.to_thread(look, data)}

    async def room() -> bool:
        r = await con.fetchrow("SELECT count(*) AS n, coalesce(sum(size), 0) AS size FROM outgoing WHERE sha256 <> $1", held["sha256"])
        return r["n"] < ROWS and r["size"] + len(data) <= TOGETHER
    async with one:
        if not await room():
            await con.execute(f"DELETE FROM outgoing WHERE at < now() - make_interval(mins => $1) AND NOT {NAMED}", SPARE_MIN)
            if not await room():
                raise Full(tr(f"too many files wait to be sent: {ROWS} files and {weight(TOGETHER)} are the most. Try in a few minutes, or ask the owner to answer the requests",
                              f"забагато файлів чекають відправки: найбільше {ROWS} файлів і {weight(TOGETHER)}. Спробуй за кілька хвилин або попроси власника відповісти на запити"))
        await con.execute("INSERT INTO outgoing (sha256, size, looks, head, data) VALUES ($1, $2, $3, $4, $5) ON CONFLICT (sha256) DO UPDATE SET at = now()",
                          held["sha256"], held["size"], held["looks"], held["head"], data)
    return held


async def known(con, sha256: str) -> dict:
    """What is held under this hash, and it stays for another hour. In the transaction of a new request it cannot go before that one is there."""
    r = await con.fetchrow("UPDATE outgoing SET at = now() WHERE sha256 = $1 RETURNING sha256, size, looks, head", sha256)
    if r is None:
        raise ValueError(tr("there is no such file here any more: give it once more", "такого файлу тут уже немає: передай його ще раз"))
    return dict(r)


def whole(data: bytes | None, p: dict) -> bytes:
    """The bytes, if they are those of p and it tells the truth about them."""
    if data is None or hashlib.sha256(data).hexdigest() != p["sha256"] or {"size": len(data), **look(data)} != {k: p[k] for k in ("size", "looks", "head")}:
        raise ValueError(tr("the file is not here any more, or it is another one: ask once more", "файлу тут уже немає або він інший: попроси ще раз"))
    return data


def replaced(p: dict) -> bool:
    """In the light edition the owner looks at the file where it lies: whether anything else lies there by now, a link to another file or
    one that cannot be read too. Taken away it misleads nobody."""
    from .lite import home
    try:
        data, path = home.outgoing(Path(p["path"]).name, MOST)
    except ValueError:
        return os.path.lexists(p["path"])
    return path != p["path"] or hashlib.sha256(data).hexdigest() != p["sha256"]


async def take(con, p: dict) -> bytes:
    data = await con.fetchval("SELECT data FROM outgoing WHERE sha256 = $1", p["sha256"])
    return await asyncio.to_thread(whole, data, p)


async def drop(con, payload: str) -> None:
    """The file of a request that is over, unless another one names it. Inside a transaction: a request being made of that file now
    (known) is waited for, and then seen."""
    await con.execute("SELECT sha256 FROM outgoing WHERE strpos($1, sha256) > 0 FOR UPDATE", payload)
    await con.execute(f"DELETE FROM outgoing WHERE strpos($1, sha256) > 0 AND NOT {NAMED}", payload)


async def tidy(con) -> None:
    """What was sent at once, and what nobody has asked to send."""
    await con.execute(f"DELETE FROM outgoing WHERE at < now() - make_interval(mins => $1) AND NOT {NAMED}", KEEP_MIN)
