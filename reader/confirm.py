# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""What an agent asks and only the owner may allow. A request is what will be done, payload; the owner reads it in words made of that
very payload, words(), and answers in the panel, by a button of the bot or, in the light edition, in his client or terminal. No text
of a message, a file or the agent is ever an answer.

What is only a change in the database is done by whoever took the owner's yes, in the same transaction. What is to be done in Telegram
becomes "approved" here, and the collector does it, after a look at whether the chat and the message are still what he was shown."""
import asyncio
import json
import time

from . import chats, journal, markup, outgoing, settings
from .config import cfg
from .lang import tr
from .permits import body, clock, message, plain

WAITING = 10          # at once: a looping agent cannot bury the owner in questions
HOURS = 24            # to answer: a yes to something forgotten is no yes
STUCK_MIN = 15        # confirmed and not done for so long: there is nobody to do it
KEEP_DAYS = 90        # as the journal
TEXT = 3500           # characters: a message of the bot holds it whole
WAIT_SEC = 40.0       # a tool waits for the answer: clients give up on a tool after a minute
OPEN = f"status = 'waiting' AND at > now() - interval '{HOURS} hours'"
QUOTED = {"forward": 2000}   # characters of the message a request is about: others will read a forwarded one
BROKEN = tr("the request is broken, it cannot be done", "запит зіпсований, виконати його не можна")
WRONG = (KeyError, TypeError, AttributeError, ValueError, OverflowError, RecursionError)   # what a payload that is none of ours brings about
UNSURE = tr("Telegram broke off in the middle, and whether it was done is not known: look in the chat first, then ask again",
            "Telegram обірвав відповідь посередині, і чи зроблено, невідомо: спершу подивись у чаті, потім проси ще раз")
# what cancels a scheduled message, an undo() or what an agent has asked for: it waits for a connection as long as it takes
PATIENT = "(kind = 'undo' AND payload LIKE '%\"scheduled\": true%' OR kind = 'delete' AND payload LIKE '%\"later\": %')"
CHANGED = tr("it is not what the owner was shown any more: ask once more", "це вже не те, що показали власнику: попроси ще раз")


def quoted(kind: str) -> int:
    return QUOTED.get(kind, 300)


# ---------- what a request is made of ----------
CHAT = {"chat_id": int, "title": str, "which": str, "account": str}
SHOWN = {"said": str, "mark": str}   # the message it is about, writes.py
ONE = {"msg_id": int, **SHOWN}
EITHER = {"msg_id": int, "later": int}   # one of them. later: the number among those that wait for their time, which has its own numbers
# all that is needed, and what may be there. Nothing else: what is not in the words must not be in the act either
PARTS: dict[str, tuple[dict, dict]] = {
    "send": ({**CHAT, "text": str}, {"markdown": bool, "reply_to": int, "said": str, "mark": str, "topic": int, "topic_title": str, **outgoing.FILE, "path": str, "at": str}),
    "edit": ({**CHAT, **SHOWN}, {**EITHER, "text": str, "markdown": bool, "at": str}), "delete": ({**CHAT, **SHOWN}, EITHER), "react": ({**CHAT, **ONE, "emoji": str}, {}),
    "forward": ({**CHAT, **ONE, "from_chat": int, "from_title": str, "from_which": str}, {}),
    "purge": ({**CHAT, "n": int}, {}), "setting": ({"set": dict, "account": str}, {}), "undo": ({"change": int, "text": str}, {"scheduled": bool})}


def _fits(kind: str, p: dict) -> None:
    needed, more = PARTS[kind]
    if type(p) is not dict or not needed.keys() <= p.keys() <= needed.keys() | more.keys():
        raise ValueError
    for key, v in p.items():
        if type(v) is not (needed | more)[key] or type(v) is int and abs(v) >= 2 ** 63:
            raise TypeError
    if ("topic" in p) != ("topic_title" in p) or kind == "send" and len({"reply_to", "said", "mark"} & p.keys()) not in (0, 3):
        raise ValueError
    if kind in ("edit", "delete") and len(EITHER.keys() & p.keys()) != 1 or \
            kind == "edit" and not ({"text", "at"} & p.keys() if "later" in p else "text" in p and "at" not in p):   # a time only what waits for it has
        raise ValueError
    if there := outgoing.FILE.keys() & p.keys():
        if len(there) < len(outgoing.FILE):
            raise ValueError
        outgoing.fits(p)
    if "path" in p and not (there and cfg.lite):   # there is no such folder on a server
        raise ValueError


async def which(con, chat_id: int) -> str:
    """What tells the chat from the others that are called the same, and anybody may call himself as he likes. Empty: it is the only one."""
    there = {r["id"]: r for r in await con.fetch("SELECT id, title, kind, username FROM dialogs")}
    if (it := there.get(chat_id)) is None:
        return ""
    if (called := plain(it["title"]).casefold()) and sum(plain(r["title"]).casefold() == called for r in there.values()) < 2:
        return ""
    kind = {"user": tr("a person", "особистий чат"), "bot": tr("a bot", "бот"), "group": tr("a group", "група"), "supergroup": tr("a group", "група"),
            "channel": tr("a channel", "канал")}.get(it["kind"], it["kind"])
    return ", ".join(x for x in (kind, f"@{it['username']}" if it["username"] else "", f"id {chat_id}") if x)


async def account(con, account_id: int) -> str:
    """What the owner calls it; empty when he has one."""
    return "" if cfg.lite else await con.fetchval(
        "SELECT title FROM core.account_titles t WHERE id = $1 AND EXISTS (SELECT 1 FROM core.account_titles o "
        "WHERE o.user_id = t.user_id AND o.enabled AND o.id <> t.id)", account_id) or ""


# ---------- in words ----------
def name(of) -> str:
    """As somebody has called himself, a chat or a topic, and nothing more: quotation marks of its own would end it for the reader."""
    return '"' + (plain(of).replace('"', "'") or "?") + '"'


def _named(title: str, which_one: str) -> str:
    return name(title) + (f" ({plain(which_one)})" if which_one else "")


def _of(title: str) -> str:
    return tr(f" (account {name(title)})", f" (акаунт {name(title)})") if title else ""


def _chat(p: dict) -> str:
    return _named(p["title"], p["which"]) + _of(p["account"])


def _marked(p: dict) -> str:
    """The text is shown as the agent has written it: these say whether its marks are characters or formatting."""
    return tr(" (with formatting)", " (з форматуванням)") if p.get("markdown") else ""


def _links(p: dict) -> str:
    """Where the words of the text lead. Above it, for a long text not to push them out of sight, and the address first: a client that
    draws the marks would show the words alone."""
    text, found = markup.of(p)
    there = [f"\n{url} <- {name(markup.words(text, start, n))}" for kind, start, n, url in found if kind == "link"]
    there += [f"\n{x}" for x in markup.broken(p) if x not in {url for kind, _, _, url in found if kind == "link"}]
    return tr(f"\nLinks: {len(there)}", f"\nПосилань: {len(there)}") + "".join(there) if there else ""


def _file(p: dict) -> str:
    """What goes with the words, told by its bytes and not by its name alone. path: where the owner can open it, in the light edition."""
    what, about = tr("Picture", "Зображення") if p["picture"] else tr("File", "Файл"), f"{name(p['file_name'])}, {outgoing.weight(p['size'])}, {p['mime']}"
    lines = [f"{what}: {about}", tr(f"From: {plain(p['path'])}", f"Звідки: {plain(p['path'])}") if p.get("path") else ""]
    if outgoing.unlike(p):
        looks = outgoing.LOOKS[p["looks"]]
        lines.append(tr(f"Attention, by its contents it is {looks}", f"Увага, за вмістом це {looks}"))
    if p["looks"] == "text":
        lines.append(tr(f"It begins: {name(p['head'])}", f"Початок: {name(p['head'])}"))
    return "".join(f"\n{line}" for line in lines if line)


def _send(p: dict) -> str:
    about = tr(f"Write to {_chat(p)}", f"Написати в {_chat(p)}")
    if "at" in p:
        about += tr(f" on {clock(p['at'])}", f" {clock(p['at'])}")
    if p.get("topic"):
        about += tr(f", topic {name(p['topic_title'])}", f", тема {name(p['topic_title'])}")
    about += _marked(p) + (_file(p) if "sha256" in p else "") + _links(p)
    if p.get("reply_to"):
        about += tr(f"\nin reply to {plain(p['said'])}", f"\nу відповідь на {plain(p['said'])}")
    return f"{about}\n\n{body(p)}".rstrip()


def _edit(p: dict) -> str:
    about = tr(f"Edit in {_chat(p)} message {plain(p['said'])}", f"Змінити в {_chat(p)} повідомлення {plain(p['said'])}") if "msg_id" in p else \
        tr(f"Edit in {_chat(p)} the scheduled message {plain(p['said'])}", f"Змінити в {_chat(p)} відкладене повідомлення {plain(p['said'])}")
    if "at" in p:
        about += tr(f"\nNew time: {clock(p['at'])}", f"\nНовий час: {clock(p['at'])}")
    if "text" in p:
        text, marked = message(p["text"]), _marked(p)
        about += _links(p) + tr(f"\n\nNew text{marked}:\n{text}", f"\n\nНовий текст{marked}:\n{text}")
    return about


def _delete(p: dict) -> str:
    if "later" in p:
        return tr(f"Cancel in {_chat(p)} the scheduled message {plain(p['said'])}", f"Скасувати в {_chat(p)} відкладене повідомлення {plain(p['said'])}")
    return tr(f"Delete for everybody in {_chat(p)} message {plain(p['said'])}", f"Видалити у всіх у {_chat(p)} повідомлення {plain(p['said'])}")


def _react(p: dict) -> str:
    said, emoji = plain(p["said"]), plain(p["emoji"])
    return tr(f"React with {emoji} in {_chat(p)} to message {said}", f"Поставити {emoji} у {_chat(p)} на повідомлення {said}") if emoji else \
        tr(f"Take the reaction away in {_chat(p)} from message {said}", f"Прибрати реакцію в {_chat(p)} з повідомлення {said}")


def _forward(p: dict) -> str:
    source = _named(p["from_title"], p["from_which"])
    return tr(f"Forward to {_chat(p)} from {source} message {plain(p['said'])}", f"Переслати в {_chat(p)} з {source} повідомлення {plain(p['said'])}")


def _purge_words(p: dict) -> str:
    return tr(f"Delete what is saved of the chat {_chat(p)}: messages {int(p['n'])}, and their files",
              f"Видалити збережене з чату {_chat(p)}: повідомлень {int(p['n'])}, разом з файлами")


def _settings_words(p: dict) -> str:
    lines = []
    for key, v in p["set"].items():
        s = settings.SETTINGS[key]
        # some are the owner's for all his accounts, whichever one the agent has named
        of = "" if not p["account"] else tr(" (for all accounts)", " (для всіх акаунтів)") if key in settings.USER_KEYS else _of(p["account"])
        lines.append(f"{s.label}{of}: {plain(settings.written(s, v['now']))} -> {plain(settings.written(s, v['then']))}"
                     + (tr(" (what is older is deleted)", " (давніше буде видалено)") if s.shrink else ""))
    return tr("Settings", "Налаштування") + ":\n" + "\n".join(lines)


def _undo(p: dict) -> str:
    return tr(f"Undo the change #{int(p['change'])}: {p['text']}", f"Скасувати зміну #{int(p['change'])}: {p['text']}")


WORDS = {"send": _send, "edit": _edit, "delete": _delete, "react": _react, "forward": _forward, "purge": _purge_words, "setting": _settings_words, "undo": _undo}


def words(kind: str, payload: dict) -> str:
    """What will be done. Nobody can write one thing here and have another done: there is nothing but the payload to make it of."""
    try:
        _fits(kind, payload)
        return WORDS[kind](payload)
    except WRONG:
        raise ValueError(BROKEN) from None


def read(r) -> dict:
    """The payload of a row, as it was asked: a row may be of somebody who has taken over the server of the tools."""
    try:
        payload = json.loads(r["payload"])
    except WRONG:
        raise ValueError(BROKEN) from None
    words(r["kind"], payload)
    return payload


def text(r) -> str:
    """The words of a row, to be shown."""
    try:
        return words(r["kind"], read(r))
    except ValueError:
        return BROKEN


# ---------- a request ----------
async def ask(con, kind: str, payload: dict, *, account_id: int, chat_id: int | None = None) -> int:
    """The request's number; the same thing asked again while the first one waits is the same request."""
    if chat_id is not None:
        payload = payload | {"which": await which(con, chat_id)} | ({"from_which": await which(con, payload["from_chat"])} if "from_chat" in payload else {})
    if len(words(kind, payload)) > TEXT:
        raise ValueError(tr(f"too long to be confirmed: over {TEXT} characters", f"задовге для підтвердження: понад {TEXT} символів"))
    if cfg.lite:   # nobody else does it there while the program is not signed in; on a server the notifier does
        await tidy(con)
    if "sha256" in payload:
        await outgoing.known(con, payload["sha256"])
    asked = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    same = "SELECT id FROM requests WHERE account_id = $1 AND kind = $2 AND payload = $3 AND status = 'waiting'"
    if n := await con.fetchval(same, account_id, kind, asked):
        return n
    if await con.fetchval(f"SELECT count(*) FROM requests WHERE {OPEN}") >= WAITING:
        raise ValueError(tr(f"{WAITING} requests are waiting for the owner already: ask them to answer those first",
                         f"власник ще не відповів на {WAITING} запитів: попроси спершу відповісти на них"))
    n = await con.fetchval("INSERT INTO requests (account_id, kind, payload, chat_id, from_chat) VALUES ($1, $2, $3, $4, $5) "
                           "ON CONFLICT DO NOTHING RETURNING id", account_id, kind, asked, chat_id, payload.get("from_chat"))
    return n or await con.fetchval(same, account_id, kind, asked)   # two calls at once


async def undo(con, r, by: str) -> None:
    """The owner takes back what was done in Telegram, r: the entry of the journal. The collector has the session, so it is a request which
    this very click has confirmed. What is still to be sent must not go because there was no connection for a while."""
    more = {"scheduled": True} if json.loads(r["ref"])["what"] == "scheduled" and r["was"] == "null" else {}
    payload = json.dumps({"change": r["id"], "text": r["text"], **more}, ensure_ascii=False)
    if not await con.fetchval("SELECT 1 FROM requests WHERE account_id = $1 AND kind = 'undo' AND payload = $2 AND status = 'approved'", r["account_id"], payload):
        await con.execute("INSERT INTO requests (account_id, kind, payload, chat_id, status, decided_at, decided_by) VALUES ($1, 'undo', $2, $3, 'approved', now(), $4)",
                          r["account_id"], payload, r["chat_id"], by)


async def tidy(con) -> None:
    """Questions nobody answered in time, what nobody could do, and what is old. Of the user, whichever account."""
    await con.execute("UPDATE requests SET status = 'expired', decided_at = now() WHERE status = 'waiting' AND at <= now() - make_interval(hours => $1)", HOURS)
    await con.execute("UPDATE requests SET status = 'failed', result = CASE WHEN tried_at IS NULL THEN $2 ELSE $3 END, done_at = now() "
                      f"WHERE status = 'approved' AND decided_at < now() - make_interval(mins => $1) AND NOT {PATIENT}", STUCK_MIN, tr("there was no connection to Telegram, so it was not done: ask again", "не було звʼязку з Telegram, тому не виконано: попроси ще раз"), UNSURE)
    await con.execute("DELETE FROM requests WHERE at < now() - make_interval(days => $1)", KEEP_DAYS)
    await outgoing.tidy(con)


async def _settings(con, r, payload: dict) -> None:
    now = {k: v["now"] for k, v in payload["set"].items()}
    new = await settings.changed(con, {k: v["then"] for k, v in payload["set"].items()})
    if {k: v[0] for k, v in new.items()} != now:   # he said yes to "365 -> 200"
        raise ValueError(tr("the setting has changed since it was asked for", "налаштування відтоді змінилось"))
    for key, (was, then) in new.items():
        await journal.change_setting(con, key, was, then, tr(f" (request #{r['id']})", f" (запит #{r['id']})"), account_id=r["account_id"], owner=True)


async def _purge(con, r, payload: dict) -> None:
    chat = payload["chat_id"]
    if (await con.fetchval("SELECT title FROM dialogs WHERE id = $1", chat), await which(con, chat)) != (payload["title"], payload["which"]) or \
            await con.fetchval("SELECT count(*) FROM messages WHERE chat_id = $1", chat) > payload["n"]:
        raise ValueError(CHANGED)
    await chats.forget(con, chat)
    await journal.told(con, f"{text(r)} ({tr('request', 'запит')} #{r['id']})", owner=True)


HERE = {"setting": _settings, "purge": _purge}   # done at once, in the database


async def decide(con, request_id: int, yes: bool, by: str) -> str:
    """The owner's answer, inside the caller's transaction, on a connection of the request's account; returns the status it has now.
    An answer given before stays."""
    r = await con.fetchrow("SELECT id, account_id, kind, payload, status, at <= now() - make_interval(hours => $2) AS late FROM requests "
                           "WHERE id = $1 FOR UPDATE", request_id, HOURS)
    if r is None:
        raise ValueError(tr(f"there is no request #{request_id}", f"запиту #{request_id} немає"))
    if r["status"] != "waiting":
        return r["status"]
    status, result = "expired" if r["late"] else "approved" if yes else "declined", ""
    if status == "approved":
        try:
            payload = read(r)
            if payload["account"] != await account(con, r["account_id"]) or "path" in payload and outgoing.replaced(payload):
                raise ValueError(CHANGED)
            if r["kind"] in HERE:
                async with con.transaction():
                    await HERE[r["kind"]](con, r, payload)
                status = "done"
        except ValueError as e:
            status, result = "failed", str(e)
        except WRONG:
            status, result = "failed", BROKEN
    await con.execute("UPDATE requests SET status = $2, result = $3, decided_at = now(), decided_by = $4, "
                      "done_at = CASE WHEN $2 IN ('done', 'failed') THEN now() END WHERE id = $1", request_id, status, result, by)
    if status != "approved":
        await outgoing.drop(con, r["payload"])
    return status


def shown(status: str, late: bool, result: str) -> str:
    """The status in words, for the agent."""
    if status == "waiting":
        return tr("its time is up, nobody answered", "строк минув, відповіді не було") if late else tr("waiting for the owner", "чекає власника")
    return {"approved": tr("confirmed, being done", "підтверджено, виконується"), "declined": tr("declined by the owner", "відхилено власником"),
            "expired": tr("its time is up, nobody answered", "строк минув, відповіді не було"), "done": tr("done", "виконано"),
            "failed": tr("failed", "не вдалося")}[status] + (f": {result}" if result else "")


async def outcome(pool, request_id: int, seconds: float | None = None) -> tuple[str, str]:
    """The status and the same in words, once the owner has answered or the time to wait is over."""
    until = time.monotonic() + (WAIT_SEC if seconds is None else seconds)
    while True:
        r = await pool.fetchrow(f"SELECT status, result, NOT ({OPEN}) AS late FROM requests WHERE id = $1", request_id)
        if r is None:   # what was saved of the chat has been deleted meanwhile, and this with it
            return "expired", tr("the request is no more", "запиту вже немає")
        late = r["status"] == "waiting" and r["late"]
        if r["status"] not in ("waiting", "approved") or late or time.monotonic() >= until:
            return "expired" if late else r["status"], shown(r["status"], r["late"], r["result"])
        await asyncio.sleep(1)
