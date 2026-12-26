# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""What agents have scheduled and Telegram has not sent yet, as the journal has it: Telegram itself tells that only chat by chat.

When the owner takes writing away, or closes or hides a chat, he hears how many of them are still to go from there, and unless he says to
leave them they are cancelled: each as if he had undone it himself (confirm.undo), which reaches a closed and a hidden chat too."""
import json
from datetime import datetime, timezone

from . import confirm
from .lang import tr
from .schema import visible

ENTRY = "by_collector AND ref LIKE '%\"what\": \"scheduled\"%'"   # by_collector: nobody else writes that


class Ahead(Exception):
    """There are n, and the owner has not been asked what to do with them: what was being done is rolled back."""

    def __init__(self, n: int):
        super().__init__(tr(f"scheduled by an agent and still to be sent: {n}", f"відкладено агентом і ще не надіслано: {n}"))
        self.n = n


async def found(con, at: str = "") -> list[dict]:
    """The entries of their scheduling in all accounts of the user, also of those he has confirmed. became: how each was left last; own: no
    word of the owner is in it; seen: whether agents see the chat, at: as for schema.visible()."""
    there: dict[tuple, dict] = {}
    for r in await con.fetch("SELECT id, ref, account_id, chat_id, text, was, became, made_by, undone_at, "
                             f"{visible('chat_id', 'account_id', at)} AS seen FROM audit WHERE {ENTRY} ORDER BY id"):
        which, own = (r["account_id"], r["ref"]), r["made_by"] == "agent"
        if r["was"] == "null":
            there[which] = dict(r) | {"own": own}
        elif which in there:   # edited or moved since, or that was undone
            there[which] |= {"became": r["became"], "own": own and there[which]["own"]}
    now = datetime.now(timezone.utc)
    return [r for r in there.values() if not r["undone_at"] and datetime.fromisoformat(json.loads(r["became"])["at"]) > now]


async def hidden(con, before: list[dict], at: str = "") -> list[dict]:
    """Those that agents could see then, as found() told it, and cannot now."""
    seen = {r["id"] for r in before if r["seen"]}
    return [r for r in await found(con, at) if r["id"] in seen and not r["seen"]]


async def unchosen(con, account_id: int, at: str = "") -> int:
    """How many of this account would be hidden() if agents saw only the chosen chats from now on."""
    chosen = {r["id"] for r in await con.fetch("SELECT id FROM chosen_now")}
    return sum(r["seen"] and r["account_id"] == account_id and r["chat_id"] not in chosen for r in await found(con, at))


async def settle(con, left: list[dict], cancel: bool | None, by: str) -> int:
    """left: those of found() where the owner has just taken something from agents, in the transaction of that. cancel: what he has said of
    them, None before he was asked. Returns how many are being cancelled."""
    if left and cancel is None:
        raise Ahead(len(left))
    for r in left if cancel else ():
        await confirm.undo(con, r, by)
    return len(left) if cancel else 0
