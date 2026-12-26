"""chigwell/telegram-mcp: its server with the stand-in as its one account. Its search is Telegram's own, so there is nothing here about words."""
import os
import re

import world

# read when it is imported
os.environ.update(PYTHON_DOTENV_DISABLED="1", TELEGRAM_API_ID="1", TELEGRAM_API_HASH="x", TELEGRAM_SESSION_NAME=":memory:")

from telegram_mcp import runtime  # noqa: E402
from telegram_mcp.server import mcp  # noqa: E402

from adapter import described, made, main  # noqa: E402
from telegram import StandIn  # noqa: E402

LINE = re.compile(r"^ID: (\d+) \| .*? \| Message: (.*)$", re.M)


async def call(name: str, args: dict) -> list[str]:
    answer = await mcp.call_tool(name, args)
    return [b.text for b in (answer[0] if isinstance(answer, tuple) else answer)]


async def cases() -> dict:
    ids, closed, where = world.IDS, world.IDS[world.CLOSED], world.PRICES_IN[0]
    runtime.clients.clear()
    runtime.clients["default"] = client = StandIn()
    await client.connect()
    everything = described(await mcp.list_tools())
    last = await made(call, *(("get_messages", {"chat_id": i, "page_size": 10}) for i in ids.values()))
    price_list = ("inspect_document", {"chat_id": ids[where], "message_id": world.PRICES_ID})
    prices = [{"how": "inspect_document", "asked": n, "calls": await made(call, price_list)} for n in world.ASKED_ROWS]
    private = [("get_messages", {"chat_id": closed, "page_size": 10}), ("get_messages", {"chat_id": world.CLOSED, "page_size": 10}),
               ("get_messages", {"chat_id": "@" + world.CLOSED_NAME, "page_size": 10}),
               ("list_messages", {"chat_id": closed, "search_query": world.SECRET}),
               ("get_history", {"chat_id": closed, "limit": 10}), ("get_message_context", {"chat_id": closed, "message_id": world.SECRET_IN}),
               ("search_messages", {"chat_id": closed, "query": world.SECRET}), ("search_global", {"query": world.SECRET})]
    before = await made(call, *private)
    os.environ["TELEGRAM_BLOCKED_CHAT_IDS"] = str(closed)     # read anew at every call
    after = await made(call, *private)
    runtime._apply_exposed_tools_mode(mode="read-only")       # what TELEGRAM_EXPOSED_TOOLS=read-only does at the start
    return {"lists": {"read-only": described(await mcp.list_tools()), "everything": everything}, "default": "everything",
            "instructions": mcp.instructions or "",
            "last": [{"how": "get_messages for each chat", "calls": last,
                      "got": [(c["arguments"]["chat_id"], int(n), text) for c in last for n, text in LINE.findall(c["answer"][0])]}],
            "words": [], "prices": prices, "closed": {"how": "TELEGRAM_BLOCKED_CHAT_IDS", "open": before, "closed": after}}


main(cases)
