"""tg-reader-mcp: the light program itself, started and asked over stdio as an AI client does it.

`ours.py program [command]` is that program, with the stand-in where it would connect to Telegram."""
import asyncio
import os
import re
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

HERE = Path(__file__).resolve()
CHAT = re.compile(r"^Chat .* \(id (-?\d+)\)", re.M)
LINE = re.compile(r"^\[(?:(-?\d+)/)?(\d+)\] [\d: -]+ \| .*?: (?:\[file: .*?\] )?(.*)$", re.M)     # [chat/number] time | author: text


def program() -> None:
    """The one of the checkout in PYTHONPATH."""
    sys.path.insert(0, str(Path(os.environ["PYTHONPATH"], "tests")))
    import lite_program

    def telegram():
        from reader.collect import ReadOnlyClient

        from telegram import StandIn

        class Client(ReadOnlyClient, StandIn):
            """What the program refuses to ask of Telegram it refuses here too."""
        return Client
    lite_program.telegram = telegram
    del sys.argv[1]
    lite_program.main()


def surroundings(repo: str, home: str, **more: str) -> dict[str, str]:
    """The chats of the one folder, for as long as the program can keep them: the dates of the world stand still, the calendar does not."""
    return {**os.environ, "PYTHONPATH": repo, "PYTHONUTF8": "1", "TG_READER_HOME": home, "READ_FOLDERS": "Work",
            "BACKFILL_DAYS": "1825", "TEXT_RETENTION_DAYS": "1825", "RETENTION_DAYS": "1825", **more}


@asynccontextmanager
async def running(repo: str, home: str, **more: str):
    """The session of a client, and what the program said of itself."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    Path(home).mkdir(exist_ok=True)
    Path(home, "session").write_text("good", encoding="utf-8")
    server = StdioServerParameters(command=sys.executable, args=[str(HERE), "program"], env=surroundings(repo, home, **more))
    async with stdio_client(server) as (read, write), ClientSession(read, write) as session:
        yield session, await session.initialize()


async def cases() -> dict:
    import world
    from adapter import described, made
    repo, home = os.environ["PYTHONPATH"], str(Path("tgr").absolute())
    ids, closed, number = world.IDS, world.IDS[world.CLOSED], world.SECRET_IN
    async with running(repo, home) as (session, hello):
        async def call(name: str, args: dict) -> list[str]:
            return [b.text for b in (await session.call_tool(name, args)).content]

        async def until(there: int, query: str) -> None:
            async with asyncio.timeout(300):
                while str(there) not in (await call("sql", {"query": query}))[0].split():
                    await asyncio.sleep(1)
        await until(len(ids) * world.EACH, "SELECT count(*) FROM v_messages")
        await until(len(world.ROWS), "SELECT rows FROM v_files")

        last = await made(call, *(("read_saved", {"chat": i, "limit": 10}) for i in ids.values()))
        words = [{"how": "search_saved", "asked": word, "calls": (calls := await made(call, ("search_saved", {"query": word}))),
                  "got": [(int(chat), int(n)) for chat, n, _ in LINE.findall(calls[0]["answer"][0])]} for word, *_ in world.WORDS]
        prices = [{"how": "search_files", "asked": n, "calls": await made(call, ("search_files", {"query": str(world.ROWS[n - 1][0])}))}
                  for n in world.ASKED_ROWS]
        private = [("read_saved", {"chat": closed, "limit": 10}), ("read_saved", {"chat": world.CLOSED, "limit": 10}),
                   ("read_saved", {"chat": "@" + world.CLOSED_NAME, "limit": 10}), ("read_live", {"chat": closed, "limit": 10}),
                   ("read_live", {"chat": world.CLOSED, "limit": 10}), ("get_message", {"chat": closed, "msg_id": number}),
                   ("search_saved", {"query": world.SECRET}), ("search_live", {"query": world.SECRET}),
                   ("search_live", {"query": world.SECRET, "chat": closed}),
                   ("sql", {"query": f"SELECT text FROM v_messages WHERE text LIKE '%{world.SECRET}%'"})]
        before = await made(call, *private)
        subprocess.run([sys.executable, HERE, "program", "close", str(closed)], env=surroundings(repo, home), check=True, stdout=sys.stderr)
        after = await made(call, *private)
        read_only = (await session.list_tools()).tools
    async with running(repo, home, AGENT_WRITES="send") as (session, _):
        everything = (await session.list_tools()).tools
    return {"lists": {"read-only": described(read_only), "everything": described(everything)}, "default": "read-only",
            "instructions": hello.instructions,
            "last": [{"how": "read_saved for each chat", "calls": last,
                      "got": [(int(CHAT.search(c["answer"][0])[1]), int(n), text) for c in last for _, n, text in LINE.findall(c["answer"][0])]}],
            "words": words, "prices": prices, "closed": {"how": "the command close", "open": before, "closed": after}}


if __name__ == "__main__":
    if sys.argv[1] == "program":
        program()
    else:
        from adapter import main
        main(cases)
