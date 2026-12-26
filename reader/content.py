# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""What a message has besides its plain text: addresses under words and buttons, the quote of a reply, reactions, polls, to-do
lists, the blocks of a "rich" message. Made only of what came with the message: nothing here asks Telegram."""
import logging
import re
from collections.abc import Collection, Mapping

from telethon import utils
from telethon.helpers import add_surrogate
from telethon.tl.types import MessageEntityTextUrl, ReactionCustomEmoji, ReactionEmoji, ReactionPaid

from .lang import tr

log = logging.getLogger("content")
LINKS_MAX, LINKS_CHARS = 30, 4000   # of one message
OPTIONS_MAX = 12                    # of a poll or a to-do list, shown in its label
CUSTOM, STAR = "custom emoji", "star"   # reactions with no character of their own, as they are stored


# ---------- words and addresses ----------
def _plain(t, found: list) -> str:
    """RichText, or whatever has one in it, as plain text. Its addresses go to found with their words."""
    if t is None or isinstance(t, str):
        return t or ""
    if hasattr(t, "texts"):
        words = "".join(_plain(x, found) for x in t.texts)
    else:
        words = _plain(next((v for k in ("text", "alt", "source") if (v := getattr(t, k, None)) is not None), None), found)
    if url := getattr(t, "url", None) or getattr(getattr(t, "type", None), "url", None):
        found.append((url, words))
    return words


def _lines(b, found: list) -> list[str]:
    """One block, by what it has in it and not by its kind: there are forty of them, and Telegram makes new ones."""
    def get(name):
        return getattr(b, name, None)
    out = [_plain(get(k), found) for k in ("title", "author", "text", "source")]
    out += [" | ".join(_plain(c, found) for c in row.cells) for row in get("rows") or ()]
    out += _blocks([x for x in (get("cover"), get("channel")) if x is not None], found) + _blocks(get("blocks"), found)
    for n, item in enumerate(get("items") or (), get("start") or 1):
        lines = _blocks([item], found)
        if lines and type(b).__name__.endswith("List"):   # not a collage: its items are blocks as any other
            mark = f"{getattr(item, 'num', None) or getattr(item, 'value', None) or n}." if "Ordered" in type(b).__name__ else "-"
            box = ("[x] " if item.checked else "[ ] ") if getattr(item, "checkbox", None) else ""
            lines[0] = f"{mark} {box}{lines[0]}"
        out += lines
    out += _blocks(get("articles"), found)
    out.append(" | ".join(_plain(x, found) for x in get("buttons") or ()))
    out += [_plain(get("caption"), found), _plain(getattr(get("caption"), "credit", None), found)]
    if isinstance(get("url"), str):   # of a video, a picture, an article
        found.append((b.url, next(filter(None, out), "")))
    return [x for x in out if x.strip()]


def _blocks(blocks, found: list) -> list[str]:
    out = []
    for b in blocks or ():
        try:
            out += _lines(b, found)
        except Exception as e:  # noqa: BLE001 - a block of tomorrow costs its own words, not the message
            log.warning("a block of a message is skipped: %s: %s", type(b).__name__, type(e).__name__)
    return out


def _same(url: str, words: str) -> bool:
    url, words = (re.sub(r"^(https?://|mailto:|tel:)?(www\.)?", "", x, flags=re.I).rstrip("/").lower() for x in (url, words))
    return url == words


def text_links(msg) -> tuple[str, str]:
    """The text as Telegram has it, or that of the blocks when there is none, and the links: a line "<address> <words>" for each,
    the last one "+5" when five more were not kept."""
    text, found = msg.message or "", []
    coded = add_surrogate(text)   # offsets are counted in UTF-16
    for e in msg.entities or ():
        if isinstance(e, MessageEntityTextUrl):
            found.append((e.url, coded[e.offset:e.offset + e.length].encode("utf-16-le", "surrogatepass").decode("utf-16-le", "ignore")))
    if msg.rich_message is not None:
        lines = _blocks(msg.rich_message.blocks, found)
        if msg.rich_message.part:
            lines.append(tr("[this is not all of the message, the rest is in Telegram]", "[це не все повідомлення, решта - в Telegram]"))
        text = text or "\n".join(lines)
    for row in getattr(msg.reply_markup, "rows", None) or ():
        for b in row.buttons:
            _plain(b, found)
    links = dict.fromkeys(f"{'%20'.join(url.split())} {' '.join(words.split())[:200]}".strip() for url, words in found if not _same(url, words))
    kept, size = [], 0
    for line in links:
        if len(kept) < LINKS_MAX and size + len(line) < LINKS_CHARS:
            kept.append(line)
            size += len(line) + 1
    return text, "\n".join(kept + [f"+{len(links) - len(kept)}"] * (len(links) > len(kept)))


def quote(msg) -> str | None:
    """The words a reply is about, chosen by its author. Also of a reply to another chat, where reply_to is empty."""
    r = msg.reply_to
    return getattr(r, "quote_text", None) or "".join(_plain(x, []) for x in getattr(r, "quote_rich", None) or ()) or None


# ---------- labels of media ----------
def _said(t, most: int) -> str:
    """Somebody's words inside a label of ours: in quotes, which they cannot end."""
    s = " ".join(str(getattr(t, "text", t) or "").split()).replace('"', "'")
    return f'"{s[:most]}…"' if len(s) > most else f'"{s}"'


def _label(title: str, options: list[str], about: list[str]) -> str:
    more = tr(f" and {len(options) - OPTIONS_MAX} more", f" і ще {len(options) - OPTIONS_MAX}") if len(options) > OPTIONS_MAX else ""
    return "; ".join([f"{title} - {', '.join(options[:OPTIONS_MAX])}{more}", *filter(None, about)])


def poll_label(m, votes_too: bool = True) -> str:
    """votes_too: as it is now; else only what it asks, which stays the same whoever votes."""
    p, r = m.poll, m.results
    if not votes_too:
        return _label(tr(f"poll: {_said(p.question, 300)}", f"опитування: {_said(p.question, 300)}"), [_said(a.text, 100) for a in p.answers], [])
    votes = {v.option: v for v in r.results or ()}
    shown, options = any(v.voters is not None for v in votes.values()), []
    for a in p.answers:
        v = votes.get(a.option)
        marks = [tr("my vote", "мій голос")] * bool(v and v.chosen) + [tr("the right answer", "правильна відповідь")] * bool(v and v.correct)
        options.append(_said(a.text, 100) + (f" {v.voters}" if v and v.voters is not None else "") + (f" ({', '.join(marks)})" if marks else ""))
    hidden = ""
    if not shown and not p.closed and r.total_voters != 0:   # no zeros in place of what is not told
        hidden = tr("the results are hidden until it is closed", "результати приховані до закриття") if p.hide_results_until_close else \
            tr("the results are seen only by those who voted", "результати видно лише тим, хто проголосував")
    question = _said(p.question, 300)
    return _label(tr(f"poll: {question}", f"опитування: {question}"), options, [
        "" if r.total_voters is None else tr(f"{r.total_voters} voted", f"проголосували {r.total_voters}"), hidden,
        tr("closed", "закрите") if p.closed else ""])


def todo_label(m, me_id: int, names: Mapping[int, str], marks_too: bool = True) -> str:
    """marks_too: with what is done of it."""
    if not marks_too:
        return _label(tr(f"to-do list: {_said(m.todo.title, 300)}", f"список справ: {_said(m.todo.title, 300)}"), [_said(i.title, 100) for i in m.todo.list], [])
    done = {c.id: utils.get_peer_id(c.completed_by) for c in m.completions or ()}
    items = []
    for i in m.todo.list:
        who = done.get(i.id)
        by = "" if who is None else tr(" (me)", " (я)") if who == me_id else f" ({_said(names[who], 60)})" if who in names else ""
        items.append(_said(i.title, 100) + ("" if who is None else tr(f" done{by}", f" зроблено{by}")))
    title, n = _said(m.todo.title, 300), sum(i.id in done for i in m.todo.list)
    return _label(tr(f"to-do list: {title}", f"список справ: {title}"), items,
                  [tr(f"{n} of {len(items)} done", f"зроблено {n} з {len(items)}")])


# ---------- reactions ----------
def _emoji(reaction) -> str | None:
    if isinstance(reaction, ReactionEmoji):
        return reaction.emoticon
    return CUSTOM if isinstance(reaction, ReactionCustomEmoji) else STAR if isinstance(reaction, ReactionPaid) else None


def reactions(r, chat_id: int, me_id: int, names: Mapping[int, str], mine: Collection[str] = ()) -> list[dict] | None:
    """[{"emoji", "count", "mine": true, "by": [{"id", "name"}, ...]}, ...]; "mine" and "by" only when it is known. mine: the
    emoji known to be the owner's, for an update that is the same for everybody (min) and cannot say it."""
    out: dict[str, dict] = {}
    for c in r.results if r else ():
        if emoji := _emoji(c.reaction):
            one = out.setdefault(emoji, {"emoji": emoji, "count": 0})
            one["count"] += c.count
            if c.chosen_order is not None or r.min and emoji in mine:
                one["mine"] = True
    for p in (r.recent_reactions or ()) if r else ():
        who, one = utils.get_peer_id(p.peer_id), out.get(_emoji(p.reaction))
        if one is None:
            continue
        if p.my or who == me_id:
            one["mine"] = True
        elif who not in [x["id"] for x in one.get("by", ())]:
            one.setdefault("by", []).append({"id": who, "name": names.get(who)})
    for one in out.values():
        # two people in the chat: Telegram gives the numbers alone and leaves it to the program to see whose they are
        if chat_id > 0 and chat_id != me_id and not r.min and "by" not in one and one["count"] > one.get("mine", 0):
            one["by"] = [{"id": chat_id, "name": names.get(chat_id)}]
    return list(out.values()) or None
