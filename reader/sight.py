# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""What agents see: every chat but the closed ones, or only those the owner has chosen, one by one and by folders of Telegram.

The database says it to its readers (schema.visible()), Sight to those who talk with Telegram (collect.py, internal.py, writes.py). Only
the owner changes it, in the panel or with a command in his terminal: there is no tool and no request for that."""
import json
from dataclasses import dataclass

from . import chats, schema
from .config import SERVICE_CHATS, cfg
from .scope import NOT_CHOSEN, OWNER_CLOSED, SERVICE_CLOSED

NAMED = 20   # chats named to the owner, of all that he is about to show, and every one that an agent has moved there


@dataclass(frozen=True)
class Sight:
    closed: frozenset[int]          # by the owner, and Telegram's own
    chosen: frozenset[int] | None   # None: all the others are seen

    def why(self, chat_id: int | None) -> str:
        """Why agents do not see the chat, in words for them; empty: they do."""
        if chat_id in self.closed:
            return SERVICE_CLOSED if chat_id in SERVICE_CHATS else OWNER_CLOSED
        return "" if self.chosen is None or chat_id in self.chosen else NOT_CHOSEN

    def sees(self, chat_id: int | None) -> bool:
        return not self.why(chat_id)

    def narrower(self, before: "Sight") -> bool:
        """Whether something that was seen then is hidden now."""
        return bool(self.closed - before.closed) or self.chosen is not None and (before.chosen is None or bool(before.chosen - self.chosen))


async def now(con) -> Sight:
    """In one statement: between two of them the owner may change it."""
    rows = await con.fetch("SELECT 'closed' AS what, chat_id AS id FROM closed_chats UNION ALL SELECT 'only', 0 FROM chosen_only "
                           "UNION ALL SELECT 'chosen', id FROM chosen_now")
    of = {what: frozenset(r["id"] for r in rows if r["what"] == what) for what in ("closed", "only", "chosen")}
    return Sight(of["closed"] | SERVICE_CHATS, of["chosen"] if of["only"] else None)


async def _not_at_once(con, which: str, *args, acc: str = "") -> int:
    """Agents write there at once no more (permits.direct), nor does a message there wake an app (events.py): the owner has just hidden these
    chats from them or shows them again, and what he shows is to be read. acc: of which account. Returns in how many chats they wrote at
    once: a group and the supergroup it became are one."""
    these = f"{which} AND chat_id NOT IN (SELECT chat_id FROM closed_chats)"
    if not cfg.lite:
        await con.execute(f"DELETE FROM {acc}wake_chats WHERE {these}", *args)
    gone = await con.fetch(f"DELETE FROM {acc}direct_chats WHERE {these} RETURNING chat_id", *args)
    return len({tuple(await chats.ids(con, r["chat_id"])) for r in gone})


async def only(con, on: bool) -> int | None:
    """Agents see only what the owner has chosen, or all but the closed ones, in every account. As choose() and folder(), inside the caller's
    transaction, it returns None when it was so before, else in how many chats agents do not write at once any more."""
    if not await con.fetchval("INSERT INTO chosen_only (one) VALUES (true) ON CONFLICT DO NOTHING RETURNING 1" if on else "DELETE FROM chosen_only RETURNING 1"):
        return None
    return sum([await _not_at_once(con, f"chat_id NOT IN (SELECT id FROM {acc}chosen_now)", acc=acc) for acc in await chats.accounts(con)])


async def _changed(con, before: set[int]) -> int:
    """before: the chosen chats of this account as they were. While all are seen, it neither hides nor shows any."""
    await con.execute("SELECT request_rules_refresh()")
    s = await now(con)
    return 0 if s.chosen is None else await _not_at_once(con, "chat_id = ANY($1::bigint[])", list(before ^ s.chosen))


async def _chosen(con) -> set[int]:
    return {r["id"] for r in await con.fetch("SELECT id FROM chosen_now")}


async def choose(con, chat_ids: list[int], title: str, on: bool) -> int | None:
    """Of one account. chat_ids: every id the chat has had (chats.ids)."""
    before = await _chosen(con)
    new = await con.fetch("INSERT INTO chosen_chats (chat_id, title) SELECT id, $2 FROM unnest($1::bigint[]) AS id WHERE true "
                          "ON CONFLICT DO NOTHING RETURNING chat_id", chat_ids, title) if on else \
        await con.fetch("DELETE FROM chosen_chats WHERE chat_id = ANY($1::bigint[]) RETURNING chat_id", chat_ids)
    return await _changed(con, before) if new else None


async def folder(con, name: str, on: bool) -> int | None:
    """A folder of Telegram with all that is in it, now and later; of one account. By its name, in whatever letters."""
    before = await _chosen(con)
    new = await con.fetch("INSERT INTO chosen_folders (name) SELECT CAST($1 AS text) WHERE NOT EXISTS "
                          "(SELECT 1 FROM chosen_folders WHERE lower(name) = lower($1)) ON CONFLICT DO NOTHING RETURNING name" if on else
                          "DELETE FROM chosen_folders WHERE lower(name) = lower($1) RETURNING name", name)
    return await _changed(con, before) if new else None


def _brings(ref: dict, was: dict, became: dict, picked: set[str]) -> bool:
    """Whether such a change in Telegram (writes.py) may bring a chat into one of these folders: some leave out what is archived or muted.
    Muted for a time, a chat has its sound on after that, though it may have been muted for longer or by its kind."""
    if ref["what"] == "folder":
        return bool(became.get("in")) and ref["folder"].lower() in picked
    if ref["what"] == "archived":
        return not became.get("archived")
    return ref["what"] == "muted" and (became.get("until") in (None, "on") or was.get("until") != "on" and became["until"] < (was.get("until") or "2038"))


async def opens(con, account_id: int, name: str | None = None) -> dict:
    """What the owner is about to show to agents, for him to look at first: the chats of this folder that are not chosen yet, or,
    without a name, all that the mode leaves to them. {"n": how many, "by_agent": how many of them an agent has moved, "chats": those, all
    of them, then others up to NAMED, the latest on top}. by_agent of a chat: an agent has put it into the folder, unmuted it or taken it
    out of the archive, so it may be there for its sake."""
    picked = {r["name"].lower() for r in await con.fetch("SELECT name FROM chosen_folders")} if name is None else {name.lower()}
    rows = [r for r in await con.fetch(
        "SELECT d.id, d.title, d.folders, d.id IN (SELECT id FROM chosen_now) AS chosen FROM dialogs d "
        f"WHERE d.id NOT IN ({schema.SERVICE}) AND d.id NOT IN (SELECT chat_id FROM closed_chats) ORDER BY d.last_date DESC NULLS LAST, d.id")
        if (r["chosen"] if name is None else not r["chosen"] and picked & {f.lower() for f in r["folders"]})]
    # by_collector: no other role writes that, so what is in such an entry is what was done
    moved = {ref["chat"] for r in await con.fetch("SELECT ref, was, became FROM audit WHERE kind = 'telegram' AND made_by = 'agent' AND by_collector "
                                                  "AND undone_at IS NULL AND account_id = $1", account_id)
             if _brings(ref := json.loads(r["ref"]), json.loads(r["was"]) or {}, json.loads(r["became"]) or {}, picked)}
    rows.sort(key=lambda r: r["id"] not in moved)
    by_agent = sum(r["id"] in moved for r in rows)
    return {"n": len(rows), "by_agent": by_agent, "chats": [{"id": r["id"], "title": r["title"], "by_agent": r["id"] in moved} for r in rows[:max(NAMED, by_agent)]]}
