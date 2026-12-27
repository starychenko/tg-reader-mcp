# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The SQL of the services is written for Postgres; this makes SQLite read it.

Not a translator of any SQL there is, only of what our own statements use: one with something new in it fails at once in
tests/lite_suites.py and tests/lite_db.py, which run the suites of the server on SQLite. Moments are kept as whole
microseconds since 1970, so they are compared, indexed and moved by an interval as numbers; lists are kept as JSON."""
import re
from dataclasses import dataclass
from functools import lru_cache

_TOKEN = re.compile(r"""(?P<escaped>\bE'(?:[^'\\]|\\.|'')*')|(?P<text>'(?:[^']|'')*')|(?P<name>"[^"]*")|--[^\n]*""", re.S)
_UNIT = {"second": 1, "minute": 60, "hour": 3600, "day": 86400}
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r"}
_LIT = "\x01(\\d+)\x02"      # a quoted text while the rest is changed
_RULES = [(re.compile(pattern), new) for pattern, new in (
    (r"\$(\d+)", r"?\1"),
    (r"(\w+\.\w+) @> ANY ?\((\?\d+)::jsonb\[\]\)", r"json_holds(\1, \2)"),
    (r"= ANY ?\((\?\d+)(?:::\w+(?:\[\])?)?\)", r"IN (SELECT value FROM json_each(\1))"),
    (r"= ANY ?\(ARRAY(\(SELECT [^()]*\))\)", r"IN \1"),
    (r"<> ALL ?\(ARRAY(\(SELECT [^()]*\))\)", r"NOT IN \1"),
    (r"\bunnest\((\?\d+)(?:::\w+\[\])?\) AS (\w+)", r"(SELECT value AS \2 FROM json_each(\1))"),
    (r"\bunnest\((\w+\.\w+)\) AS (\w+)\(value\)", r"json_each(\1) AS \2"),
    (r"\bunnest\((\?\d+)::\w+\[\], (\?\d+)::\w+\[\], (\?\d+)::\w+\[\]\) AS (\w+) \((\w+), (\w+), (\w+)\)",
     r"(SELECT a.value AS \5, b.value AS \6, c.value AS \7 FROM json_each(\1) a JOIN json_each(\2) b ON b.key = a.key "
     r"JOIN json_each(\3) c ON c.key = a.key) AS \4"),
    *((rf"\bmake_interval\({unit} => ([^()]+)\)", rf"((\1) * {sec * 1_000_000})")
      for unit, sec in (("secs", 1), ("mins", 60), ("hours", 3600), ("days", 86400))),
    (r"(?<![?\w.])((?:\w+\.)?\w+)::text\b", r"CAST(\1 AS TEXT)"),
    (r"::[a-z]+(?:\[\])?", ""),
    (r"\bILIKE\b", "LIKE"),              # like() of ours knows both cases of every alphabet
    (r"(?<=\s)~(?=\s)", "REGEXP"),
    (r"\s+FOR (?:NO KEY )?UPDATE(?: SKIP LOCKED)?\b", ""),       # one writer at a time: the transaction holds everything
    (r"\bstrpos\(", "instr("),
    (r"\bbool_or\(", "max("),
    (r"\bjson_object_agg\(", "json_group_object("),
    (r"^(\s*UPDATE \w+) (?!SET\b|AS\b)(\w+) SET\b", r"\1 AS \2 SET"),
    (r"(?s)^\s*DELETE FROM (\w+) (\w+) USING (.*?) WHERE (.*)$", r"DELETE FROM \1 AS \2 WHERE EXISTS (SELECT 1 FROM \3 WHERE \4)"),
)]


@dataclass(frozen=True)
class Statement:
    sql: str
    params: int          # how many the caller gives
    now: bool            # one more is added after them: the moment of the statement
    write: bool


def _interval(text: str) -> str:
    total = 0
    for n, unit in re.findall(r"(\d+) (\w+?)s?\b", text):
        total += int(n) * _UNIT[unit]
    return str(total * 1_000_000)


@lru_cache(maxsize=1000)
def translate(query: str) -> Statement:
    texts: list[str] = []

    def put_by(m: re.Match) -> str:
        if m["escaped"]:
            body = re.sub(r"\\(.)", lambda e: _ESCAPES.get(e[1], e[1]), m["escaped"][2:-1], flags=re.S)
            texts.append(f"'{body}'")
        elif m["text"] or m["name"]:
            texts.append(m[0])
        else:
            return ""   # a comment
        return f"\x01{len(texts) - 1}\x02"
    sql = _TOKEN.sub(put_by, query)
    sql = re.sub(r"\binterval " + _LIT, lambda m: _interval(texts[int(m[1])]), sql)
    write = bool(re.search(r"\b(?:INSERT INTO|UPDATE \w+ (?:\w+ )?SET|UPDATE \w+ AS|DELETE FROM|REPLACE INTO)\b", sql))
    params = max((int(n) for n in re.findall(r"\$(\d+)", sql)), default=0)
    for rx, new in _RULES:
        sql = rx.sub(new, sql)
    sql, now = re.subn(r"\bnow\(\)", f"?{params + 1}", sql)
    return Statement(re.sub(_LIT, lambda m: texts[int(m[1])], sql).strip(), params, bool(now), write)
