# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import os
import re
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


# Telegram's own chats, never saved and never shown to an agent: login codes (777000, 42777), codes of other services
# ("Verification Codes", 489000), tokens of bots (@BotFather, 93372553)
SERVICE_CHATS = frozenset({777000, 42777, 489000, 93372553})


def _list(name: str, default: str = "") -> list[str]:
    return [x.strip() for x in os.environ.get(name, default).split(",") if x.strip()]


def _slots(name: str, default: str) -> list[str]:
    out = []
    for s in _list(name, default):
        h, m = s.split(":")
        out.append(f"{int(h):02d}:{int(m):02d}")  # "9:00" -> "09:00"; a typo fails at start, not silently
    return sorted(out)


# the errors below name the variable, never its value: a secret from the next line of .env may be there by mistake
WHERE = os.environ.get("SETTINGS_FILE", ".env")   # reader/lite has its own


def _one_of(name: str, default: str, known: tuple[str, ...]) -> str:
    value = os.environ.get(name, "").strip() or default
    if value not in known:
        raise ValueError(f"{name} must be one of {', '.join(known)}: look at {WHERE}")
    return value


def _zone(name: str, default: str) -> str:
    """Checked here: a wrong one stops deploy.sh (migrate --check) while the version in use still runs."""
    value = os.environ.get(name, "").strip() or default
    try:
        ZoneInfo(value)
        known = value != "localtime"   # not to Postgres
    except (ZoneInfoNotFoundError, ValueError, OSError):   # OSError: a folder of the zones, "Europe"
        known = False
    if not known:
        raise ValueError(f"{name} must be a time zone, such as Europe/Kyiv: look at {WHERE}")
    return value


LANG = _one_of("AGENT_LANG", "uk", ("en", "uk"))
WRITES = ("off", "self", "send")   # what agents may do in Telegram (reader/permits.py)


def _int(name: str, default: str = "0") -> int:
    try:
        return int(os.environ.get(name, default) or default)
    except ValueError:
        raise ValueError(f"{name} must be a number, look at {WHERE}") from None


def _token(name: str) -> str:
    """The one of .env.example is known to everybody: it is as good as none, and nothing works by it."""
    value = os.environ.get(name, "")
    return "" if value.startswith("generate-with") else value


def _mcp_origin() -> str:
    """As it is written, no tidying: the gateway takes it from .env by itself, and the clients compare it letter for letter."""
    value = os.environ.get("MCP_ORIGIN", "")
    if value and not re.fullmatch(r"https://[a-z0-9-]+(\.[a-z0-9-]+)*(:\d{1,5})?", value):
        raise ValueError(f"MCP_ORIGIN must be like https://tg-mcp.example.com, in small letters, with nothing after the name or the port: look at {WHERE}")
    if value and os.environ.get("ADMIN_ORIGIN", "https://").strip()[:8] != "https://":   # a service that has no use for it is not given it
        raise ValueError(f"MCP_ORIGIN needs ADMIN_ORIGIN, the https address of the panel, where the owner allows an app: look at {WHERE}")
    return value


@dataclass
class Config:
    lite: bool = os.environ.get("TGR_LITE", "") == "1"   # one process, SQLite, no panel: reader/lite sets it
    session_file: str = os.environ.get("SESSION_FILE", "/data/session")
    key_dir: str = os.environ.get("KEY_DIR", "/secrets")
    database_url: str = os.environ.get("DATABASE_URL", "")
    tg_api_id: int = _int("TG_API_ID")   # my.telegram.org: one application for every account
    tg_api_hash: str = os.environ.get("TG_API_HASH", "")
    # without these two: a setup older than the choice. A new one takes its own from .env.example
    lang: str = LANG   # of the tools and the bot (reader/lang.py)
    tz: str = _zone("TZ_NAME", "Europe/Kyiv")   # of every date shown, and of the days in queries
    agent_writes: str = _one_of("AGENT_WRITES", "off", WRITES)   # until the owner chooses it for an account
    # collector
    folders: list[str] = field(default_factory=lambda: _list("READ_FOLDERS", "Робота"))  # folders saved
    backfill_days: int = _int("BACKFILL_DAYS", "365")
    dialogs_min: int = _int("DIALOGS_MIN", "10")
    media_root: str = os.environ.get("MEDIA_ROOT", "/media")    # one folder acc_<id> per account
    media_dir: str = os.environ.get("MEDIA_DIR", "")            # the folder of the one account served (the collector sets it)
    media_max_mb: int = _int("MEDIA_MAX_MB", "50")
    media_max_gb: int = _int("MEDIA_MAX_GB", "30")
    internal_token: str = _token("INTERNAL_TOKEN")
    internal_bind: str = os.environ.get("INTERNAL_BIND", "0.0.0.0")
    internal_url: str = os.environ.get("INTERNAL_URL", "http://collector")   # no port
    # signing in from the panel
    connector_db_url: str = os.environ.get("CONNECTOR_DATABASE_URL", "")
    connector_token: str = _token("CONNECTOR_TOKEN")
    connector_bind: str = os.environ.get("CONNECTOR_BIND", "0.0.0.0")
    mcp_token: str = _token("MCP_TOKEN")
    # connecting by OAuth (reader/oauth.py): the public address of the agents. Empty: they come with mcp_token alone
    mcp_origin: str = _mcp_origin()
    courier_db_url: str = os.environ.get("COURIER_DATABASE_URL", "")
    mcp_db_url: str = os.environ.get("MCP_DATABASE_URL", "")
    indexer_db_url: str = os.environ.get("INDEXER_DATABASE_URL", "")
    sql_db_url: str = os.environ.get("SQL_DATABASE_URL", "")
    poll_sec: int = _int("POLL_SEC", "120")
    retention_days: int = _int("RETENTION_DAYS", "90")   # files and their parsed rows
    # message text is small (a year of all saved chats is tens of MB): kept longer than the files
    text_retention_days: int = max(_int("TEXT_RETENTION_DAYS", "365"),
                                   _int("RETENTION_DAYS", "90"))
    # digest (separate container: never sees the session)
    bot_token: str = os.environ.get("BOT_TOKEN", "")
    owner_id: int = _int("OWNER_ID")
    bot_buttons: bool = os.environ.get("BOT_BUTTONS", "") == "1"   # answers by a button: only if no other program listens to this bot
    admin_origin: str = os.environ.get("ADMIN_ORIGIN", "").strip().rstrip("/")   # the address of the panel, for a link
    anthropic_key: str = os.environ.get("ANTHROPIC_API_KEY", "")
    model: str = os.environ.get("DIGEST_MODEL", "claude-sonnet-5-5")
    effort: str = os.environ.get("DIGEST_EFFORT", "low")
    digest_times: list[str] = field(default_factory=lambda: _slots("DIGEST_TIMES", "09:00,14:00"))
    digest_days: list[int] = field(default_factory=lambda: [int(x) for x in _list("DIGEST_DAYS", "1,2,3,4,5")])
    my_aliases: list[str] = field(default_factory=lambda: _list("MY_ALIASES"))
    max_window_h: int = _int("MAX_WINDOW_H", "72")
    item_ttl_days: int = _int("ITEM_TTL_DAYS", "7")
    stale_min: int = _int("STALE_MIN", "15")
    # the panel: which folders are work ones; from how many days a month a personal chat is "regular"
    work_folders: list[str] = field(default_factory=lambda: _list("WORK_FOLDERS"))   # empty: settings.work_folders()
    regular_days: int = 8
    # urgent alerts
    alerts_on: bool = True
    alert_delay_min: int = _int("ALERT_DELAY_MIN", "10")
    quiet_from: int = _int("QUIET_FROM", "21")
    quiet_to: int = _int("QUIET_TO", "8")
    urgent_words: list[str] = field(default_factory=lambda: _list(
        "URGENT_WORDS", ("urgent,immediately,right away,by end of day,by the end of the day,by eod," if LANG == "en" else "") +
        "термінов,срочн,негайно,asap,горить,горит,сьогодні до,сегодня до,до кінця дня,до конца дня"))
    # recognition of voice messages and photos: off until the owner turns it on in the panel (settings.py)
    recognizer_db_url: str = os.environ.get("RECOGNIZER_DATABASE_URL", "")
    stt_on: bool = False
    stt_model: str = "elevenlabs/scribe_v3"
    stt_round: bool = True
    stt_lang: str = "auto"
    stt_scope: str = "all"
    stt_month_hours: int = 4      # under the free 4.5 hours of ElevenLabs
    stt_old: bool = False
    img_on: bool = False
    img_model: str = "claude-haiku-5-5"
    img_scope: str = "work"
    img_month_usd: int = 2
    img_old: bool = False


cfg = Config()


def internal_port(account_id: int) -> int:
    """Where the collector process of the account serves live reads: one container, one port per account."""
    return 8080 + account_id
