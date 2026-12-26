# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""What the panel, the bot and the tools of the agent do to a chat alike: close it, open it, forget what is stored of it."""
from .config import cfg
from . import schema, settings
from .lang import tr


def link(chat_id: int, msg_id: int, topic_id: int | None = None) -> str:
    """Opens the message in Telegram: only supergroups and channels have one."""
    s = str(chat_id)
    if not (s.startswith("-100") and len(s) >= 14):
        return ""
    return f"https://t.me/c/{s[4:]}/{topic_id}/{msg_id}" if topic_id else f"https://t.me/c/{s[4:]}/{msg_id}"


async def accounts(con, which: str = "") -> list[str]:
    """Where the tables of the accounts of this connection's user are, each as "acc_1.". One turned off has no collector."""
    if cfg.lite:
        return [""]
    return [schema.schema_name("account", r["id"]) + "." for r in await con.fetch(
        f"SELECT id FROM core.account_titles WHERE 'u_' || user_id = ANY(current_schemas(false)::text[]) {which} ORDER BY id")]


async def ids(con, chat_id: int) -> list[int]:
    """A supergroup and the group it grew from are one chat under two ids, with one title."""
    out = {chat_id}
    for acc in await accounts(con):
        for r in await con.fetch(f"SELECT key, value FROM {acc}v_admin_state WHERE key LIKE 'migrated:%'"):
            pair = {int(r["key"].removeprefix("migrated:")), int(r["value"])}
            out |= pair if pair & out else set()
    return sorted(out)


async def _refresh(con) -> None:
    for acc in await accounts(con):
        await con.execute(f"SELECT {acc}request_rules_refresh()")


async def close(con, chat_ids: list[int], title: str = "") -> bool:
    """Nothing of it is saved, listed or read any more, in every account of the owner: a group is the same one in each. The rule
    stays for the day it is opened again. False: it was closed before."""
    new = await con.fetch("INSERT INTO closed_chats (chat_id, title) SELECT id, $2 FROM unnest($1::bigint[]) AS id WHERE true "
                          "ON CONFLICT DO NOTHING RETURNING chat_id", chat_ids, title)
    if new:
        await _refresh(con)
    return bool(new)


async def may_reopen(con, chat_ids: list[int]) -> None:
    """ValueError: not now."""
    for acc in await accounts(con, "AND enabled"):   # saved again by its rule, it would not be deleted, and nobody would say so
        if await con.fetchval(f"SELECT EXISTS (SELECT 1 FROM {acc}purge_requests JOIN {acc}messages USING (chat_id) "
                              "WHERE chat_id = ANY($1::bigint[]))", chat_ids):
            raise ValueError(tr("what is stored of it is still being deleted, open the chat in a few minutes",
                                "збережене ще видаляється, відкрий чат за кілька хвилин"))


async def reopen(con, chat_ids: list[int]) -> bool:
    """Only at the owner's own word. To write there at once and to be woken by it is asked anew: he opens it to be read. ValueError: not now."""
    await may_reopen(con, chat_ids)
    old = await con.fetch("DELETE FROM closed_chats WHERE chat_id = ANY($1::bigint[]) RETURNING chat_id", chat_ids)
    if old:
        for acc in await accounts(con):
            for table in ("direct_chats",) if cfg.lite else ("direct_chats", "wake_chats"):
                await con.execute(f"DELETE FROM {acc}{table} WHERE chat_id = ANY($1::bigint[])", chat_ids)
        await _refresh(con)
    return bool(old)


async def kept(con, chat_id: int) -> bool:
    """Whether its rule or its folder says to save it."""
    if mode := await con.fetchval("SELECT mode FROM chat_rules WHERE chat_id = $1", chat_id):
        return mode == "include"
    r = await con.fetchrow("SELECT folders FROM dialogs WHERE id = $1", chat_id)
    return bool(r and {f.lower() for f in r["folders"]} & {f.lower() for f in (await settings.values(con)).folders})


async def forget(con, chat_id: int) -> None:
    """The collector deletes what is stored of a chat nobody wants saved. ValueError: it is still wanted."""
    if not await con.fetchval("SELECT 1 FROM closed_chats WHERE chat_id = $1", chat_id) and await kept(con, chat_id):
        raise ValueError(tr("the chat is still being saved: stop that first", "чат ще зберігається: спершу вимкни його"))
    await con.execute("INSERT INTO purge_requests (chat_id) VALUES ($1) ON CONFLICT DO NOTHING", chat_id)
    await con.execute("SELECT request_rules_refresh()")
