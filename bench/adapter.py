"""What the three adapters share: calls written down with their answers, and one JSON file for run.py."""
import asyncio
import json
import sys
from pathlib import Path


async def made(call, *wanted: tuple) -> list[dict]:
    """The calls (tool, arguments), one after another, each with the texts of its answer."""
    return [{"name": name, "arguments": args, "answer": await call(name, args)} for name, args in wanted]


def described(tools) -> list[dict]:
    """As a client gets them, without the fields that are not set."""
    return [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]


def main(cases) -> None:
    """cases: a coroutine function that gives

    lists: name of a list -> its tools; default: the name of the one that comes without a setting; instructions: the server's own;
    last, words, prices: [{how, calls, ...}]; got: what was understood from the answers, [chat, number(, text)];
    closed: {how, open: calls, closed: the same calls once the chat is closed}."""
    Path(sys.argv[1]).write_text(json.dumps(asyncio.run(cases()), ensure_ascii=False), encoding="utf-8")
