# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The AI clients of this computer: where each keeps its MCP servers, and how this program is written there and taken out.

These files are of other programs and hold other servers with their keys. Only our entry is changed; what cannot be changed
for certain is not touched, and the owner is shown the text to paste."""
import json
import os
import re
import shlex
import subprocess
import sys
import tomllib
import zlib
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path

from ..lang import tr
from . import home


class Unfit(Exception):
    """This file is not for us to change. The text is for the person."""


class Taken(Unfit):
    """Another server has our name in it."""


@dataclass
class Client:
    title: str
    path: Path
    kind: str                                   # "json", "toml", or "claude": changed only by the command of Claude Code itself
    extra: dict = field(default_factory=dict)   # what the client wants in an entry besides the program


WAITS = {"startup_timeout_sec": 60, "tool_timeout_sec": 120}    # of Codex: 10 s to start is too little for the first time


def entry(cmd: str, *args: str) -> tuple[str, dict]:
    """The name of the server in a client, and what the client starts."""
    server, name = {"command": cmd, "args": list(args)}, "telegram"
    if os.environ.get("TG_READER_HOME"):
        server["env"] = {"TG_READER_HOME": str(home.HOME)}
        # another name: a client has one server under one. Of letters that every client takes
        name += "-" + (re.sub(r"[^a-z0-9]+", "-", home.HOME.name.lower()).strip("-") or f"{zlib.crc32(str(home.HOME).encode()):08x}")
    return name, server


def claude_line(name: str, server: dict) -> str:
    # in quotes always: Git Bash takes the backslashes out of a path without them
    quoted = (lambda x: f'"{x}"') if os.name == "nt" else shlex.quote
    # -e is not the last one: where "--" gets lost (claude.ps1 of npm), it would take what follows for one more variable
    return " ".join(["claude mcp add", *(f"-e {k}={quoted(v)}" for k, v in server.get("env", {}).items()), f"--scope user {name} --",
                     *map(quoted, (server["command"], *server["args"]))])


def _toml(value) -> str:
    return "{ " + ", ".join(f"{k} = {_toml(v)}" for k, v in value.items()) + " }" if isinstance(value, dict) else json.dumps(value, ensure_ascii=False)


def toml(name: str, server: dict) -> str:
    return "\n".join([f"[mcp_servers.{name}]", *(f"{k} = {_toml(v)}" for k, v in server.items())])


def shown(client: Client, name: str, server: dict) -> str:
    """What the owner is asked about."""
    return claude_line(name, server) if client.kind == "claude" else toml(name, server) if client.kind == "toml" else \
        json.dumps({name: server}, indent=2, ensure_ascii=False)


# ---------- where they are ----------
def _desktop() -> Path | None:
    """Claude Desktop. On Windows its data have moved twice; what is left at an old place says so by a file."""
    name = "claude_desktop_config.json"
    if os.name == "nt":
        local, roaming = (Path(os.environ.get(k) or Path.home() / "AppData" / d) for k, d in (("LOCALAPPDATA", "Local"), ("APPDATA", "Roaming")))
        folders = [*sorted(local.glob("Claude-Data/claude_*")), *sorted(local.glob("Packages/Claude_*/LocalCache/Roaming/Claude")), roaming / "Claude"]
    else:
        folders = [Path.home() / "Library" / "Application Support" / "Claude" if sys.platform == "darwin" else
                   Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "Claude"]
    there = [f for f in folders if (f / name).is_file()] or [f for f in folders if f.is_dir() and not any(f.glob(".user-data-left.*"))]
    return there[0] / name if there else None


def found() -> list[Client]:
    out = []
    if home.program("claude"):
        out.append(Client("Claude Code", Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home()) / ".claude.json", "claude"))
    if desktop := _desktop():
        out.append(Client("Claude Desktop", desktop, "json"))
    if (Path.home() / ".cursor").is_dir():
        out.append(Client("Cursor", Path.home() / ".cursor" / "mcp.json", "json", {"type": "stdio"}))
    if (codex := Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")).is_dir():
        out.append(Client("Codex", codex / "config.toml", "toml", WAITS))
    return out


# ---------- what is in them ----------
_KEY = {"json": "mcpServers", "claude": "mcpServers", "toml": "mcp_servers"}


# what may be told to run this program on this computer. Our name after another command, ssh or docker or a server of files, is not our entry
RUNNER = r"(.*[\\/])?(uvx?|pipx|pyw?|python[w\d.]*)(\.exe)?"


def ours(server) -> bool:
    """This program with this very folder: with another one it is another account."""
    if not isinstance(server, dict):
        return False
    cmd, args, env = str(server.get("command")), server.get("args"), server.get("env")
    # its name in a path among the arguments may be a folder given to another server
    if not re.fullmatch(rf"(.*[\\/])?{home.NAME}(\.\w+)?", cmd, re.I | re.S) and not (re.fullmatch(RUNNER, cmd, re.I | re.S) and
            any(re.fullmatch(rf"{home.NAME}(@.*)?|reader\.lite", str(a)) for a in (args if isinstance(args, list) else ()))):
        return False
    folder = env.get("TG_READER_HOME") if isinstance(env, dict) else None
    return Path(str(folder or Path.home() / ".tg-reader")).expanduser().absolute() == home.HOME


def _once(pairs: list) -> dict:
    """Of two equal keys json keeps one, and the other would be lost from the file."""
    if len(out := dict(pairs)) != len(pairs):
        raise ValueError
    return out


def _servers(text: str, kind: str) -> tuple[dict, dict]:
    """All of the settings, and the servers in them."""
    try:
        data = tomllib.loads(text) if kind == "toml" else json.loads(text.strip() or "{}", object_pairs_hook=_once if kind == "json" else None)
        if kind == "json":   # half of an emoji cannot be written back, and what is no number is not JSON
            json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
    except ValueError:
        raise Unfit(tr("there is a comment or a mistake in this file, so it is not changed", "у цьому файлі є коментар або помилка, тож він не змінюється")) from None
    there = data.get(_KEY[kind], {}) if isinstance(data, dict) else None
    if not isinstance(there, dict):
        raise Unfit(tr("the servers are not written in this file as they should be, so it is not changed", "сервери записано в цьому файлі не так, як має бути, тож він не змінюється"))
    return data, there


def names(text: str, kind: str) -> list[str]:
    """Under which our entries are there."""
    return [k for k, v in _servers(text.removeprefix("\ufeff"), kind)[1].items() if ours(v)]


def edited(text: str, kind: str, name: str, server: dict | None) -> str:
    """The same settings with our entry in them, or without it if there is no server; the very same text if nothing is to change.
    In an entry of ours, under any name, only the program is changed: the rest of it is the owner's."""
    bom, text = text[:text.startswith("\ufeff")], text.removeprefix("\ufeff")
    data, there = _servers(text, kind)
    mine = names(text, kind)
    want = deepcopy(data)
    if server is None:
        for k in mine:
            del want[_KEY[kind]][k]
    elif mine:
        name = mine[0]
        # on Windows C:\X\y.EXE and c:/x/y.exe are one file
        if os.path.normcase(str(there[name].get("command"))) == os.path.normcase(server["command"]) and (there[name].get("args") or []) == server["args"]:
            return bom + text
        want[_KEY[kind]][name] |= {"command": server["command"], "args": server["args"]}
    elif name in there:
        raise Taken(tr(f'another server is called "{name}" here, it is left as it is', f'"{name}" тут уже зветься інший сервер, його залишено'))
    else:
        want.setdefault(_KEY[kind], {})[name] = server
    if want == data:   # nothing of ours to take out
        return bom + text
    crlf = "\r\n" in text
    text = text.replace("\r\n", "\n")
    text = _edited_toml(text, mine, name, server, want) if kind == "toml" else _as_before(text, want)
    return bom + (text.replace("\n", "\r\n") if crlf else text)


def _as_before(text: str, data: dict) -> str:
    """JSON with the indent that the file had."""
    indent = re.match(r"\s*\{\n([ \t]+)\S", text)
    return json.dumps(data, ensure_ascii=False, indent=indent[1] if indent else 2) + ("\n" if text.endswith("\n") or not text else "")


def _table(line: str) -> list[str] | None:
    """The table that begins with this line: ["mcp_servers", "telegram", "env"]."""
    try:
        at, path = tomllib.loads(line) if line.lstrip().startswith("[") else None, []
    except tomllib.TOMLDecodeError:   # a row of an array
        return None
    while isinstance(at, dict) and at:
        (key, at), = at.items()
        path.append(key)
    return path or None


def _edited_toml(text: str, mine: list[str], name: str, server: dict | None, want: dict) -> str:
    """The standard library only reads TOML, so the lines are changed, and what is read from them after that decides."""
    if server is not None and not mine:
        text = text.rstrip("\n") + "\n\n" * bool(text.strip()) + toml(name, server) + "\n"
    elif server is not None:
        lines, table = [], None
        for line in text.splitlines(keepends=True):
            table = (at := _table(line)) or table
            if table != ["mcp_servers", name] or not re.match(r"\s*(command|args)\s*=", line):
                lines.append(line)
            if at == ["mcp_servers", name]:
                lines += [f"{k} = {_toml(server[k])}\n" for k in ("command", "args")]
        text = "".join(lines)
    else:
        lines, held, inside = [], [], False
        for line in text.splitlines(keepends=True):
            if at := _table(line):
                inside = at[0] == "mcp_servers" and at[1:2] in [[k] for k in mine]
            if not inside:
                lines += [*held, line]
                held = []
            elif not line.strip() or line.lstrip().startswith("#"):   # after the last row of ours it is about the next table
                if line.strip() or (held or lines or [""])[-1].strip():   # one empty line is enough
                    held.append(line)
            else:
                held = []
        text = "".join(lines + held)
    try:
        if {"mcp_servers": {}, **tomllib.loads(text)} == {"mcp_servers": {}, **want}:   # without its last server there is no such table
            return text
    except tomllib.TOMLDecodeError:
        pass
    raise Unfit(tr("our lines cannot be told from the others in this file for certain, so it is not changed",
                   "у цьому файлі не можна напевно відрізнити наші рядки від решти, тож він не змінюється"))


# ---------- the change itself ----------
def read(path: Path) -> str:
    """With its BOM and ends of lines, to give them back."""
    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return ""
    except UnicodeDecodeError:
        raise Unfit(tr("this file is not in UTF-8, so it is not changed", "цей файл не в UTF-8, тож він не змінюється")) from None


def backup(path: Path) -> Path:
    path = path.resolve()
    return path.with_name(path.name + "." + home.NAME + ".bak")


def put(client: Client, name: str, server: dict | None) -> bool:
    """Writes our entry, or takes it out if there is no server. False: it was so already. Until the new file is read back the old
    one is kept beside it, backup(); no longer, for there are keys of other servers in it."""
    if client.kind == "claude":
        return _by_claude(client, name, server)
    path, made = client.path.resolve(), False   # a link stays one
    try:
        while True:
            text = new = read(path)
            if (new := edited(text, client.kind, name, server)) == text:
                return False
            if path.exists():
                if not path.stat().st_mode & 0o200:
                    raise Unfit(tr("this file is read-only, so it is not changed", "цей файл лише для читання, тож він не змінюється"))
                home.write(backup(path), text)
                made = True
            if read(path) == text:   # the client may have written it meanwhile
                break
        home.write(path, new)
        if read(path) != new:
            raise OSError(tr("another program has changed the file at the same moment", "у ту саму мить файл змінила інша програма"))
        return True
    finally:
        if made and read(path) in (text, new):   # it is as it should be, or as it was
            backup(path).unlink()


def _by_claude(client: Client, name: str, server: dict | None) -> bool:
    """Claude Code writes its file all the time, so nobody else may. A timeout that the owner has set in the old entry is lost."""
    text = read(client.path)
    if edited(text, client.kind, name, server) == text:
        return False
    mine = names(text, client.kind)
    calls = [["remove", "--scope", "user", k] for k in mine]
    if server is not None:
        env = {**(_servers(text, client.kind)[1][mine[0]].get("env") or {} if mine else {}), **server.get("env", {})}
        calls.append(["add", *(x for k, v in env.items() for x in ("-e", f"{k}={v}")), "--scope", "user", mine[0] if mine else name, "--", server["command"], *server["args"]])
    for call in calls:
        call = [home.program("claude"), "mcp", *call]
        if call[0].lower().endswith((".cmd", ".bat")):   # of npm on Windows: cmd.exe reads the line, and & or ^ in a path is its own outside of quotes
            call = " ".join(f'"{x}"' for x in call)
        subprocess.run(call, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
    text = read(client.path)
    if len(names(text, client.kind)) != (server is not None) or edited(text, client.kind, name, server) != text:
        raise OSError(tr("its own command has not done it", "її власна команда цього не зробила"))
    return True
