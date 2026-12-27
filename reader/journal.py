# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The journal of changes: what was changed, how it was before and how it became, so that it can be put back.

Each kind of thing knows how to read its state and how to put a state back. A state is what JSON can hold, None: there is no
such thing. Of a change that touched a part, only that part is kept and compared: what somebody else changed in the rest since
stays. Whatever takes con works inside the caller's transaction, with the tables of the account where the thing is the account's."""
import json
import re

import asyncpg

from . import chats, groups, schema, settings
from .lang import tr
from .permits import plain

TEXT = 9999   # characters: whole, to undo it by hand too; what the bot sends is cut there


async def _rule(con, ref: str) -> dict | None:
    r = await con.fetchrow("SELECT mode, note FROM chat_rules WHERE chat_id = $1 FOR UPDATE", int(ref))
    return dict(r) if r else None


async def _put_rule(con, ref: str, to: dict | None) -> None:
    if to is None:
        await con.execute("DELETE FROM chat_rules WHERE chat_id = $1", int(ref))
    else:
        await con.execute("INSERT INTO chat_rules (chat_id, mode, note) VALUES ($1, $2, $3) ON CONFLICT (chat_id) DO UPDATE "
                          "SET mode = EXCLUDED.mode, note = EXCLUDED.note, created_at = now()", int(ref), to["mode"], to["note"])
    await con.execute("SELECT request_rules_refresh()")


async def _person(con, ref: str) -> dict | None:
    r = await con.fetchrow("SELECT person_id, username, name, role, team, alert, note FROM directory WHERE id = $1 FOR UPDATE", int(ref))
    inside = await con.fetch("SELECT group_id FROM people_group_members WHERE directory_id = $1 ORDER BY group_id", int(ref))
    return dict(r) | {"groups": [g["group_id"] for g in inside]} if r else None


async def _put_person(con, ref: str, to: dict | None) -> None:
    if to is None:
        await con.execute("DELETE FROM directory WHERE id = $1", int(ref))
        return
    await con.execute(
        "INSERT INTO directory (id, person_id, username, name, role, team, alert, note) VALUES ($1, $2, $3, $4, $5, $6, $7, $8) "
        "ON CONFLICT (id) DO UPDATE SET person_id = EXCLUDED.person_id, username = EXCLUDED.username, name = EXCLUDED.name, "
        "role = EXCLUDED.role, team = EXCLUDED.team, alert = EXCLUDED.alert, note = EXCLUDED.note, updated_at = now()",
        int(ref), *(to[k] for k in ("person_id", "username", "name", "role", "team", "alert", "note")))
    await groups.locked(con)
    await groups.put(con, int(ref), to["groups"])


async def _groups(con, ref: str) -> dict:
    """Of several groups at once: a merge changes two. id -> its name and people, None: there is no such group."""
    out: dict[str, dict | None] = {}
    have = {gid: name for gid, name in (await groups.locked(con)).values()}
    for gid in json.loads(ref):
        inside = await con.fetch("SELECT directory_id FROM people_group_members WHERE group_id = $1 ORDER BY directory_id", gid)
        out[str(gid)] = {"name": have[gid], "people": [r["directory_id"] for r in inside]} if gid in have else None
    return out


async def _put_groups(con, ref: str, to: dict) -> None:
    del ref
    for gid, group in to.items():
        if group is None:
            await groups.delete(con, int(gid))
            continue
        await con.execute("INSERT INTO people_groups (id, name, key) VALUES ($1, $2, $3) ON CONFLICT (id) DO UPDATE "
                          "SET name = EXCLUDED.name, key = EXCLUDED.key", int(gid), group["name"], groups.key(group["name"]))
        await con.execute("DELETE FROM people_group_members WHERE group_id = $1", int(gid))
        await con.execute("INSERT INTO people_group_members (group_id, directory_id) SELECT $1::int, id FROM directory "
                          "WHERE id = ANY($2::int[])", int(gid), group["people"])


async def _decision(con, ref: str) -> dict | None:
    r = await con.fetchrow("SELECT status, note, topic, text FROM decisions WHERE id = $1 FOR UPDATE", int(ref))
    return dict(r) if r else None


async def _put_decision(con, ref: str, to: dict | None) -> None:
    """One that was not there before is cancelled, not deleted: its words may have been quoted since."""
    if to is None:
        await con.execute("UPDATE decisions SET status = 'cancelled', updated_at = now() WHERE id = $1", int(ref))
    else:
        await con.execute("UPDATE decisions SET status = $2, note = $3, topic = $4, text = $5, updated_at = now() WHERE id = $1",
                          int(ref), to["status"], to["note"], to["topic"], to["text"])


async def _setting(con, ref: str) -> dict | None:
    v = await con.fetchval(f"SELECT value FROM {settings.table_for(ref)} WHERE key = $1 FOR UPDATE", ref)
    return None if v is None else {"value": json.loads(v)}


async def _put_setting(con, ref: str, to: dict | None) -> None:
    table = settings.table_for(ref)
    await con.execute(f"DELETE FROM {table} WHERE key = $1", ref)
    if to is not None:   # ON CONFLICT: of two calls at once the later one stays
        await con.execute(f"INSERT INTO {table} (key, value) VALUES ($1, $2) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                          ref, json.dumps(to["value"], ensure_ascii=False))
    if settings.SETTINGS[ref].kind == "folders":
        await con.execute("SELECT request_rules_refresh()")


async def _closed(con, ref: str) -> dict | None:
    """ref: every id the chat has had."""
    n = await con.fetchval("SELECT count(chat_id) FROM closed_chats WHERE chat_id = ANY($1::bigint[])", json.loads(ref))
    return {"closed": True} if n else None


async def _put_closed(con, ref: str, to: dict | None) -> None:
    await (chats.close if to else chats.reopen)(con, json.loads(ref))


# SQL: an agent may see this entry of audit a. The account of a decision is known by its number too: older entries do not have it
SEEN = "(a.chat_id IS NULL OR " + schema.visible(
    "a.chat_id", "coalesce(a.account_id, (SELECT d.account_id FROM decisions d WHERE a.kind = 'decision' AND CAST(d.id AS text) = a.ref))") + ")"
KINDS = {"rule": (_rule, _put_rule), "person": (_person, _put_person), "group": (_groups, _put_groups),
         "decision": (_decision, _put_decision), "setting": (_setting, _put_setting), "close": (_closed, _put_closed)}


async def state(con, kind: str, ref):
    """How the thing is now, to be given to record() after the change."""
    return await KINDS[kind][0](con, str(ref))


def _changed(was, became) -> tuple:
    """Of two states only what is not the same in them."""
    if not isinstance(was, dict) or not isinstance(became, dict):
        return was, became
    other = [k for k in became if was.get(k) != became[k]]
    return {k: was.get(k) for k in other}, {k: became[k] for k in other}


async def record(con, text: str, kind: str, ref, was, *, account_id: int | None = None, chat_id: int | None = None,
                 owner: bool = False) -> int:
    """After the change, in its transaction: the notifier tells the owner, so what an agent changed on the word of a chat message
    never goes unseen. account_id: whose tables hold the thing, or whose chat a decision is from; chat_id: the chat it tells of,
    hidden from an agent as soon as that chat is. owner: the owner's own click, which needs no message. A change of nothing is told and cannot be put back."""
    before, became = _changed(was, await state(con, kind, ref))
    return await write(con, text, kind, str(ref), before, became, account_id=account_id, chat_id=chat_id, owner=owner)


async def write(con, text: str, kind: str, ref: str, before, became, *, account_id: int | None = None, chat_id: int | None = None,
                owner: bool = False, by_collector: bool = False) -> int:
    """The entry itself. Of what is changed in Telegram (kind telegram, reader/writes.py) both states are known there, by_collector."""
    same = before == became
    text = text[:TEXT] + "…" * (len(text) > TEXT)
    more = {"made_by": "'owner'", "sent_at": "now()"} if owner else {}
    more |= {"by_collector": "true"} if by_collector else {}   # not named otherwise: the other roles may not write it
    return await con.fetchval(
        f"INSERT INTO audit ({', '.join(['text, kind, ref, account_id, chat_id, was, became', *more])}) "
        f"VALUES ({', '.join(['$1, $2, $3, $4, $5, $6, $7', *more.values()])}) RETURNING id", text, None if same else kind, ref,
        account_id, chat_id, json.dumps(before, ensure_ascii=False), json.dumps(became, ensure_ascii=False))


async def told(con, text: str, owner: bool = False, *, account_id: int | None = None, chat_id: int | None = None, to: int | None = None) -> None:
    """Of a change that cannot be put back: only that it was made. account_id, chat_id: as in record(). to: another chat it names."""
    more = {"made_by": "'owner'", "sent_at": "now()"} if owner else {}
    await con.execute(f"INSERT INTO audit ({', '.join(['text, account_id, chat_id, ref', *more])}) VALUES ({', '.join(['$1, $2, $3, $4', *more.values()])})",
                      text[:TEXT] + "…" * (len(text) > TEXT), account_id, chat_id, to and json.dumps({"to": to}))


async def change(con, text: str, kind: str, ref, to, **about) -> int:
    """Makes a change and records it. about: as in record()."""
    was = await state(con, kind, ref)
    await KINDS[kind][1](con, str(ref), to)
    return await record(con, text, kind, ref, was, **about)


async def change_setting(con, key: str, now, then, note: str = "", **about) -> int:
    """note: of which account, on whose word."""
    s = settings.SETTINGS[key]
    return await change(con, tr(f'setting "{s.label}"{note}: {now} -> {then}', f'налаштування "{s.label}"{note}: {now} -> {then}'),
                        "setting", key, {"value": then}, **about)


async def beyond(con, r) -> str:
    """What undoing this entry would do that no agent may do by itself; empty: nothing of the kind. Said of what the entry holds and not in
    its words: an agent has written those."""
    was = json.loads(r["was"])
    if r["kind"] == "close" and was is None:
        ids = json.loads(r["ref"])
        names = {plain(x["title"]) for x in await con.fetch("SELECT title FROM closed_chats WHERE chat_id = ANY($1::bigint[])", ids)}
        there = ", ".join(f'"{x}"' for x in sorted(names - {""})) or f"id {', '.join(map(str, ids))}"
        return tr(f"agents will see the chat again: {there}", f"агенти знову бачитимуть чат: {there}")
    if r["kind"] == "setting":
        s, c = settings.SETTINGS[r["ref"]], await settings.values(con)
        then = was["value"] if was else settings.DEFAULTS[s.key]
        if settings.needs_owner(s.key, then, c):
            return f"{s.label}: {plain(settings.written(s, getattr(c, s.key)))} -> {plain(settings.written(s, then))}"
    return ""


def undoing(change_id: int, text: str) -> str:
    """The entry of an undoing. text: of the change, as its entry has it: by it is_undoing() knows that change again."""
    return tr(f"undone the change #{change_id}: {text}", f"скасовано зміну #{change_id}: {text}")


# it may have been written in the other language; before it only where it was, for what is done in Telegram
_UNDOING = re.compile(r"(Telegram, [^\n]*?: )?(?:undone the change|скасовано зміну) #(\d{1,18}): ")


def undoes(text: str) -> int | None:
    """The change an entry says it undoes. Only a claim: a message or a note can have the same words in it, see is_undoing()."""
    return int(m[2]) if (m := _UNDOING.match(text)) else None


def is_undoing(r, change) -> bool:
    """Whether the entry is what an undo() has written of that very change, and nothing besides: the words of the change to the last, and where the
    title of a chat stands before them, that it was put back too: whoever calls his chat so as to read like an undoing does not write that."""
    if not (m := _UNDOING.match(r["text"])) or not change["undone_at"] or r["account_id"] != change["account_id"]:
        return False
    what, said = change["text"], r["text"][m.end():]
    if not what.startswith("Telegram, "):
        return not m[1] and (said == what or len(r["text"]) > TEXT and what.startswith(said[:-1]))
    if said != what.split("\n")[0]:   # without the words of a message (Writer.undo)
        return False
    if not m[1]:   # what was there is gone, and nothing is put back
        return r["kind"] is None
    try:
        return r["kind"] == "telegram" and r["ref"] == change["ref"] and _bare(r["became"]) == _bare(change["was"])
    except (ValueError, RecursionError):   # not ours: an entry nobody can read must not stop the notices
        return False


def _bare(state: str | None):
    """Without how it looked: that is kept only where it is needed (Writer.record)."""
    x = json.loads(state or "null")
    return {k: v for k, v in x.items() if k != "raw"} if isinstance(x, dict) else x


def missing(change_id: int) -> ValueError:
    return ValueError(tr(f"There is no change #{change_id} that can be undone.", f"Зміни #{change_id}, яку можна скасувати, немає."))


def changed_since(change_id: int) -> str:
    return tr(f"#{change_id}: it has changed again since then, so it is not undone. Undo the later change first, or set what is needed.",
              f"#{change_id}: відтоді це вже змінилось ще раз, тому не скасовано. Спершу скасуй пізнішу зміну або задай потрібне.")


async def undo(con, change_id: int, owner: bool = False) -> str:
    """Puts back what one change has changed; returns its text, empty when that was done before. An agent undoes what agents did,
    and nothing about a chat that is hidden from it."""
    r = await con.fetchrow("SELECT * FROM audit WHERE id = $1 AND kind IS NOT NULL AND kind <> 'telegram' FOR UPDATE", change_id)
    if r is None or not owner and (r["made_by"] != "agent" or r["kind"] == "close"
                                   or not await con.fetchval(f"SELECT 1 FROM audit a WHERE a.id = $1 AND {SEEN}", change_id)):
        raise missing(change_id)
    if r["undone_at"]:
        return ""
    if not owner and await beyond(con, r):
        raise ValueError(tr(f"#{change_id}: the way back needs the owner's word: ask for it with change_settings.",
                            f"#{change_id}: назад - лише зі слова власника: попроси через change_settings."))
    was, became, now = json.loads(r["was"]), json.loads(r["became"]), await state(con, r["kind"], r["ref"])
    if (now is None) != (became is None) or now is not None and any(now.get(k) != v for k, v in became.items()):
        raise ValueError(changed_since(change_id))
    try:
        async with con.transaction():
            await KINDS[r["kind"]][1](con, r["ref"], None if was is None else {**(now or {}), **was})
    except asyncpg.UniqueViolationError:
        taken = [g["name"] for g in (was or {}).values() if g] if r["kind"] == "group" else [(was or {}).get("username") or r["ref"]]
        raise ValueError(tr(f"#{change_id}: not undone, the name is taken by another one now: {', '.join(taken)}.",
                            f"#{change_id}: не скасовано, назву вже зайнято: {', '.join(taken)}.")) from None
    await record(con, undoing(change_id, r["text"]), r["kind"], r["ref"], now,
                 account_id=r["account_id"], chat_id=r["chat_id"], owner=owner)
    await con.execute("UPDATE audit SET undone_at = now(), undone_by = $2 WHERE id = $1", change_id, "owner" if owner else "agent")
    return r["text"]
