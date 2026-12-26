# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The folder of the light edition: its settings, the session of Telegram, the database, the files of the chats.

Nothing else of reader is imported here: what the settings say has to be in the environment before reader.config is read."""
import json
import os
import re
import secrets
import shutil
import stat
import sys
import time
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

NAME = "tg-reader-mcp"      # of the command
AUTHOR = """Copyright (c) 2026 Yevhenii Starychenko
License AGPL-3.0 with the additional terms of NOTICE. No warranty.
https://github.com/starychenko/tg-reader-mcp"""   # shown by --version: NOTICE asks to keep it
# not in AppData: Claude Desktop from the Microsoft Store shows the programs it starts another AppData than a terminal has
HOME = Path(os.environ.get("TG_READER_HOME") or Path.home() / ".tg-reader").expanduser().absolute()
SETTINGS, SESSION, DATABASE, MEDIA = HOME / "settings.env", HOME / "session", HOME / "reader.db", HOME / "media"
OUTBOX = HOME / "outbox"   # where a person, or an agent with a terminal, puts a file for send_message
LOCK, OWNER = HOME / "owner.lock", HOME / "owner.json"
PORT = 8766
# run by uvx, out of the cache of uv: a folder that any cleaning of it deletes, and no command in the terminal
UVX = any(part.startswith("archive-v") for part in Path(sys.prefix).parts)
# a computer of one person, not a server: fewer files, and they are fetched from Telegram when they are needed
DEFAULTS = {"AGENT_LANG": "en", "READ_FOLDERS": "", "BACKFILL_DAYS": "90", "MEDIA_MAX_GB": "2", "MEDIA_MAX_MB": "20"}


def source() -> str:
    """Where this very copy was installed from, as uv takes it: a Git address with the commit, an archive, a folder, or PyPI."""
    try:
        told = json.loads(distribution(NAME).read_text("direct_url.json") or "{}")
    except PackageNotFoundError:   # a copy of the repository
        told = {}
    git = told.get("vcs_info")
    return f"{git['vcs']}+{told['url']}@{git['commit_id']}" if git else told.get("url") or NAME


def _called() -> list[str]:
    if not UVX:
        return [NAME]
    return ["uvx", *(["--from", at] if (at := source()) != NAME else []), NAME]


CALL = _called()
RUN = " ".join(CALL)        # what a person types to run it


def program(name: str) -> str | None:
    """The full path of a program. Never one from the current folder, which may be somebody else's: Windows looks there first, and an
    empty or a relative entry of PATH leads there on any system."""
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
    return shutil.which(name, path=os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if os.path.isabs(p)))


def make() -> None:
    """For the user alone: on Windows since Python 3.12.4 too, before it the folder has the rights of the one it is in.
    One that the person has made is left as it is, what is in it is not."""
    os.umask(0o077)
    if not HOME.is_dir():
        HOME.parent.mkdir(parents=True, exist_ok=True)
        HOME.mkdir(0o700, exist_ok=True)
    (MEDIA / "acc_1").mkdir(parents=True, exist_ok=True)
    OUTBOX.mkdir(exist_ok=True)
    if os.name != "nt":
        for path in (SETTINGS, SESSION, *HOME.glob("reader.db*"), MEDIA, OUTBOX):   # brought from a copy, for one
            if path.exists():
                path.chmod(0o700 if path.is_dir() else 0o600)


def shown(path: Path) -> str:
    """For an agent: without the name of the user."""
    return f"~/{path.relative_to(Path.home()).as_posix()}" if path.is_relative_to(Path.home()) else str(path)


def outgoing(name: str, most: int) -> tuple[bytes, str]:
    """A copy of a file of OUTBOX, and its path for the owner to look at it. Only of a file that is there itself: not of one another
    folder has, by a path or by a link."""
    from ..lang import tr   # what it reads is ready by now
    path = OUTBOX / name
    try:
        if re.search(r"[/\\:]|^\.", name) or not stat.S_ISREG((there := path.lstat()).st_mode) or path.resolve(strict=True).parent != OUTBOX.resolve():
            raise FileNotFoundError
        with open(path, "rb") as f:
            if not os.path.samestat(there, os.fstat(f.fileno())):   # a link has taken its place just now
                raise FileNotFoundError
            data = f.read(most + 1)
    except (OSError, ValueError):   # ValueError: a zero in the name
        raise ValueError(tr(f"there is no such file in {shown(OUTBOX)}: put it there and give its bare name", f"такого файлу немає в {shown(OUTBOX)}: поклади його туди й вкажи саму назву")) from None
    return data, str(path)


def write(path: Path, text: str) -> None:
    """Whole or not at all, readable by the user alone. Somebody may be reading the old one, and Windows then refuses."""
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        for left in range(40, -1, -1):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if not left:
                    raise
                time.sleep(0.05)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig").strip()
    except FileNotFoundError:
        return ""


def _value(text: str) -> str:
    """As in any .env: in quotes, or up to a # after a space."""
    quoted = re.match(r"""\s*(["'])(.*?)\1\s*(?:#|$)""", text)
    return quoted[2] if quoted else re.split(r"(?:^|\s)#", text)[0].strip()


def settings() -> dict[str, str]:
    """NAME=value on every line; # begins a comment."""
    lines = (line.partition("=") for line in read(SETTINGS).splitlines() if not line.lstrip().startswith("#"))
    return {name.strip(): _value(value) for name, eq, value in lines if eq}


def remember(**values: str) -> None:
    """Into the file of settings, whose other lines stay as they are."""
    lines = read(SETTINGS).splitlines()
    for name, value in values.items():
        if "\n" in value or "\r" in value:
            raise ValueError(name)
        at = next((i for i, line in enumerate(lines) if line.partition("=")[0].strip() == name), None)
        lines[len(lines) if at is None else at:len(lines) if at is None else at + 1] = [f"{name}={value}"]
    write(SETTINGS, "\n".join(lines) + "\n")


def which() -> tuple[int, int] | None:
    """The database as a file: another one, or none, if the folder was deleted and made anew while the program runs.
    Windows does not allow that, and its numbers of files are not always given."""
    if os.name == "nt":
        return 0, 0
    try:
        st = os.stat(DATABASE)
        return st.st_dev, st.st_ino
    except OSError:
        return None


def session_made() -> int:
    """Changes when somebody signs in again."""
    try:
        return SESSION.stat().st_mtime_ns
    except FileNotFoundError:
        return 0


def _zone() -> str:
    try:
        from tzlocal import get_localzone_name
        return get_localzone_name() or "UTC"
    except Exception:  # noqa: BLE001 - of a computer without a zone, or with one nobody knows
        return "UTC"


_from_here: set[str] = set()     # names that load() has put into the environment


def load() -> None:
    """Settings for reader.config: the environment first, then the file, then DEFAULTS. Called again, it takes the file as
    it is now."""
    for name in _from_here:
        os.environ.pop(name, None)
    _from_here.clear()
    given = {k: v for k, v in settings().items() if v or k == "READ_FOLDERS"}
    for name, value in {**DEFAULTS, **given}.items():
        if name not in os.environ:
            os.environ[name] = value
            _from_here.add(name)
    if not os.environ.get("TZ_NAME"):
        os.environ["TZ_NAME"] = _zone()
        _from_here.add("TZ_NAME")
    os.environ.update({"TGR_LITE": "1", "SETTINGS_FILE": str(SETTINGS), "MEDIA_ROOT": str(MEDIA), "MEDIA_DIR": str(MEDIA / "acc_1"), "INTERNAL_BIND": "127.0.0.1",
                       "INTERNAL_TOKEN": secrets.token_urlsafe(32), "MCP_ORIGIN": ""})   # the last: of the server edition alone
