# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The Telegram session of an account: kept sealed in core.sessions, unsealed only where the private key is."""
import base64
import binascii
import hashlib
import logging
import re
import struct
from pathlib import Path

from telethon.sessions import StringSession

from .common import alert_key, raise_alert, sent_key, set_state
from .crypto import NO_KEY, CryptoError, key_id, seal, unseal
from .lang import tr

log = logging.getLogger("reader.sessions")

# each in both languages: the one in the database may be of before AGENT_LANG was changed (solved)
NO_KEY_ALERT = ("The chat reader cannot open the Telegram session: the key is missing or is another one (secrets/master.key).",
                "Читач чатів не може розшифрувати сесію Telegram: немає ключа або він інший (secrets/master.key).")
BAD_FILE_ALERT = ("The file of the Telegram session (session.sealed) is damaged or sealed with another key: "
                  "it was not taken, the previous session is kept.",
                  "Файл сесії Telegram (session.sealed) пошкоджено або запечатаний іншим ключем: "
                  "його не прийнято, попередню сесію збережено.")
BAD_PLAIN_ALERT = ("The file of the Telegram session (session) is damaged: it was not taken. "
                   'Sign in again in the panel, on the page of accounts.',
                   "Файл сесії Telegram (session) пошкоджено: його не прийнято. "
                   'Потрібен новий вхід: панель, Акаунти, "Увійти знову".')
UNREADABLE_ALERT = ("The file of the Telegram session in the folder data cannot be read. Until it is mended or taken away, "
                    "new sign-ins from the panel wait.",
                    "Файл сесії Telegram у теці data не читається. Поки його не виправлено або не прибрано, "
                    "нові входи з панелі чекають.")
TOKEN = re.compile(r"v1:([0-9a-f]{8}):([A-Za-z0-9+/]+={0,2})")


class FileUnreadable(Exception):
    """A session file is there but cannot be read: whether it is newer than the stored session is unknown."""


def _read(path: Path) -> bytes | None:
    """None: no such file. Not is_file(): it answers False when the folder is closed to us, too."""
    try:
        return path.read_bytes()
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return None
    except OSError as e:
        raise FileUnreadable(f"{path.name}: {type(e).__name__}") from None


def _valid_token(raw: bytes, public_path: Path) -> str | None:
    """The token text when raw has the v1:<key_id>:<base64> shape (and the key id of master.pub, if readable)."""
    try:
        text = raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None
    m = TOKEN.fullmatch(text)
    if not m:
        return None
    try:
        base64.b64decode(m.group(2), validate=True)
        pub = Path(public_path).read_text().strip()
    except binascii.Error:
        return None
    except (OSError, UnicodeDecodeError):
        return text   # no public key to compare with: the shape is all that can be checked
    try:
        return text if key_id(pub) == m.group(1) else None
    except (binascii.Error, ValueError):
        return text


def usable(session: bytes) -> bool:
    """Whether Telethon can work with it. Never says why: the errors may quote the session."""
    try:
        return StringSession(session.decode("utf-8")).auth_key is not None   # empty text is an empty session
    except (ValueError, struct.error):   # not text, not base64, another length
        return False


def _opens(token: str, private_path: Path | None) -> bool:
    """False when the private key is readable and the token does not unseal to a Telethon session with it.
    Without a readable key only the shape was checked: True."""
    if private_path is None:
        return True
    try:
        return usable(unseal(token, private_path))
    except CryptoError as e:
        return str(e) == NO_KEY


async def import_files(con, account_id: int, data_dir: Path, public_path: Path,
                       private_path: Path | None = None) -> str:
    """session.sealed whose sha256 differs from the stored one replaces the row, but only when it is a sealed token
    (and, with private_path readable, unseals to a Telethon session); the legacy plain `session` file is sealed and stored only
    when there is no row yet (its source_sha stays empty), and only when Telethon can work with it.
    Returns "sealed", "legacy", "none", or "invalid" (a bad file: the row untouched). FileUnreadable goes up."""
    data_dir = Path(data_dir)
    row = await con.fetchrow("SELECT source_sha FROM core.sessions WHERE account_id = $1", account_id)
    raw = _read(data_dir / "session.sealed")
    if raw is not None:
        sha = hashlib.sha256(raw).hexdigest()
        if not row or row["source_sha"] != sha:
            token = _valid_token(raw, public_path)
            if token is None or not _opens(token, private_path):
                log.error("session.sealed of account %s is not a valid sealed token: ignored", account_id)
                await _alert_once(con, "session:bad_file", sha, BAD_FILE_ALERT, "file")
                return "invalid"
            await store(con, account_id, token, sha)
            await logged_in_again(con)
            await solved(con, BAD_FILE_ALERT, "file")
            await set_state(con, "session:bad_file", "")   # should the same bad one come back, that is said again
            return "sealed"
    if not row:
        plain = (_read(data_dir / "session") or b"").strip()
        if plain:
            if not usable(plain):   # stored, it would stop the account's process on every start and hide a repaired file
                log.error("the session file of account %s holds no session: ignored", account_id)
                # "key": it asks for a new sign-in, so one makes it outdated
                await _alert_once(con, "session:bad_plain", hashlib.sha256(plain).hexdigest(), BAD_PLAIN_ALERT, "key")
                return "invalid"
            await store(con, account_id, seal(plain, public_path), "")
            return "legacy"
    return "none"


async def _alert_once(con, mark: str, sha: str, texts: tuple[str, str], kind: str) -> None:
    """Once for each content of the file, not on every start. A mark for each file: two bad ones do not take turns."""
    if await con.fetchval("SELECT value FROM state WHERE key = $1", mark) != sha:
        await solved(con, texts, kind)   # that of an earlier file: this one is news
        await raise_alert(con, tr(*texts), kind)
        await set_state(con, mark, sha)


async def store(con, account_id: int, sealed: str, sha: str | None = None) -> None:
    """sha is that of the file the session came from. None (a login in the panel) keeps the previous one, so that the
    file already imported is not imported again over the new session."""
    await con.execute(
        "INSERT INTO core.sessions (account_id, sealed, source_sha) VALUES ($1, $2, coalesce($3, '')) "
        "ON CONFLICT (account_id) DO UPDATE SET sealed = EXCLUDED.sealed, "
        "source_sha = coalesce($3, core.sessions.source_sha), updated_at = now()", account_id, sealed, sha)


async def load_session(con, account_id: int, private_path: Path) -> str | None:
    """The Telethon string session, or None when the account has none. CryptoError: no key, wrong key, damaged."""
    sealed = await con.fetchval("SELECT sealed FROM core.sessions WHERE account_id = $1", account_id)
    if not sealed:
        return None
    return unseal(sealed, private_path).decode("utf-8")


async def import_or_alert(pool, account_id: int, data_dir: Path, key_dir: Path) -> bool:
    """The supervisor's half: import the files before the children start. True when a key or file alert is raised.
    FileUnreadable goes up after its alert."""
    try:
        got = await import_files(pool, account_id, data_dir, Path(key_dir) / "master.pub", Path(key_dir) / "master.key")
        await solved(pool, UNREADABLE_ALERT, "file")
        return got == "invalid"
    except CryptoError as e:
        log.error("cannot seal the session file: %s", e)
        await raise_alert(pool, tr(*NO_KEY_ALERT), "key")
        return True
    except FileUnreadable:
        await alert_if_quiet(pool, tr(*UNREADABLE_ALERT), "file")
        raise


async def _standing_alert(pool, *kinds: str) -> bool:
    """Whether an alert of one of these kinds is not delivered yet."""
    return await pool.fetchval("SELECT EXISTS (SELECT 1 FROM state WHERE key = ANY($1) AND value <> '')",
                               [alert_key(k) for k in kinds])


async def alert_if_quiet(pool, text: str, kind: str) -> None:
    """For what is found again every few seconds: it must not push out an alert of its kind not delivered yet."""
    if not await _standing_alert(pool, kind):
        await raise_alert(pool, text, kind)


async def clear_login_alert(pool) -> None:
    """After a successful login an old login or key alert is no longer true; a rejected session.sealed still is
    (the old session works, the new file is bad): that alert stays until the notifier has delivered it."""
    await pool.execute("UPDATE state SET value = '', updated_at = now() WHERE key = ANY($1) AND value <> ''",
                       [alert_key("login"), alert_key("key")])


async def logged_in_again(con) -> None:
    """The owner has given this account a new session: should it be lost too, that is news, not the alert he already had
    within 12 hours. Not for every start of the process: one that fails over and over would alert each time."""
    await clear_login_alert(con)
    await con.execute("DELETE FROM state WHERE key LIKE 'alert:sent:login:%' OR key LIKE 'alert:sent:key:%'")


async def solved(con, texts: tuple[str, str], kind: str) -> None:
    """What this alert says is over: not delivered yet, it is no longer true, and the next one is news, not the alert the
    owner already had within 12 hours."""
    await con.execute("UPDATE state SET value = '', updated_at = now() WHERE key = $1 AND value = ANY($2)", alert_key(kind), list(texts))
    await con.execute("DELETE FROM state WHERE key = ANY($1)", [sent_key(t, kind) for t in texts])


async def open_session(pool, account_id: int, key_dir: Path) -> tuple[str | None, bool]:
    """The child's half: (session, alerted). alerted means a key or file alert stands (raised here or by the
    supervisor's import), which the generic "not logged in" alert must not overwrite."""
    try:
        session = await load_session(pool, account_id, Path(key_dir) / "master.key")
    except CryptoError as e:
        log.error("cannot unseal the session of account %s: %s", account_id, e)
        await raise_alert(pool, tr(*NO_KEY_ALERT), "key")
        return None, True
    if session is None:
        return None, await _standing_alert(pool, "key", "file")
    await solved(pool, NO_KEY_ALERT, "key")   # the key works. Once it is put back nobody has to log in again
    return session, False
