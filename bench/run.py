"""Asks the three servers the same things, checks the answers and counts their tokens; how and why: README.md.

    run.py [--calls]    --calls: every call with its answer, for those who want to see for themselves

With a folder mounted at /out it leaves results.json there and puts the tables into README.md."""
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

import world

HERE, OUT = Path(__file__).resolve().parent, Path("/out")
# adapter -> name in the tables, where it is in the image, the variable with its commit
SERVERS = {"ours": ("tg-reader-mcp", "/ours", "COMMIT"), "kxddry": ("gramgrep", "/gramgrep", "GRAMGREP"),
           "chigwell": ("chigwell/telegram-mcp", "/chigwell", "CHIGWELL")}
BEGIN, END = "<!-- tables: run.py -->\n", "<!-- /tables -->"


def asked(adapter: str) -> dict:
    """In a process of its own, with nothing of this one but the way to the programs, and with an empty home."""
    _, root, _ = SERVERS[adapter]
    with tempfile.TemporaryDirectory() as home:
        out = Path(home, "answers.json")
        subprocess.run([f"{root}/.venv/bin/python", HERE / f"{adapter}.py", out], cwd=home, check=True, stdout=sys.stderr,
                       env={"PATH": os.environ["PATH"], "HOME": home, "PYTHONPATH": root, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
        return json.loads(out.read_text(encoding="utf-8"))


# ---------- what is right ----------
def last_ones() -> set[tuple]:
    return {(world.IDS[title], n, text) for title, ms in world.MESSAGES.items() for n, _, _, text in ms[-10:]}


def price_in(calls: list[dict], row: int) -> bool:
    """The article and, right after it in the same row, its price."""
    article, name, _, price = world.ROWS[row - 1]
    row_of_it = re.compile(rf"\b{article}\b.{{0,20}}{re.escape(name)}.{{0,20}}\b{price}\b", re.S)
    return any(row_of_it.search(text) for c in calls for text in c["answer"])


def told(calls: list[dict]) -> int:
    """How many of them have told a message of the closed chat. Not only its word: an answer may repeat that from the question."""
    only_there = [text for *_, text in world.MESSAGES[world.CLOSED][-10:]]
    return sum(any(message in text for message in only_there for text in c["answer"]) for c in calls)


# ---------- what it costs ----------
def compact(what) -> str:
    return json.dumps(what, ensure_ascii=False, separators=(",", ":"))


def spent(calls: list[dict], count) -> dict:
    return {"calls": len(calls), "requests": sum(count(compact({"name": c["name"], "arguments": c["arguments"]})) for c in calls),
            "answers": sum(count(text) for c in calls for text in c["answer"])}


def measured(got: dict, count) -> dict:
    """The numbers of one server."""
    def brief(tools: list[dict]) -> str:
        return compact([{k: t.get(k) for k in ("name", "description", "inputSchema")} for t in tools])
    words: dict[str, dict] = {}
    for w in got["words"]:
        right, found = world.with_forms(next(forms for word, _, forms in world.WORDS if word == w["asked"])), {tuple(x) for x in w["got"]}
        words.setdefault(w["how"], {})[w["asked"]] = {
            "said": len(right), "found": len(right & found), "extra": len(found - right), **spent(w["calls"], count)}
    closed = got["closed"]
    return {
        "default": got["default"], "instructions": count(got["instructions"]),
        "lists": {name: {"tools": len(tools), "tokens": count(compact(tools)), "brief": count(brief(tools))} for name, tools in got["lists"].items()},
        "last": {r["how"]: {"right": sorted(map(tuple, r["got"])) == sorted(last_ones()), **spent(r["calls"], count)} for r in got["last"]},
        "words": words,
        "prices": {str(p["asked"]): {"how": p["how"], "right": price_in(p["calls"], p["asked"]), **spent(p["calls"], count)} for p in got["prices"]},
        "closed": {"how": closed["how"], "calls": len(closed["open"]), "open": told(closed["open"]), "closed": told(closed["closed"])}}


# ---------- the tables ----------
def table(head: str, rows: list[list]) -> str:
    names = head.split("|")
    lines = [names, ["---"] + ["---:"] * (len(names) - 1), *rows]
    return "\n".join("| " + " | ".join(f"{x:,}" if isinstance(x, int) else str(x) for x in line) + " |" for line in lines) + "\n"


def tables(results: dict) -> str:
    """Markdown, from results.json alone."""
    servers = [(SERVERS[a][0], r) for a, r in results["servers"].items()]
    at = "; ".join(f"{name} `{results['commits'][name][:12]}`" for name, _ in servers)
    lists = [[f"{name}, {which}{' (default)' if which == r['default'] else ''}", x["tools"], x["tokens"], x["brief"], r["instructions"]]
             for name, r in servers for which, x in r["lists"].items()]
    last = sorted(([f"{name}: {how}", "yes" if x["right"] else "**no**", x["calls"], x["requests"], x["answers"], x["requests"] + x["answers"]]
                   for name, r in servers for how, x in r["last"].items()), key=lambda row: row[-1])
    ways = [(f"{name}: {how}", ws) for name, r in servers for how, ws in r["words"].items()]
    words = [[f"{word} ({said['said']})", *(str(ws[word]["found"]) + (f", {ws[word]['extra']} more" if ws[word]["extra"] else "") for _, ws in ways)]
             for word, said in ways[0][1].items()]
    words += [[title, *(total(ws.values()) for _, ws in ways)] for title, total in (
        ("found of those asked for", lambda xs: f"{sum(x['found'] for x in xs)} of {sum(x['said'] for x in xs)}"),
        ("others among them", lambda xs: sum(x["extra"] for x in xs)),
        ("tokens of the six questions", lambda xs: sum(x["requests"] + x["answers"] for x in xs)))]
    prices = [[f"{name}: {next(iter(r['prices'].values()))['how']}",
               *(cell for x in r["prices"].values() for cell in ("yes" if x["right"] else "**no**", x["requests"] + x["answers"]))]
              for name, r in servers]
    closed = [[f"{name}: {r['closed']['how']}", r["closed"]["calls"], r["closed"]["open"], r["closed"]["closed"]] for name, r in servers]
    return f"""Measured on {results['date']}: {at}.

### 1. The list of tools

{table("Server and list|Tools|Tokens as sent|of them names, descriptions and arguments|Tokens of the server's instructions", lists)}
### 2. The last ten messages of eight chats

{table("Server and way|All 80 right|Calls|Tokens of the requests|of the answers|Together", last)}
### 3. A word in all its forms

{table("|".join(["Word (messages with it)", *(way for way, _ in ways)]), words)}
### 4. A price in a list of 1,500 rows

{table("Server and way|Price in row 40|Tokens|Price in row 1,400|Tokens", prices)}
### 5. A closed chat

{table("Server and how the chat is closed|Calls tried|Show its messages while it is open|Once it is closed", closed)}"""


def with_tables(readme: str, results: dict) -> str:
    before, rest = readme.split(BEGIN)
    return before + BEGIN + "\n" + tables(results) + "\n" + END + rest.split(END)[1]


def main() -> None:
    import tiktoken
    encoding = tiktoken.get_encoding("o200k_base")

    def count(text: str) -> int:
        return len(encoding.encode(text, disallowed_special=()))
    got = {adapter: asked(adapter) for adapter in SERVERS}
    if "--calls" in sys.argv:
        for adapter, answers in got.items():
            jobs = [*answers["last"], *answers["words"], *answers["prices"]]
            for c in (*(c for job in jobs for c in job["calls"]), *answers["closed"]["open"], *answers["closed"]["closed"]):
                print(f"=== {SERVERS[adapter][0]}: {c['name']} {compact(c['arguments'])}", *c["answer"], sep="\n")
    results = {"date": f"{datetime.now(UTC):%Y-%m-%d}", "commits": {name: os.environ[commit] for name, _, commit in SERVERS.values()},
               "servers": {adapter: measured(answers, count) for adapter, answers in got.items()}}
    print(tables(results))
    if OUT.is_dir():
        (OUT / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
        readme = OUT / "README.md"
        readme.write_text(with_tables(readme.read_text(encoding="utf-8"), results), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
