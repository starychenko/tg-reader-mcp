"""kxddry/gramgrep: its server and its pool of connections, with the stand-in as the one connection. Not named gramgrep.py: that would be
imported in place of the package."""
import json
import os

from gramgrep.clients import ClientPool
from gramgrep.config import load_config
from gramgrep.server import build_server

import world
from adapter import described, made, main
from telegram import StandIn

# as in the example of its guide, with the fields that our own answer has
SQL = """SELECT m.chat_id, c.title, m.msg_id, m.date_utc, m.sender_name, m.text \
FROM messages_fts JOIN messages AS m ON m.rowid = messages_fts.rowid JOIN chats AS c ON c.account = m.account AND c.chat_id = m.chat_id \
WHERE messages_fts MATCH '{}' AND m.is_deleted = 0 ORDER BY m.date_utc DESC LIMIT 50"""


def server_of(**env):
    """env: the settings of the owner. The mirror of all of them is in one folder."""
    config = load_config(environ={"TELEGRAM_API_ID": "1", "TELEGRAM_API_HASH": "x", "TELEGRAM_SESSION_NAME_PERSONAL": "personal",
                                  "TG_DATA_DIR": os.getcwd(), **env})
    server, context = build_server(config)
    context.pool = ClientPool(config, client_factory=lambda _: StandIn())

    async def call(name: str, args: dict) -> list[str]:
        try:
            return [b.text for b in (await server.call_tool(name, args)).content]
        except Exception as e:  # noqa: BLE001 - what a client would get as the text of the error
            return [str(e)]
    return server, context, call


async def cases() -> dict:
    ids, closed = world.IDS, world.IDS[world.CLOSED]
    server, context, call = server_of()
    await call("chats", {})
    for i in ids.values():     # into the mirror, by its own reading
        await call("messages", {"chat": i, "limit": world.EACH, "sync_to_db": True})

    async def batch(fields: list[str]) -> dict:
        calls = await made(call, ("batch", {"steps": [{"id": f"c{n}", "tool": "messages", "args": {"chat": i, "limit": 10}, "select": fields}
                                                      for n, i in enumerate(ids.values())]}))
        chats = json.loads(calls[0]["answer"][0])["data"]["results"].values()
        return {"how": f"one batch, select {', '.join(fields)}", "calls": calls,
                "got": [(c["chat_id"], m["id"], m["text"]) for c in chats for m in c["messages"]]}

    words = []
    for how, match in (("sql, the word", lambda w: w[0]), ("sql, its beginning", lambda w: w[1] + "*")):
        for w in world.WORDS:
            calls = await made(call, ("sql", {"sql": SQL.format(match(w))}))
            data = json.loads(calls[0]["answer"][0])["data"]
            words.append({"how": how, "asked": w[0], "calls": calls, "got": [(chat, n) for chat, _, n, *_ in data["rows"]]})
    price_list = ("media", {"action": "inspect", "chat": ids[world.PRICES_IN[0]], "msg_id": world.PRICES_ID})
    prices = [{"how": "media, inspect", "asked": n, "calls": await made(call, price_list)} for n in world.ASKED_ROWS]
    private = [("messages", {"chat": closed, "limit": 10}), ("messages", {"chat": "@" + world.CLOSED_NAME, "limit": 10}),
               ("messages", {"chat": closed, "query": world.SECRET}), ("messages", {"chat": closed, "ids": [world.SECRET_IN]}),
               ("batch", {"steps": [{"id": "c", "tool": "messages", "args": {"chat": closed, "limit": 10}}]}),
               ("search", {"query": world.SECRET}),
               ("sql", {"sql": f"SELECT text FROM messages WHERE text LIKE '%{world.SECRET}%'"})]
    out = {"lists": {"read-only": described(await server.list_tools())}, "default": "read-only", "instructions": server.instructions,
           "last": [await batch(["id", "text"]), await batch(["id", "date", "sender", "text"])], "words": words, "prices": prices,
           "closed": {"how": "TELEGRAM_ALLOWED_CHAT_IDS with the seven others", "open": await made(call, *private)}}
    context.mirror.close()
    _, context, call = server_of(TELEGRAM_ALLOWED_CHAT_IDS=",".join(str(i) for i in ids.values() if i != closed))
    out["closed"]["closed"] = await made(call, *private)
    context.mirror.close()
    server, context, _ = server_of(TELEGRAM_EXPOSED_TOOLS="all")
    out["lists"]["everything"] = described(await server.list_tools())
    context.mirror.close()
    return out


main(cases)
