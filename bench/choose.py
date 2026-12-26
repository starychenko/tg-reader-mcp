"""Does a model take the right tool for what an owner asks? The questions and the right answers are in questions.json.

    ANTHROPIC_API_KEY=... python bench/choose.py --repo PATH --model NAME [--times 3]

PATH is a checkout: its instructions and tools are given to the model with one question at a time, as an AI client would do it. The first
call the model makes is looked at and never carried out. To compare two versions of the tools run it on both, with the same model: the new
one is good when its total is not lower and no question has fallen from 3 of 3 to 1 or 0.

It costs money: 57 questions, --times each, with the whole list of tools in every request. By hand, not in CI. The packages of
requirements.lock are needed; the image of the benchmark has them:

    docker run --rm -e ANTHROPIC_API_KEY --entrypoint /ours/.venv/bin/python tgr-bench /bench/choose.py --repo /ours --model NAME"""
import argparse
import asyncio
import json
import re
import tempfile
from pathlib import Path

import anthropic

import ours

QUESTIONS = json.loads(Path(__file__).with_name("questions.json").read_text(encoding="utf-8"))
TODAY = "Today is Thursday, 2026-12-17."


def as_text(value) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def right(question: dict, tool: str, args: dict) -> bool:
    """tool: the names that will do, with | between them; an empty one: no call at all. args, only those the question decides: a number
    or true as it is, a text is a regular expression."""
    def said(name: str, wanted) -> bool:
        given = as_text(args[name])
        return bool(re.search(wanted, given, re.I)) if isinstance(wanted, str) else given == as_text(wanted)
    return tool in question["tool"].split("|") and all(name in args and said(name, wanted) for name, wanted in question["args"].items())


async def listed(repo: str) -> tuple[str, list, list]:
    """The instructions, the tools that only read, and all of them."""
    with tempfile.TemporaryDirectory() as home:
        async with ours.running(repo, home) as (session, hello):
            reading = (await session.list_tools()).tools
        async with ours.running(repo, home, AGENT_WRITES="send") as (session, _):
            everything = (await session.list_tools()).tools
    return hello.instructions, *([{"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in tools]
                                 for tools in (reading, everything))


async def first_call(client: anthropic.AsyncAnthropic, model: str, instructions: str, tools: list, question: str) -> tuple[str, dict]:
    r = await client.messages.create(
        model=model, max_tokens=16000, tools=tools, messages=[{"role": "user", "content": question}],
        system=[{"type": "text", "text": f"{instructions}\n\n{TODAY}", "cache_control": {"type": "ephemeral"}}])   # the tools before it too
    if r.stop_reason not in ("tool_use", "end_turn"):   # not a choice of the model: a refusal, an answer that was cut
        return r.stop_reason, {}
    return next(((b.name, b.input) for b in r.content if b.type == "tool_use"), ("", {}))


async def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    p.add_argument("--repo", required=True, help="the checkout whose tools are tried")
    p.add_argument("--model", required=True)
    p.add_argument("--times", type=int, default=3, help="how many times each question is asked")
    a = p.parse_args()
    instructions, reading, everything = await listed(str(Path(a.repo).resolve()))
    names, few = {t["name"] for t in reading}, asyncio.Semaphore(4)

    async def tried(q: dict) -> tuple[int, list[str]]:
        tools = reading if names & set(q["tool"].split("|")) or not q["tool"] else everything   # a question about writing needs those that write

        async def once() -> tuple[str, dict]:
            async with few:
                return await first_call(client, a.model, instructions, tools, q["q"])
        calls = await asyncio.gather(*(once() for _ in range(a.times)))
        wrong = {f"{name or 'no call'} {as_text(args)}" for name, args in calls if not right(q, name, args)}
        return sum(right(q, *c) for c in calls), sorted(wrong)
    async with anthropic.AsyncAnthropic() as client:
        total = 0
        for q, answer in zip(QUESTIONS, await asyncio.gather(*map(tried, QUESTIONS)), strict=True):
            total += answer[0]
            print(f"{answer[0]}/{a.times}  {q['q']}", *(f"       {wrong}" for wrong in answer[1]), sep="\n")
    print(f"{total} of {len(QUESTIONS) * a.times}: {a.model}, {len(reading)} and {len(everything)} tools of {a.repo}")


if __name__ == "__main__":
    asyncio.run(main())
