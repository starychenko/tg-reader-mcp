# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Settings the owner changes in the panel. .env gives the starting values; a row of the table "settings" wins over it.

Every service that uses them reads them again as it goes, so a change works within a minute or two, without a restart.
A process that serves one account calls load(), which puts them into cfg. One that serves several takes a copy from
values() for each piece of work: what is read for one account must not apply to another.
Keys of the recognition services live apart, in the table "secrets": the panel can write them but never read them back.
"""
import copy
import json
from dataclasses import dataclass

import asyncpg

from .config import Config, cfg
from .lang import tr
from .permits import plain

STT = {   # provider/model: name, dollars per hour of audio (official price lists, 18.12.2026)
    "elevenlabs/scribe_v3": ("ElevenLabs Scribe v3", 0.20),
    "elevenlabs/scribe_v2": ("ElevenLabs Scribe v2", 0.20),
    "openai/gpt-transcribe": ("OpenAI gpt-transcribe", 0.27),
    "groq/whisper-large-v3": ("Groq Whisper large v3", 0.111),
    "groq/whisper-large-v3-turbo": ("Groq Whisper large v3 turbo", 0.04),
}
IMG = {   # model: name, dollars per million tokens in and out
    "claude-haiku-5-5": ("Claude Haiku 5.5", 0.10, 0.50),
    "claude-sonnet-5-5": ("Claude Sonnet 5.5", 2.0, 10.0),
    "claude-opus-5-5": ("Claude Opus 5.5", 4.0, 20.0),
}
PROVIDERS = {"elevenlabs": "ElevenLabs", "openai": "OpenAI", "groq": "Groq", "anthropic": "Anthropic (Claude)"}
UNITS = {"": "", "$": "$", "год": "h", "хв": "min", "с": "s", "днів": "days", "ГБ": "GB", "МБ": "MB", "днів на місяць": "days a month"}
ENGLISH = {
    "stt_on": "Recognize voice messages",
    "stt_model": "Model for voice",
    "stt_round": "Round videos too",
    "stt_lang": "Language of voice",
    "stt_scope": "In which chats, voice",
    "stt_month_hours": "Limit a month, voice",
    "stt_old": "Old voice messages too",
    "img_on": "Recognize photos",
    "img_model": "Model for photos",
    "img_scope": "In which chats, photos",
    "img_month_usd": "Limit a month, photos",
    "img_old": "Old photos too",
    "alerts_on": "Send alerts",
    "alert_delay_min": "Wait for the owner's answer",
    "quiet_from": "Quiet from",
    "quiet_to": "Quiet until",
    "urgent_words": "Urgent words",
    "folders": "Folders saved",
    "work_folders": "Work folders",
    "text_retention_days": "Text of messages",
    "retention_days": "Files and photos",
    "backfill_days": "Read the history back",
    "media_max_gb": "Space for files",
    "media_max_mb": "Largest file",
    "poll_sec": "Look at the chats every",
    "regular_days": "Regular contact from",
    "stale_min": "Warn when the collector is silent",
}
SCOPE = {"all": "усі збережені чати", "work": "лише робочі папки"}


@dataclass(frozen=True)
class Setting:
    key: str                    # the attribute of config.Config
    label: str
    kind: str                   # bool | int | choice | words | folders
    help: str = ""
    lo: int = 0
    hi: int = 0
    unit: str = ""
    options: dict | None = None
    shrink: bool = False        # a smaller value deletes what is stored: the panel asks twice

    @property
    def name(self) -> str:
        """For the agent and the journal; the panel is in Ukrainian and takes label."""
        return self.label if cfg.lang == "uk" else ENGLISH[self.key]

    def takes(self) -> str:
        """The values it may have, for the agent."""
        if self.kind == "bool":
            return "true / false"
        if self.kind == "int":
            return f"{self.lo}..{self.hi} {self.unit if cfg.lang == "uk" else UNITS[self.unit]}".rstrip()
        if self.kind == "choice":
            return " / ".join(self.options)
        return tr("a list", "список")


def _price(v: float) -> str:
    return f"{v:.2f}".replace(".", ",")


GROUPS: list[tuple[str, str, list[Setting]]] = [
    ("voice", "Голосові", [
        Setting("stt_on", "Розпізнавати голосові", "bool", "Звук іде до вибраного сервісу, текст зберігається в базі і шукається."),
        Setting("stt_model", "Модель", "choice", options={k: f"{n}, {_price(p)} $ за годину" for k, (n, p) in STT.items()}),
        Setting("stt_round", "Відеокружечки теж", "bool"),
        Setting("stt_lang", "Мова", "choice", options={"auto": "визначати саму", "uk": "українська", "ru": "російська"}),
        Setting("stt_scope", "У яких чатах", "choice", options=SCOPE),
        Setting("stt_month_hours", "Ліміт на місяць", "int", "Після ліміту розпізнавання чекає наступного місяця.", 1, 200, "год"),
        Setting("stt_old", "Старі голосові теж", "bool", "Ті, чиї файли вже прибрано з сервера: завантажить з Telegram і розпізнає, коли впорається з новими."),
    ]),
    ("photo", "Фото", [
        Setting("img_on", "Розпізнавати фото", "bool", "Claude записує текст із фото і що на ньому."),
        Setting("img_model", "Модель", "choice", options={k: f"{n}, {_price(i)} / {_price(o)} $ за млн токенів" for k, (n, i, o) in IMG.items()}),
        Setting("img_scope", "У яких чатах", "choice", options=SCOPE),
        Setting("img_month_usd", "Ліміт на місяць", "int", "Після ліміту розпізнавання чекає наступного місяця.", 1, 100, "$"),
        Setting("img_old", "Старі фото теж", "bool", "Ті, чиї файли вже прибрано з сервера."),
    ]),
    ("alerts", "Термінові сповіщення", [
        Setting("alerts_on", "Надсилати сповіщення", "bool", "Бот пише тобі, якщо терміново, а ти не відповів. Який саме бот, задано на сервері у файлі .env (BOT_TOKEN)."),
        Setting("alert_delay_min", "Чекати твоєї відповіді", "int", "", 1, 240, "хв"),
        Setting("quiet_from", "Тиша з", "int", "", 0, 23, "год"),
        Setting("quiet_to", "Тиша до", "int", "", 0, 23, "год"),
        Setting("urgent_words", "Термінові слова", "words", "Через кому. Достатньо початку слова."),
    ]),
    ("store", "Що і скільки зберігати", [
        Setting("folders", "Папки, що зберігаються", "folders", "Усі чати цих папок Telegram зберігаються автоматично."),
        Setting("work_folders", "Робочі папки", "folders", "Для вкладки \"Робочі\" і вибору \"лише робочі папки\". Якщо не вибрано жодної - усі, що зберігаються."),
        Setting("text_retention_days", "Текст повідомлень", "int", "", 90, 1825, "днів", shrink=True),
        Setting("retention_days", "Файли і фото", "int", "", 7, 365, "днів", shrink=True),
        Setting("backfill_days", "Читати історію назад", "int", "Не далі, ніж зберігається текст.", 30, 1825, "днів"),
        Setting("media_max_gb", "Місце під файли", "int", "Коли місце закінчиться, найстаріші файли прибираються.", 1, 60, "ГБ", shrink=True),
        Setting("media_max_mb", "Найбільший файл", "int", "Більші не завантажуються.", 1, 50, "МБ"),
    ]),
    ("work", "Робота збирача", [
        Setting("poll_sec", "Перевіряти чати кожні", "int", "", 60, 900, "с"),
        Setting("regular_days", "Регулярне спілкування від", "int", "За цим правилом адмінка підказує, які особисті чати зберігати.", 2, 30, "днів на місяць"),
        Setting("stale_min", "Попередити, якщо збирач мовчить", "int", "", 5, 240, "хв"),
    ]),
]
SETTINGS = {s.key: s for _, _, items in GROUPS for s in items}
GROUP_OF = {s.key: gid for gid, _, items in GROUPS for s in items}
# what the light edition has no use for: it has neither recognition, nor alerts, nor the panel
SERVER_ONLY = {k for k, gid in GROUP_OF.items() if gid in ("voice", "photo", "alerts")} | {"work_folders", "regular_days", "stale_min"}
USER_GROUPS = {"voice", "photo", "alerts"}   # kept per user (user_settings); the rest belongs to the account (settings)
USER_KEYS = {s.key for gid, _, items in GROUPS if gid in USER_GROUPS for s in items}
DEFAULTS = {k: getattr(cfg, k) for k in SETTINGS}


def table_for(key: str) -> str:
    """The table that keeps a setting: user_settings for the user's groups, settings for the account's."""
    return "user_settings" if key in USER_KEYS else "settings"


def known() -> dict[str, Setting]:
    """The settings this edition has."""
    return {k: s for k, s in SETTINGS.items() if not (cfg.lite and k in SERVER_ONLY)}


def written(s: Setting, v) -> str:
    """A value in words, for the agent and for the owner."""
    return json.dumps(v, ensure_ascii=False) if s.kind in ("bool", "words", "folders") else str(v)


def guarded(s: Setting) -> bool:
    """Whether needs_owner() may say yes about it."""
    return s.shrink or s.key in USER_KEYS or s.key in ("work_folders", "folders")


def needs_owner(key: str, then, c: Config) -> bool:
    """Whether an agent may only ask for this change: it costs money or sends what people wrote to another service, deletes what
    is stored, or silences the alerts. c: the settings as they are now."""
    now = getattr(c, key)
    if key == "work_folders":   # what is recognized in them; none chosen: all of them
        return not (now and then and set(then) <= set(now))
    if key == "folders":   # these are then the ones whose voice messages and photos go to another service
        return not c.work_folders and not set(then) <= set(now) and (c.stt_on and c.stt_scope == "work" or c.img_on and c.img_scope == "work")
    if GROUP_OF[key] in ("voice", "photo"):
        return then is not False   # turning a thing off is the one harmless change here
    if key == "urgent_words":
        return bool(set(now) - set(then))
    if key == "alert_delay_min":
        return then > now
    return key in ("quiet_from", "quiet_to") or key == "alerts_on" and not then or SETTINGS[key].shrink and then < now


def work_folders(c: Config) -> list[str]:
    """The folders that count as work: the ones chosen for it, else all that are saved."""
    return c.work_folders or c.folders


def check(s: Setting, v, folders: list[str] | None = None):
    """The value as it is stored, or ValueError."""
    if s.kind == "bool" and isinstance(v, bool):
        return v
    if s.kind == "int" and isinstance(v, int) and not isinstance(v, bool) and s.lo <= v <= s.hi:
        return v
    if s.kind == "choice" and isinstance(v, str) and v in s.options:
        return v
    least = 0 if s.kind == "folders" else 1   # no folder: only the chats chosen one by one
    if s.kind in ("words", "folders") and isinstance(v, list) and least <= len(v) <= 40 and all(isinstance(x, str) for x in v):
        # a word with something unseen in it looks like the one the owner knows and finds nothing; a folder is called as Telegram calls it
        out = [plain(x) if s.kind == "words" else x.strip() for x in v]
        if all(0 < len(x) <= 60 for x in out) and (s.kind == "words" or folders is None or set(out) <= set(folders)):
            return [x.lower() for x in out] if s.kind == "words" else out
    limits = f" (від {s.lo} до {s.hi})" if s.kind == "int" else ""
    raise ValueError(f'"{s.label}": неправильне значення{limits}')


async def changed(con: asyncpg.Pool | asyncpg.Connection, wanted: dict) -> dict[str, tuple]:
    """What these values would change: key -> (now, then). ValueError: one of them is wrong."""
    now, folders = await values(con), json.loads(await con.fetchval("SELECT value FROM v_admin_state WHERE key = 'folders'") or "[]")
    out = {}
    for key, value in wanted.items():
        s, was = SETTINGS[key], getattr(now, key)   # a folder renamed or deleted in Telegram stays chosen until it is dropped
        value = check(s, value, folders + was if s.kind == "folders" else None)
        if value != was:
            out[key] = was, value
    text, files = (out[k][1] if k in out else getattr(now, k) for k in ("text_retention_days", "retention_days"))
    if text < files:
        raise ValueError(tr("the text must be kept no shorter than the files", "текст має зберігатися не менше, ніж файли"))
    return out


async def values(con: asyncpg.Pool | asyncpg.Connection) -> Config:
    """A copy of cfg with the settings of this connection's account and user; cfg itself stays as it is.
    A row that does not pass the check is ignored, a removed one goes back to .env."""
    rows = {}
    for table in ("settings", "user_settings"):   # a row in the table of the other level is ignored
        rows |= {r["key"]: r["value"] for r in await con.fetch(f"SELECT key, value FROM {table}") if table_for(r["key"]) == table}
    out = copy.deepcopy(cfg)   # lists too: none is shared with cfg or another caller
    for key, s in SETTINGS.items():
        value = copy.deepcopy(DEFAULTS[key])
        if key in rows:
            try:
                value = check(s, json.loads(rows[key]))
            except ValueError:
                pass
        setattr(out, key, value)
    out.text_retention_days = max(out.text_retention_days, out.retention_days)
    return out


async def load(con: asyncpg.Pool | asyncpg.Connection) -> None:
    """Put the settings into cfg, for a process that serves one account."""
    new = await values(con)
    for key in SETTINGS:
        setattr(cfg, key, getattr(new, key))
