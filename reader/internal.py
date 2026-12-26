# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Internal API of the collector: live (no database) reads for the MCP container.

One per account, on the account's own port. Listens on the stack's internal network only, behind a shared token;
the caller also names the user and the account it means, so a wrong port cannot hand out another's chats.
Every call goes through the same ReadOnlyClient. Endpoints search, read and download; /act alone changes something, and only what
the owner allows (writes.py). Chats hidden from the agent are refused here too, whatever the MCP server asks for.
"""
import asyncio
import hmac
import logging
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote
from zoneinfo import ZoneInfo

from aiohttp import web
from telethon import errors, utils
from telethon.tl.functions import channels, contacts
from telethon.tl.functions.messages import SearchRequest
from telethon.tl.types import (
    ChannelForbidden, ChatForbidden, InputMessagesFilterDocument, InputMessagesFilterEmpty, InputMessagesFilterMusic, InputMessagesFilterPhotos,
    InputMessagesFilterRoundVoice, InputMessagesFilterUrl, InputMessagesFilterVideo, InputPeerChannel, InputPeerEmpty, InputPeerSelf, MessageEmpty, User,
)

from . import content, permits
from .collect import FLOOD, LOST, Collector, NotYet, away, chat_kind, flood_wait, for_agent, forward_name, media_info, person_name, reply_fields
from .config import cfg, internal_port
from .lang import tr
from .schema import visible
from .scope import NO_SEARCH
from .writes import Writer, line_of, mark_of, open_peer

log = logging.getLogger("internal")
MAX_LIMIT = 200
LOOK_THROUGH = 1000   # matches of one search in a topic: a page of a hundred takes a request
NAMES_TTL = 300       # seconds the names of the topics of a forum are kept
NEWEST = 300          # dialogs looked at for unread messages, three requests
IN_TURN = 20          # chosen chats searched for one question, one after another
LAST = 20             # posts of a chat found in Telegram that are counted, to tell a living one
LOOK_BACK = 50        # and what is looked at for them: people who come, pinned messages and the like are not posts
FOUND_TTL = 600       # seconds that is kept: the next query, in other words, finds much the same chats
# what a search can be narrowed to, and the kinds of chats, as chat_kind() calls them
MEDIA = {"photo": InputMessagesFilterPhotos, "video": InputMessagesFilterVideo, "file": InputMessagesFilterDocument, "link": InputMessagesFilterUrl,
         "voice": InputMessagesFilterRoundVoice, "music": InputMessagesFilterMusic}
KINDS = {None: {"channel", "group", "supergroup", "bot"}, "channel": {"channel"}, "group": {"group", "supergroup"}, "bot": {"bot"}, "person": {"user"}}


class Cannot(Exception):
    """Telegram does not do this, and why: in words for the agent, with the status to answer with."""


def msg_dict(m, chat_id: int | None = None, chat_title: str | None = None, me_id: int | None = None) -> dict:
    names = getattr(m.client, "seen", {})
    label, kind, size, _ = media_info(m, me_id or 0, names)
    text, links = content.text_links(m)
    if label is None and not text and getattr(m, "action", None) is not None:
        label = tr("an event of the chat", "подія чату")   # someone joined, a message was pinned: not an empty message
    reply_to, topic_id = reply_fields(m)
    chat = getattr(m, "chat", None)
    return {
        "chat_id": chat_id if chat_id is not None else m.chat_id,
        "chat": chat_title or person_name(chat) or "",
        "msg_id": m.id,
        "date": m.date.isoformat(),
        "sender": person_name(getattr(m, "sender", None)) or "",
        "sender_id": m.sender_id,
        "out": bool(m.out),
        "mentioned": bool(m.mentioned),
        "text": text,
        "media": label, "media_kind": kind, "media_size": size,
        "reply_to": reply_to, "topic_id": topic_id,
        "fwd_from": forward_name(m), "edited_at": m.edit_date.isoformat() if m.edit_date else None,
        "quote": content.quote(m), "links": links, "edit_hide": bool(m.edit_hide),
        "reactions": content.reactions(m.reactions, chat_id if chat_id is not None else m.chat_id, me_id or 0, names),
    }


def handle(entity) -> str | None:
    """The @name of a chat or a person, by which anybody opens it. One who has bought several has them in a list."""
    return getattr(entity, "username", None) or next((u.username for u in getattr(entity, "usernames", None) or () if u.active), None)


def marks_of(entity) -> list[str]:
    """What Telegram itself says of it."""
    return [name for name, field in (("verified", "verified"), ("scam", "scam"), ("fake", "fake"), ("app", "bot_has_main_app")) if getattr(entity, field, None)]


async def serve_internal(col: Collector, me_id: int, account_id: int, user_id: int, chosen: asyncio.Future | None = None,
                         writer: Writer | None = None) -> None:
    """chosen: gets the number of the port, any free one then (the light edition). writer: without it nothing can be changed here."""
    token = cfg.internal_token
    port = internal_port(account_id) if chosen is None else 0
    if not token:
        log.warning("INTERNAL_TOKEN is empty or still the one of .env.example: live access off")
        await asyncio.Event().wait()  # returning would end the collector (FIRST_COMPLETED)

    def id_of(peer) -> int:
        """The owner's own chat is InputPeerSelf, for which get_peer_id has no answer."""
        return me_id if isinstance(peer, InputPeerSelf) else utils.get_peer_id(peer)

    async def peer_for(chat):
        return await open_peer(col, chat)

    @web.middleware
    async def auth(request, handler):
        got = request.headers.get("X-Internal-Token", "").encode("utf-8", "surrogateescape")   # as aiohttp decoded it
        if not hmac.compare_digest(got, token.encode()):
            return web.json_response({"error": "unauthorized"}, status=401)
        h = request.headers
        if h.getall("X-User-Id", []) != [str(user_id)] or h.getall("X-Account-Id", []) != [str(account_id)]:
            return web.json_response({"error": tr("the account belongs to another user",
                                                  "акаунт не цього користувача")}, status=403)
        for_agent.set(True)
        try:
            before = await col.sight()
            answer = await handler(request)
            # Telegram may take a minute to answer, and a chat hidden meanwhile must not be in it
            if answer.status == 200 and request.path != "/act" and (await col.sight()).narrower(before):
                return web.json_response({"error": tr("the owner has just closed a chat to the agent, repeat the request",
                                                      "власник щойно закрив чат для агента, повтори запит")}, status=409)
            return answer
        except PermissionError as e:   # one of them is a ValueError too: permits.Denied
            return web.json_response({"error": str(e)}, status=403)
        except NotYet as e:
            return web.json_response({"error": str(e)}, status=400)
        except (ValueError, TypeError, KeyError) as e:
            return web.json_response({"error": f"{type(e).__name__}: {e}"}, status=400)
        except FLOOD as e:   # 502, as any trouble of the account: another one of the user is tried then (scope._first)
            log.warning("internal %s: flood wait %s s", request.path, e.seconds)
            return web.json_response({"error": flood_wait(e) + tr(", repeat the request then", ", повтори запит після цього")}, status=502)
        except Exception as e:  # noqa: BLE001
            log.exception("internal %s", request.path)
            return web.json_response({"error": type(e).__name__}, status=502)

    def dates(b: dict) -> tuple[datetime | None, datetime | None]:
        """since (inclusive) and until (exclusive), ISO strings from the MCP side."""
        return tuple(datetime.fromisoformat(b[k]) if b.get(k) else None for k in ("since", "until"))

    async def collect(it, since, chat_id=None, limit: int = MAX_LIMIT, seen=None, until=None) -> list[dict]:
        """Newest first; stops at the first message older than since, or when there are limit of them: the MCP offers the
        next page only after a full one, so what is left out here must not make a page shorter. until: when there is nothing before
        it, a search without words gives what came after."""
        out = []
        async for m in it:
            if since and m.date < since:
                break
            if seen and not seen.sees(m.chat_id) or until and m.date >= until:
                continue
            out.append(msg_dict(m, chat_id, me_id=me_id))
            if len(out) == limit:
                break
        return out

    names: dict[int, tuple[float, dict[int, str]]] = {}   # a forum -> when it was asked, its topics

    async def topics_of(peer, chat_id: int) -> dict[int, str]:
        """No topics: the chat is not a forum, a forum has at least General."""
        found = []
        if isinstance(peer, InputPeerChannel):
            try:
                found, _ = await col.forum_topics(peer)
            except errors.ChannelForumMissingError:
                pass
        names[chat_id] = time.monotonic(), {t.id: t.title for t in found}
        return names[chat_id][1]

    async def with_topics(msgs: list[dict]) -> list[dict]:
        """The names of the topics, for forums that are not saved: of a saved one the MCP server has them. A request for a
        forum, not for a message, and for a few forums of a search everywhere."""
        for chat_id in list(dict.fromkeys(m["chat_id"] for m in msgs if m["topic_id"] and m["chat_id"] not in col.peers))[:5]:
            try:
                if chat_id not in names or time.monotonic() - names[chat_id][0] > NAMES_TTL:
                    await topics_of(await peer_for(chat_id), chat_id)
            except LOST:
                raise
            except Exception as e:  # noqa: BLE001 - the number of the topic is there all the same
                log.warning("names of topics: %r", e)
                continue
            for m in msgs:
                if m["chat_id"] == chat_id:
                    m["topic"] = names[chat_id][1].get(m["topic_id"])
        return msgs

    async def found_in(topic: int, peer, q: str, kind, before: int, until: datetime | None):
        """What iter_messages() would give, which forgets the words when it is told of a topic."""
        if until and not q:   # without words Telegram does not look at the date; iter_messages() does the same for a whole chat
            before = 0
            async for m in col.client.iter_messages(peer, 1, offset_date=until):
                before = m.id + 1
            if not before:
                return
            until = None
        while True:
            r = await col.client(SearchRequest(peer, q, kind, None, until, before, 0, 100, 0, 0, 0, top_msg_id=topic))
            people = {utils.get_peer_id(e): e for e in [*r.users, *r.chats]}
            page = [m for m in r.messages if not isinstance(m, MessageEmpty) and (not before or m.id < before)]
            for m in page:
                m._finish_init(col.client, people, peer)
                yield m
            if not page:
                return
            before, until = page[-1].id, None

    async def search_topic(topic: int, chat_id: int, limit: int, since, found) -> dict:
        """Only what is in the topic: with the matches in General Telegram may give those of other topics. They may be all
        there is on many pages, so it stops after some and says where (stopped_at)."""
        msgs, looked = [], 0
        async for m in found:
            if since and m.date < since:
                break
            if (reply_fields(m)[1] or 1) == topic:
                msgs.append(msg_dict(m, chat_id, me_id=me_id))
            looked += 1
            if len(msgs) == limit:
                break
            if looked == LOOK_THROUGH:
                return {"messages": msgs, "stopped_at": m.id}
        return {"messages": msgs}

    async def search_chosen(limit: int, since, until, **what) -> dict:
        """In the chosen chats alone, those with the latest messages first: a search everywhere would ask for the others too. left: how
        many were not looked in."""
        chats = [r["id"] for r in await col.pool.fetch(f"SELECT id FROM dialogs WHERE {visible('id')} ORDER BY last_date DESC NULLS LAST, id")]
        msgs, left = [], len(chats[IN_TURN:])
        for chat_id in chats[:IN_TURN]:
            try:
                msgs += await collect(col.client.iter_messages(await peer_for(chat_id), limit=limit, offset_date=until, **what), since, chat_id, until=until)
            except Exception as e:  # noqa: BLE001 - one chat does not cost the answer
                if isinstance(e, (*LOST, *FLOOD, NotYet)) or away(e):
                    raise
                log.warning("search in a chosen chat: %r", e)
                left += 1
        msgs.sort(key=lambda m: m["date"], reverse=True)
        return {"messages": msgs[:limit], "left": left}

    async def topics(request):
        b = await request.json()
        peer = await peer_for(b["chat"])
        return web.json_response({"topics": list((await topics_of(peer, id_of(peer))).items())})

    async def search(request):
        b = await request.json()
        limit = min(int(b.get("limit", 30)), MAX_LIMIT)
        q, kind = str(b["query"]), MEDIA[b["media"]]() if b.get("media") else InputMessagesFilterEmpty()
        since, until = dates(b)
        if b.get("chat") is not None:
            peer = await peer_for(b["chat"])
            chat_id = id_of(peer)
            if topic := int(b.get("topic") or 0):
                before = int(b.get("before_msg_id") or 0)
                res = await search_topic(topic, chat_id, limit, since, found_in(topic, peer, q, kind, before, None if before else until))
                await with_topics(res["messages"])
                return web.json_response(res)
            kw = {"offset_id": int(b["before_msg_id"])} if b.get("before_msg_id") else {"offset_date": until}
            msgs = await collect(col.client.iter_messages(peer, search=q, filter=kind, limit=limit, **kw), since, chat_id, until=kw.get("offset_date"))
        else:
            await col.dialog()
            if (seen := await col.sight()).chosen is not None:
                res = await search_chosen(limit, since, until, search=q, filter=kind)
                return web.json_response(res | {"messages": await with_topics(res["messages"])})
            # no limit for Telethon; without wait_time=0 it would then pause for a second before every request
            found = col.client.iter_messages(None, search=q, filter=kind, limit=None, offset_date=until, wait_time=0)
            msgs = await collect(found, since, limit=limit, seen=seen)
        return web.json_response({"messages": await with_topics(msgs)})

    async def history(request):
        b = await request.json()
        limit = min(int(b.get("limit", 50)), MAX_LIMIT)
        peer = await peer_for(b["chat"])
        chat_id = id_of(peer)
        since, until = dates(b)
        kw = {"limit": limit, "reply_to": int(b.get("topic") or 0) or None}
        if b.get("before_msg_id"):
            kw["offset_id"] = int(b["before_msg_id"])
        elif until:
            kw["offset_date"] = until
        msgs = await collect(col.client.iter_messages(peer, **kw), since, chat_id)
        return web.json_response({"messages": await with_topics(msgs)})

    slots = asyncio.Semaphore(4)   # chats read at the same time

    # ---------- all of Telegram ----------
    lately: dict[int, tuple[float, dict]] = {}   # a chat that was found -> when its posts were looked at, what they tell

    async def posts_of(e) -> dict:
        """What tells a living chat from an empty or a false one. looked: so many of the last messages, and no post among them."""
        i = utils.get_peer_id(e)
        if i in lately and time.monotonic() - lately[i][0] < FOUND_TTL:
            return lately[i][1]
        try:
            async with slots:
                await col.client.pace()   # up to twenty histories for one question, and the collector needs them too
                seen = [m async for m in col.client.iter_messages(e, limit=LOOK_BACK)]
        except LOST:
            raise
        except Exception as x:  # noqa: BLE001 - one closed to outsiders does not cost the answer
            log.info("found chat: %r", x)
            return {"unseen": flood_wait(x) if isinstance(x, FLOOD) else True}
        posts = [m for m in seen if m.action is None][:LAST]
        ago = datetime.now(timezone.utc) - timedelta(days=7)
        week = sum(m.date > ago for m in posts)
        for old in [c for c, (at, _) in lately.items() if time.monotonic() - at >= FOUND_TTL]:
            del lately[old]
        lately[i] = time.monotonic(), {"last": posts[0].date.isoformat() if posts else None, "week": week,
                                       "more": week == LAST or bool(posts) and len(seen) == LOOK_BACK and seen[-1].date > ago,   # what was looked at ends within the week
                                       "text": next((m.message for m in posts if m.message), "")[:300], "looked": LOOK_BACK if len(seen) == LOOK_BACK and not posts else None}
        return lately[i][1]

    async def told_of(e, mine: bool) -> dict:
        """A chat that was found. Its posts are looked at, nothing is joined."""
        res = {"id": utils.get_peer_id(e), "title": person_name(e) or "", "username": handle(e), "kind": chat_kind(e), "marks": marks_of(e), "mine": mine,
               "members": getattr(e, "participants_count", None) or getattr(e, "bot_active_users", None)}
        return res if isinstance(e, User) else res | await posts_of(e)

    async def all_told(entities, mine=frozenset()) -> list[dict]:
        return await asyncio.gather(*(told_of(e, (i := utils.get_peer_id(e)) in mine or i in col.all_peers) for e in entities))

    async def chats_found(q: str, limit: int, kind: str | None) -> dict:
        r = await col.client(contacts.SearchRequest(q, 50, broadcasts=kind == "channel" or None, bots=kind == "bot" or None))
        have, mine, seen = {utils.get_peer_id(e): e for e in (*r.users, *r.chats)}, {utils.get_peer_id(p) for p in r.my_results}, await col.sight()
        # those of the owner come last: he knows them
        order = dict.fromkeys([*(utils.get_peer_id(p) for p in r.results), *mine])
        found = [have[i] for i in order if i in have and seen.sees(i) and chat_kind(have[i]) in KINDS[kind]]
        return {"chats": await all_told(found[:limit], mine), "more": len(found[limit:])}

    async def chats_like(chat, limit: int, _kind) -> dict:
        """What Telegram offers under a channel: those with the same readers."""
        channel = await col.client.get_entity(await peer_for(chat))
        if chat_kind(channel) != "channel":
            raise Cannot(tr("similar ones are only for a channel, not for a group, a bot or a person", "схожі є лише для каналу, не для групи, бота чи людини"), 400)
        r = await col.client(channels.GetChannelRecommendationsRequest(channel=utils.get_input_channel(channel)))
        seen = await col.sight()
        found = [c for c in r.chats if seen.sees(utils.get_peer_id(c))]
        # without Premium Telegram names a few and says how many there are
        return {"chats": await all_told(found[:limit]), "more": len(found[limit:]), "unnamed": max(getattr(r, "count", 0) - len(r.chats), 0)}

    async def posts_found(q: str, limit: int, _kind) -> dict:
        """Telegram gives a few such searches a day free of charge and takes stars for the rest: those are not made."""
        # it may begin with a digit, but not be a number; not \w, which has no marks of Hindi, Thai or a decomposed "й"
        tag = q[1:] if q.startswith("#") and ("_" + q[1:]).isidentifier() and not q[1:].isdigit() and len(q) > 1 else None
        if not tag:
            free = await col.client(channels.CheckSearchPostsFloodRequest(query=q))
            if not free.remains and not free.query_is_free:
                when = f"{datetime.fromtimestamp(free.wait_till, ZoneInfo(cfg.tz)):%Y-%m-%d %H:%M}" if free.wait_till else "?"
                raise Cannot(tr(f"the free searches in posts are used up ({free.total_daily} a day), the next one: {when}. A paid one is not made. Search for "
                                "chats by name, or for a #hashtag", f"безкоштовні пошуки в дописах вичерпано ({free.total_daily} на добу), наступний: {when}. "
                                "Платного пошуку тут немає. Шукай чати за назвою або за #хештегом"), 402)
        r = await col.client(channels.SearchPostsRequest(0, InputPeerEmpty(), 0, limit, hashtag=tag, query=None if tag else q))
        people, seen, out = {utils.get_peer_id(e): e for e in (*r.users, *r.chats)}, await col.sight(), []
        for m in r.messages:
            if isinstance(m, MessageEmpty) or not seen.sees(m.chat_id):
                continue
            m._finish_init(col.client, people, None)
            chat = people.get(m.chat_id)
            out.append(msg_dict(m, me_id=me_id) | {"username": handle(chat), "marks": marks_of(chat), "views": m.views})
        return {"messages": out, "left": getattr(getattr(r, "search_flood", None), "remains", None), "more": len(r.messages) >= limit or getattr(r, "count", 0) > len(r.messages)}

    async def public(request):
        """What there is in all of Telegram, the owner's chats or not."""
        b = await request.json()
        find = {"chats": chats_found, "similar": chats_like, "posts": posts_found}[b["what"]]
        if (await col.sight()).chosen is not None:
            raise PermissionError(NO_SEARCH)
        await col.dialog()   # as in search(): among what is found there may be a chat closed under its old number
        try:
            return web.json_response(await find(b["query"], min(int(b.get("limit", 10)), 50), b.get("kind")))
        except Cannot as e:
            text, status = e.args
        except (errors.QueryTooShortError, errors.SearchQueryEmptyError):
            text, status = tr("the query is too short for Telegram", "запит закороткий для Telegram"), 400
        except errors.PremiumAccountRequiredError:
            text, status = tr("Telegram searches in posts of all channels only for an account with Premium. Search for chats by name, or for a #hashtag",
                              "у дописах усіх каналів Telegram шукає лише для акаунта з Premium. Шукай чати за назвою або за #хештегом"), 402
        return web.json_response({"error": text}, status=status)

    # ---------- unread ----------

    def quiet(settings) -> bool:
        """Muted. A chat without a setting of its own goes by the one of its kind, which is not among the requests allowed: not muted."""
        until = getattr(settings, "mute_until", None)
        return bool(until and until > datetime.now(timezone.utc))

    async def latest() -> tuple[list, datetime | None]:
        """The dialogs with the latest messages, and of the older ones those that had something unread when the collector
        read the whole list. The date: chats silent since then may be missing."""
        found = [d async for d in col.client.iter_dialogs(limit=NEWEST)]
        if len(found) < NEWEST:
            return found, None
        since = min((d.date for d in found if d.date and not d.pinned), default=datetime.now(timezone.utc))
        older = [r["id"] for r in await col.pool.fetch("SELECT id FROM dialogs WHERE unread > 0 AND kind <> 'other' AND NOT id = ANY($1::bigint[])",
                                                       [d.id for d in found])]
        seen = await col.sight()
        older = [c for c in older if seen.sees(c)]
        known = await col.dialogs_of([p for c in older if (p := col.all_peers.get(c)) is not None])
        return found + known, None if col.dialogs_at > since and len(known) == len(older) else since

    def brief(d) -> dict:
        return {"chat_id": d.id, "title": person_name(d.entity) or "", "kind": chat_kind(d.entity), "unread": d.unread_count,
                "mentions": d.unread_mentions_count}

    def counted(dialogs: list) -> dict:
        return {"chats": len(dialogs), "messages": sum(d.unread_count for d in dialogs), "first": [brief(d) for d in dialogs[:10]]}

    async def last_unread(peer, chat_id: int, unread: int, read_to: int, limit: int, topic: int | None = None) -> dict:
        """The last ones, oldest on top. earlier: how many came before them; none when all since the last one read is here,
        though Telegram may count more, what was deleted for one."""
        limit = min(limit, unread)
        msgs = await collect(col.client.iter_messages(peer, limit=limit, min_id=read_to, reply_to=topic), None, chat_id)
        return {"messages": msgs[::-1], "earlier": max(unread - sum(not m["out"] for m in msgs), 0) if len(msgs) == limit else 0}

    async def unread_of(d, limit: int, most: int, muted: bool) -> dict:
        """A forum by its topics, as many of them as `most`: Telegram counts what is unread in each apart."""
        res = brief(d)
        try:
            async with slots:
                topics, every = await col.forum_topics(d.input_entity, 2) if getattr(d.entity, "forum", False) else ([], True)
                new = [t for t in topics if t.unread_count]
                if not new:
                    return res | await last_unread(d.input_entity, d.id, d.unread_count, d.dialog.read_inbox_max_id, limit)
                new.sort(key=lambda t: -t.top_message)
                shown = [t for t in new if muted or not quiet(t.notify_settings)][:most]
                each = max(limit // max(len(shown), 1), min(limit, 3))
                res["topics"] = [{"id": t.id, "title": t.title, "unread": t.unread_count, **await last_unread(
                    d.input_entity, d.id, t.unread_count, t.read_inbox_max_id, each, t.id)} for t in shown]
                res["rest"] = [(t.id, t.title, t.unread_count) for t in new if t not in shown]
                if not every and (left := d.unread_count - sum(t.unread_count for t in new)) > 0:
                    res["older"] = left
                return res
        except LOST:
            raise
        except Exception as e:  # noqa: BLE001 - one chat does not cost the answer
            log.warning("unread: %r", e)
            return brief(d) | {"error": f"Telegram {flood_wait(e)}" if isinstance(e, FLOOD) else type(e).__name__}

    async def unread(request):
        """What the owner has not read. Looking changes nothing: a request that marks as read is not among those allowed."""
        b = await request.json()
        chats, limit, muted = min(int(b.get("chats", 10)), 30), min(int(b.get("limit", 10)), 50), bool(b.get("include_muted"))
        one = b.get("chat")
        if one is not None:
            found, since, muted = await col.dialogs_of([await peer_for(one)], alone=True), None, True
            if not found:
                raise ValueError(tr("Telegram tells nothing of this chat now", "Telegram зараз нічого не каже про цей чат"))
        else:
            await col.dialog()
            found, since = await latest()
        seen = await col.sight()
        found = [d for d in found if seen.sees(d.id) and not isinstance(d.entity, (ChannelForbidden, ChatForbidden))
                 and not getattr(d.entity, "left", False) and not getattr(d.entity, "migrated_to", None)]
        if one is not None and not found:
            raise ValueError(tr("the account is not in this chat any more, so nothing in it is unread",
                                "акаунта вже немає в цьому чаті, тож непрочитаного в ньому не буває"))

        def order(d) -> tuple[int, float]:
            kind = chat_kind(d.entity)
            rank = {"user": 0, "bot": 1, "channel": 4}.get(kind, 3 if not d.unread_mentions_count else 2)
            return rank, -d.date.timestamp() if d.date else 0
        new = sorted((d for d in found if d.unread_count), key=order)
        aside = {d.id for d in new if not muted and (d.archived or quiet(d.dialog.notify_settings))}
        loud = [d for d in new if d.id not in aside]
        return web.json_response({
            "chats": await asyncio.gather(*(unread_of(d, limit, 3 if one is None else 8, muted) for d in loud[:chats])),
            "rest": counted(loud[chats:]),
            # a mention of the owner is told of in a muted chat too
            "muted": counted(sorted((d for d in new if d.id in aside), key=lambda d: not d.unread_mentions_count)),
            "marked": [brief(d) for d in found if d.dialog.unread_mark and not d.unread_count],
            "since": since.isoformat() if since else None})

    async def media(request):
        b = await request.json()
        peer = await peer_for(b["chat"])
        msg = await col.client.get_messages(peer, ids=int(b["msg_id"]))
        if msg is None or msg.media is None:
            return web.json_response({"error": tr("no attachment", "немає вкладення")}, status=404)
        label, kind, size, ext = media_info(msg)
        if kind is None:
            return web.json_response({"error": tr(f"an attachment without a file: {label}",
                                                  f"вкладення без файлу: {label}")}, status=404)
        if kind in ("video", "other"):
            return web.json_response({"error": tr(f"{label}: videos and stickers are not downloaded",
                                                  f"{label}: відео і стікери не завантажую")}, status=415)
        if size and size > cfg.media_max_mb * 1024 * 1024:
            return web.json_response({"error": tr(f"the file is {size // 1048576} MB, over the limit of {cfg.media_max_mb} MB",
                                                  f"файл {size // 1048576} МБ, більше ліміту {cfg.media_max_mb} МБ")},
                                     status=413)
        data = await col.client.download_media(msg, file=bytes)
        if data is None:
            return web.json_response({"error": tr("the file could not be downloaded", "файл не завантажився")}, status=502)
        if len(data) > cfg.media_max_mb * 1024 * 1024:   # the size was unknown before the download
            return web.json_response({"error": tr(f"the file is over the limit of {cfg.media_max_mb} MB",
                                                  f"файл більше ліміту {cfg.media_max_mb} МБ")}, status=413)
        return web.Response(body=data, headers={
            "X-Chat-Id": str(id_of(peer)),
            "X-Mime": (msg.file.mime_type if msg.file else "") or "application/octet-stream",
            "X-Name": quote(msg.file.name if msg.file and msg.file.name else f"{msg.id}{ext or ''}")})

    async def message(request):
        """said: the message in a line of so many characters, for the owner to confirm something about it; mark: to know it again."""
        b = await request.json()
        peer = await peer_for(b["chat"])
        msg = await col.client.get_messages(peer, ids=int(b["msg_id"]))
        if msg is None or getattr(msg, "action", None) is not None:
            return web.json_response({"error": tr("there is no such message", "такого повідомлення немає")}, status=404)
        said = {"said": line_of(msg, me_id, int(b["quote"])), "mark": mark_of(msg)} if b.get("quote") else {}
        return web.json_response({"message": (await with_topics([msg_dict(msg, id_of(peer), me_id=me_id)]))[0], **said})

    async def scheduled(request):
        """What waits for its time in a chat, the owner's own too, the first to go on top. said, mark: as in message(). own: an agent has
        scheduled it itself and nobody has touched it since. repeats: once sent, it waits again."""
        b = await request.json()
        peer = await peer_for(b["chat"])
        await permits.check(col.pool, "send")
        return web.json_response({"messages": await with_topics([
            {**msg_dict(m, id_of(peer), me_id=me_id), "own": own, "repeats": bool(m.schedule_repeat_period)}
            | ({"said": line_of(m, me_id, int(b["quote"]), later=True), "mark": mark_of(m)} if b.get("quote") else {})
            for m, own in await writer.queue(peer)])})

    async def act(request):
        try:
            return web.json_response(await writer.act(await request.json()))
        except (ValueError, PermissionError) as e:   # in words already
            return web.json_response({"error": str(e)}, status=403 if isinstance(e, PermissionError) else 400)

    app = web.Application(middlewares=[auth], client_max_size=64 * 1024)
    app.add_routes([web.post("/search", search), web.post("/public", public), web.post("/history", history), web.post("/media", media),
                    web.post("/message", message), web.post("/topics", topics), web.post("/unread", unread),
                    *([web.post("/act", act), web.post("/scheduled", scheduled)] if writer else [])])
    runner = web.AppRunner(app, access_log=None, shutdown_timeout=0.3)   # taken twice, and 0 is no limit: a held read does not hold the next connection
    await runner.setup()
    try:
        await web.TCPSite(runner, cfg.internal_bind, port).start()  # internal network only
        port = runner.addresses[0][1]
        log.info("internal API on :%s", port)
        if chosen is not None:
            chosen.set_result(port)
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
