"""The texts in two languages, offline: python tests/texts.py"""
import ast
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

from reader import config

# what the agent and the owner read is there in both languages: tr(<English>, <Ukrainian>), a pair of them, or uk= next to an
# English docstring. Both have the same values in them and the same spaces around, or the lines they make would differ
_CYR = re.compile("[\u0400-\u04ff]")
# these know the words of both languages at once: secrets in a text, letters that look alike, names of the owner, forms of words
_ANY_LANGUAGE = {"_TAGS", "_LISTS", "_CHOICE", "_LAB", "_LAB_CYR", "_NO_SUM", "_NOT_VALUE", "LABELLED_RES", "LIST_RES", "CARD_WORD", "CODE_WORD", "_ALIKE", "_ME_ALIKE", "_ME", "OWNER_NAMES",
                 "PAGE", "_NUMBERS", "_UNIT", "_CYRILLIC", "_ANNOUNCES", "PANEL_NOTE", "REGULAR_NOTE", "folders", "urgent_words", "LISTED_RE", "_UNDOING", "_LETTERS", "_FIRST", "_SOFT"}
# migrate.py moves only a database older than the first public version; terms.py is about Ukrainian words. The pairs in these are looked at
# all the same
_UKRAINIAN = {"migrate", "terms"}
# in one of them on purpose: an example of a phone; a function for dates as Americans write them
_DIFFER = {"+1", "+380", "to_date"}


def _text(n) -> str | None:
    if isinstance(n, ast.Constant) and isinstance(n.value, str):
        return n.value
    if isinstance(n, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "\0" for v in n.values)
    return None


def _values(n) -> list[str]:
    return sorted(ast.unparse(v) for v in getattr(n, "values", ()) if isinstance(v, ast.FormattedValue))


def _wrong(a: str | None, b: str | None, facts: str = r"\+?\d+|\b[a-z]+(?:_[a-z]+)+\b") -> str:
    if a is None or b is None or not a.strip() or not b.strip():
        return "not two texts"
    if _CYR.search(a) or re.search("[\u2013\u2014\u2018-\u201d]", a):
        return f"not plain English: {a[:60]!r}"
    if re.search(r"[^\W\d_]{3}", re.sub(r"\b[a-z]+(?:_[a-z]+)+\b|%\w", "", b)) and not _CYR.search(b):
        return f"not Ukrainian: {b[:60]!r}"
    # what must be the same in both: numbers and the names of parameters and tools
    if diff := (set(re.findall(facts, a)) ^ set(re.findall(facts, b))) - _DIFFER:
        return f"other numbers or names: {diff} in {a[:60]!r}"
    return ""


_ours = []   # every text of ours, in both languages


def untranslated(source: str, only_pairs: bool = False) -> list[str]:
    bad, tree = [], ast.parse(source)
    docstrings = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                  and n.body and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}

    def pair(en, uk, line) -> None:
        if isinstance(en, (ast.Name, ast.Attribute)) and isinstance(uk, (ast.Name, ast.Attribute)):
            return   # texts given by another one: checked where they are written
        a, b = _text(en), _text(uk)
        _ours.extend((a, b))
        if why := _wrong(a, b):
            bad.append(f"{line}: {why}")
        elif _values(en) != _values(uk):
            bad.append(f"{line}: other values: {_values(en)} {_values(uk)}")
        elif re.match(r"\s*", a)[0] != re.match(r"\s*", b)[0] or re.search(r"\s*$", a)[0] != re.search(r"\s*$", b)[0]:
            bad.append(f"{line}: other spaces around: {a[:60]!r}")
        else:
            for v in getattr(en, "values", ()):   # the same ones in both
                if isinstance(v, ast.FormattedValue):
                    look(v)

    def look(n) -> None:
        if id(n) in docstrings:
            return
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "tr" and not (n.args and isinstance(n.args[0], ast.Starred)):
            return pair(*n.args, n.lineno) if len(n.args) == 2 else bad.append(f"{n.lineno}: tr() of something else")
        if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
            to = n.targets[0] if isinstance(n, ast.Assign) else n.target
            if getattr(to, "id", "") in _ANY_LANGUAGE:
                return
            if isinstance(to, ast.Tuple) and {getattr(x, "id", "") for x in to.elts} <= _ANY_LANGUAGE:
                return
            if isinstance(n.value, ast.Tuple) and len(n.value.elts) == 2 and _CYR.search(_text(n.value.elts[1]) or ""):
                return pair(*n.value.elts, n.lineno)
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):   # a tool: its docstring and uk= of @tool
            for d in n.decorator_list:
                for k in [k for k in getattr(d, "keywords", ()) if k.arg == "uk"]:
                    if why := _wrong(ast.get_docstring(n) or "", _text(k.value), r"\b[a-z]+(?:_[a-z]+)+\b"):
                        bad.append(f"{n.lineno}: {n.name}: {why}")
                    d.keywords.remove(k)
        if isinstance(n, ast.keyword) and n.arg in ("lite", "title") and isinstance(n.value, ast.Tuple):   # of @tool
            return pair(*n.value.elts, n.value.lineno)
        if not only_pairs and _CYR.search(_text(n) or ""):
            bad.append(f"{n.lineno}: {_text(n)[:60]!r}")
        for c in ast.iter_child_nodes(n):
            look(c)
    look(tree)
    return bad


assert not untranslated('x = tr(f"{a} chats ", f"{a} \u0447\u0430\u0442\u0456\u0432 ")')
assert not untranslated('@tool(READ, title=("Chats", "\u0427\u0430\u0442\u0438"), uk="\u0427\u0430\u0442\u0438")\ndef f():\n    """Chats"""')
for _bad in ('x = "\u0447\u0430\u0442"', 'x = tr("chat ", "\u0447\u0430\u0442")', 'x = tr(f"{a} chats", f"{b} \u0447\u0430\u0442\u0456\u0432")',
             'x = tr("\u0447\u0430\u0442", "\u0447\u0430\u0442")', 'x = f"{\'\u0447\u0430\u0442\' if a else 1}"',
             'x = tr(f"{\'\u0447\u0430\u0442\' if a else 1} chats", f"{\'\u0447\u0430\u0442\' if a else 1} \u0447\u0430\u0442\u0456\u0432")',
             'x = tr("The chat", "The chat")', 'x = tr("up to 30 min", "\u0434\u043e 36 \u0445\u0432")', 'x = tr("give msg_id", "\u0434\u0430\u0439 chat_id")',
             'x = tr(en="chat", uk="\u0447\u0430\u0442")', '@tool(READ, title=("Chats", "Chats"))\ndef f():\n    """Chats"""', 'f(uk="\u0447\u0430\u0442")',
             '@tool(READ, uk="Chats")\ndef f():\n    """Chats"""', '@tool(READ, uk="\u0427\u0430\u0442\u0438")\ndef f():\n    """\u0427\u0430\u0442\u0438"""'):
    assert len(untranslated(_bad)) == 1, (_bad, untranslated(_bad))
_ours.clear()
_left = {}
for _file in sorted(Path(config.__file__).parent.rglob("*.py")):
    if _found := untranslated(_file.read_text(encoding="utf-8"), _file.stem in _UKRAINIAN):
        _left[_file.name if _file.parent.name == "reader" else f"lite/{_file.name}"] = _found
assert not _left, "\n" + "\n".join(f"{k}:{x}" for k, v in _left.items() for x in v[:8]) + f"\n{sum(map(len, _left.values()))} in all"

# none of them reads as a secret: an error about a password in a cell of sql came out with "[hidden]" in it
from reader.mcp_server import mask  # noqa: E402
_masked = [x for x in (text.replace("\0", "x") for text in _ours) if mask(x) != x]
assert len(_ours) > 500 and not _masked, _masked
# what the server says of itself: Claude Code cuts it at 2000 characters, in either language, and the end is lost. A time zone has up to 30
_told = [x for x in _ours if "update_decision" in x and "waiting_for_me" in x and "search_live" in x]
assert len(_told) == 2 and all(len(x) <= 1970 for x in _told), [len(x) for x in _told]

# the terms of the Telegram API allow its name in a title only after "Unofficial"
_root = Path(config.__file__).parent.parent
for _name, _line in (("README.md", "# Unofficial Telegram MCP\n"), ("README.uk.md", "# Unofficial Telegram MCP\n"),
                     ("pyproject.toml", '\ndescription = "Unofficial Telegram MCP: ')):
    assert _line in (_root / _name).read_text(encoding="utf-8"), _name
# PyPI shows README.md without the repository around it, and the registry of MCP servers looks in it for the name and
# takes a description of up to 100 characters
_readme, _project = (_root / "README.md").read_text(encoding="utf-8"), tomllib.loads((_root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
_server = json.loads((_root / "server.json").read_text(encoding="utf-8"))
assert f"\n<!-- mcp-name: {_server['name']} -->\n" in _readme and len(_project["description"]) <= 100, len(_project["description"])
assert _server["description"] == _project["description"] and _server["packages"][0]["identifier"] == _project["name"]
assert {_server["version"], *(p["version"] for p in _server["packages"])} == {_project["version"]}, "raise the version in server.json too"
_there = re.findall(r"\]\(([^)#][^)]*)\)|src=\"([^\"]+)\"", _readme)
assert len(_there) > 20 and not (_bad := [a or b for a, b in _there if not (a or b).startswith("https://")]), _bad
for _path in re.findall(r"https://(?:github\.com/starychenko/tg-reader-mcp/blob|raw\.githubusercontent\.com/starychenko/tg-reader-mcp)/main/([^)\"#]+)", _readme):
    assert (_root / _path).exists(), _path

# every service that runs our code is told the language and the time zone: one that is not would answer in another
_compose = (_root / "docker-compose.yml").read_text(encoding="utf-8")
_settings = re.search(r"(?ms)^x-settings:.*?(?=^\S)", _compose)[0]
_services = dict(re.findall(r"(?m)^  (\w+):\n((?:    .*\n|\s*\n|  +#.*\n)+)", _compose[_compose.index("\nservices:"):]))
_run_by_us = {k for k, v in _services.items() if "local/tg-reader" in v}
assert _run_by_us == {"collector", "connector", "mcp", "notifier", "indexer", "admin", "recognizer", "digest", "login", "courier"}, _run_by_us
for _word, _line in (("AGENT_LANG", r"(?m)^ +AGENT_LANG: \$\{AGENT_LANG:-uk\}"), ("TZ_NAME", r"(?m)^ +TZ_NAME: \$\{TZ_NAME:-Europe/Kyiv\}")):
    assert re.search(_line, _settings), _word
    for _service in _run_by_us - ({"connector", "login"} if _word == "TZ_NAME" else set()):   # signing in has no dates
        assert re.search(r"(?m)^ +<<: \*settings", _services[_service]) or re.search(_line, _services[_service]), (_word, _service)

# a language or a zone that is not there stops the start, and deploy.sh before the versions are changed (migrate --check). The error
# names the variable and not its value: a secret from the next line of .env may be there by mistake
for _name, _value, _ok in (("AGENT_LANG", "en", True), ("AGENT_LANG", "uk", True), ("AGENT_LANG", "", True), ("AGENT_LANG", "enTG_API_HASH=0123", False),
                           ("TZ_NAME", "America/New_York", True), ("TZ_NAME", "", True), ("TZ_NAME", "Europe/KiewTG_API_HASH=0123", False),
                           ("TZ_NAME", "Europe", False), ("TZ_NAME", "localtime", False), ("TZ_NAME", "../etc/passwd", False),
                           ("MCP_ORIGIN", "", True), ("MCP_ORIGIN", "https://tg-mcp.example.com", True), ("MCP_ORIGIN", "https://tg-mcp.example.com:8443", True),
                           ("MCP_ORIGIN", "https://tg-mcp.example.com/", False), ("MCP_ORIGIN", "https://tg-mcp.example.com/mcp", False),
                           ("MCP_ORIGIN", "http://tg-mcp.example.com", False), ("MCP_ORIGIN", "tg-mcp.example.com", False),
                           ("MCP_ORIGIN", "https://TG-mcp.example.com", False), ("MCP_ORIGIN", 'https://a.example" ; 0123', False)):
    _run = subprocess.run([sys.executable, "-c", "from reader.lang import tr; print(tr('yes', 'ok'))"], env={**os.environ, _name: _value},
                          capture_output=True, text=True)
    assert (_run.returncode == 0) is _ok and (f"ValueError: {_name} must be " in _run.stderr) is not _ok, (_name, _value, _run)
    assert "0123" not in _run.stderr, _run.stderr
for _admin, _ok in (("https://tg-admin.example.com", True), ("", False), ("http://tg-admin.example.com", False)):   # where the owner is sent to allow an app
    _run = subprocess.run([sys.executable, "-c", "import reader.config"], capture_output=True, text=True,
                          env={**os.environ, "MCP_ORIGIN": "https://tg-mcp.example.com", "ADMIN_ORIGIN": _admin})
    assert (_run.returncode == 0) is _ok and ("ValueError: MCP_ORIGIN needs ADMIN_ORIGIN" in _run.stderr) is not _ok, (_admin, _run)

# the tables of bench/README.md are what the last run gave, and the benchmark goes neither into the package nor into the server's image
sys.path.insert(0, str(_root / "bench"))
import run  # noqa: E402
_bench = (_root / "bench" / "README.md").read_text(encoding="utf-8")
assert run.with_tables(_bench, json.loads((_root / "bench" / "results.json").read_text(encoding="utf-8"))) == _bench, "run the benchmark again"
for _name in ("pyproject.toml", "Dockerfile"):
    assert not re.search(r"bench|COPY \. ", (_root / _name).read_text(encoding="utf-8")), _name

print("texts checks passed")
