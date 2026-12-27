# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Functions of Postgres that our SQL uses and SQLite has not, or has for English letters only."""
import json
import re
import sqlite3
from datetime import date
from functools import lru_cache

_SPACES = re.compile("[\\s  '’]")
_UNIT = re.compile(r"(?:грн\.?|uah|₴|\$|€|%)$", re.I)
_GROUPS = re.compile(r"[-+]?\d{1,3}([.,])\d{3}(?:\1\d{3})+", re.A)
_NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)", re.A)
_DAY_FIRST = re.compile(r"\s*(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})(?!\d)", re.A)
_YEAR_FIRST = re.compile(r"\s*(\d{4})-(\d{2})-(\d{2})", re.A)


@lru_cache(maxsize=500)
def _compiled(pattern: str) -> re.Pattern:
    return re.compile(pattern)


def regexp(pattern, text):
    """text REGEXP pattern"""
    return None if pattern is None or text is None else _compiled(pattern).search(text) is not None


@lru_cache(maxsize=500)
def _like(pattern: str, escape: str) -> list[list[str | None]]:
    """What stands between the % of a pattern, each as its characters; None is for _, any one."""
    parts, i = [[]], 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == escape and i + 1 < len(pattern):
            i += 1
            parts[-1].append(pattern[i])
        elif ch == "%":
            parts.append([])
        else:
            parts[-1].append(None if ch == "_" else ch)
        i += 1
    return parts


def _at(text: str, part: list, pos: int) -> bool:
    return len(text) - pos >= len(part) and all(c is None or c == text[pos + i] for i, c in enumerate(part))


@lru_cache(maxsize=500)
def _any_one(part: tuple) -> re.Pattern:
    return re.compile("".join("." if c is None else re.escape(c) for c in part), re.S)


def _found(text: str, part: list, pos: int, end: int) -> int:
    """Where the part stands first, from pos on; -1 when nowhere."""
    if None not in part:
        return text.find("".join(part), pos, end)
    m = _any_one(tuple(part)).search(text, pos, end)
    return m.start() if m else -1


def like(pattern, text, escape="\\"):
    """text LIKE pattern, whatever the case, as ILIKE of Postgres. Each part is looked for once, from the left: a pattern
    of many % takes no longer than a pattern of one, which a regular expression does not promise."""
    if pattern is None or text is None:
        return None
    # a letter whose small form is two characters (İ) would shift what _ stands for: rare enough
    first, *rest = _like(str(pattern).lower(), escape)
    text = str(text).lower()
    if not rest:
        return len(text) == len(first) and _at(text, first, 0)
    *middle, last = rest
    pos, end = len(first), len(text) - len(last)
    if end < pos or not _at(text, first, 0) or not _at(text, last, end):
        return False
    for part in middle:
        if part:
            if (pos := _found(text, part, pos, end)) < 0:
                return False
            pos += len(part)
    return True


def _translate(text, old, new):
    return None if text is None else text.translate(_table(old, new))


@lru_cache(maxsize=50)
def _table(old: str, new: str) -> dict:
    return {ord(c): new[i] if i < len(new) else None for i, c in reversed(list(enumerate(old)))}


def _holds(value, part) -> bool:
    """value @> part of Postgres."""
    if isinstance(part, dict):
        return isinstance(value, dict) and all(k in value and _holds(value[k], v) for k, v in part.items())
    if isinstance(part, list):
        return isinstance(value, list) and all(any(_holds(x, y) for x in value) for y in part)
    return type(value) is type(part) and value == part


def json_holds(value, parts):
    """value @> ANY(parts). parts: a list of JSON texts, itself JSON."""
    if value is None or parts is None:
        return None
    value = json.loads(value)
    return any(_holds(value, json.loads(p)) for p in json.loads(parts))


def num(text) -> float | None:
    """A number as 1C and Excel write it in text: num() of schema/core.sql."""
    s = _UNIT.sub("", _SPACES.sub("", str(text if text is not None else "")).replace("−", "-").replace("–", "-"))
    if len(s) > 1 and s[0] == "(" and s[-1] == ")":
        s = "-" + s[1:-1]
    s = s.removesuffix(".")
    if _GROUPS.fullmatch(s):
        s = re.sub("[.,]", "", s)
    s = s.replace(",", ".")
    whole, dot, rest = s.rpartition(".")
    s = whole.replace(".", "") + dot + rest
    if not _NUMBER.fullmatch(s):
        return None
    value = float(s)
    return value if abs(value) != float("inf") else None


def dt(text) -> str | None:
    """A date as Excel or 1C writes it, "17.12.2026" or "2026-12-17...", as 2026-12-17: dt() of schema/core.sql."""
    s = str(text if text is not None else "")
    try:
        if m := _DAY_FIRST.match(s):
            return date(int(m[3]) + (2000 if len(m[3]) == 2 else 0), int(m[2]), int(m[1])).isoformat()
        if m := _YEAR_FIRST.match(s):
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
    except ValueError:
        pass
    return None


def register(con: sqlite3.Connection, patterns: bool = True) -> None:
    """patterns: with REGEXP. Not for a query of the agent: one careless expression would hold the whole program."""
    def one(name: str, n: int, call) -> None:
        con.create_function(name, n, call, deterministic=True)
    one("lower", 1, lambda s: None if s is None else str(s).lower())
    one("upper", 1, lambda s: None if s is None else str(s).upper())
    if patterns:
        one("regexp", 2, regexp)
    one("like", 2, like)
    one("like", 3, like)
    one("translate", 3, _translate)
    one("json_holds", 2, json_holds)
    one("starts_with", 2, lambda s, p: None if s is None or p is None else s.startswith(p))
    one("concat_ws", -1, lambda sep, *parts: str(sep).join(str(p) for p in parts if p is not None))
    one("num", 1, num)
    one("dt", 1, dt)
