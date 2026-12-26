# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Settings the owner changes in the panel. .env gives the starting values; a row of the table "settings" wins over it.

Every service that uses them reads them again as it goes, so a change works within a minute or two, without a restart.
A process that serves one account calls load(), which puts them into cfg. One that serves several takes a copy from
values() for each piece of work: what is read for one account must not apply to another.
Keys of the recognition services live apart, in the table "secrets": the panel can write them but never read them back.
"""
import copy
import json
import re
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
if cfg.lite:   # on the server nothing that recognizes is signed in to Telegram
    STT = {"telegram/premium": ("Telegram", 0.0)} | STT
IMG = {   # model: name, dollars per million tokens in and out
    "claude-haiku-5-5": ("Claude Haiku 5.5", 0.10, 0.50),
    "claude-sonnet-5-5": ("Claude Sonnet 5.5", 2.0, 10.0),
    "claude-opus-5-5": ("Claude Opus 5.5", 4.0, 20.0),
}
KEY_RE = re.compile(r"[A-Za-z0-9_.-]{20,300}")   # what the key of a service looks like
PROVIDERS = {"elevenlabs": "ElevenLabs", "openai": "OpenAI", "groq": "Groq", "anthropic": "Anthropic (Claude)"}
SCOPE = {"all": tr("all the saved chats", "усі збережені чати"), "work": tr("only the work folders", "лише робочі папки")}


@dataclass(frozen=True)
class Setting:
    key: str                    # the attribute of config.Config
    label: str                  # the journal and the agent show it without its group
    kind: str                   # bool | int | choice | words | folders
    help: str = ""
    lo: int = 0
    hi: int = 0
    unit: str = ""
    options: dict | None = None
    shrink: bool = False        # a smaller value deletes what is stored: the panel asks twice

    def takes(self) -> str:
        """The values it may have, for the agent."""
        if self.kind == "bool":
            return "true / false"
        if self.kind == "int":
            return f"{self.lo}..{self.hi} {self.unit}".rstrip()
        if self.kind == "choice":
            return " / ".join(self.options)
        return tr("a list", "список")


def _price(v: float) -> str:
    return f"{v:.2f}" if cfg.lang == "en" else f"{v:.2f}".replace(".", ",")


PAST_LIMIT = tr("Past the limit recognition waits for the next month.", "Після ліміту розпізнавання чекає наступного місяця.")
GROUPS: list[tuple[str, str, list[Setting]]] = [
    ("voice", tr("Voice messages", "Голосові"), [
        Setting("stt_on", tr("Recognize voice messages", "Розпізнавати голосові"), "bool",
                tr("The audio goes to the service you choose, the text is kept in the database and can be searched.",
                   "Звук іде до вибраного сервісу, текст зберігається в базі і шукається.")),
        Setting("stt_model", tr("Voice model", "Модель"), "choice",
                options={k: tr(f"{n}, ${_price(p)} an hour", f"{n}, {_price(p)} $ за годину") for k, (n, p) in STT.items()}),
        Setting("stt_round", tr("Recognize round videos too", "Відеокружечки теж"), "bool"),
        Setting("stt_lang", tr("Voice language", "Мова"), "choice",
                options={"auto": tr("detect it", "визначати саму"), "uk": tr("Ukrainian", "українська"), "ru": tr("Russian", "російська")}),
        Setting("stt_scope", tr("Recognize voice in", "У яких чатах"), "choice", options=SCOPE),
        Setting("stt_month_hours", tr("Voice limit per month", "Ліміт на місяць"), "int", PAST_LIMIT, 1, 200, tr("h", "год")),
        Setting("stt_old", tr("Old voice messages too", "Старі голосові теж"), "bool",
                tr("Those whose files are no longer on the server: they are downloaded from Telegram and recognized once the new ones are done.",
                   "Ті, чиї файли вже прибрано з сервера: завантажить з Telegram і розпізнає, коли впорається з новими.")),
    ]),
    ("photo", tr("Photos", "Фото"), [
        Setting("img_on", tr("Recognize photos", "Розпізнавати фото"), "bool",
                tr("Claude writes down the text in a photo and what is in it.", "Claude записує текст із фото і що на ньому.")),
        Setting("img_model", tr("Photo model", "Модель"), "choice",
                options={k: tr(f"{n}, ${_price(i)} / ${_price(o)} per million tokens", f"{n}, {_price(i)} / {_price(o)} $ за млн токенів")
                         for k, (n, i, o) in IMG.items()}),
        Setting("img_scope", tr("Recognize photos in", "У яких чатах"), "choice", options=SCOPE),
        Setting("img_month_usd", tr("Photo limit per month", "Ліміт на місяць"), "int", PAST_LIMIT, 1, 100, "$"),
        Setting("img_old", tr("Old photos too", "Старі фото теж"), "bool",
                tr("Those whose files are no longer on the server.", "Ті, чиї файли вже прибрано з сервера.")),
    ]),
    ("alerts", tr("Urgent alerts", "Термінові сповіщення"), [
        Setting("alerts_on", tr("Send alerts", "Надсилати сповіщення"), "bool",
                tr("The bot writes to you if it is urgent and you have not answered. Which bot it is, is set on the server in the file .env (BOT_TOKEN).",
                   "Бот пише тобі, якщо терміново, а ти не відповів. Який саме бот, задано на сервері у файлі .env (BOT_TOKEN).")),
        Setting("alert_delay_min", tr("Wait for an answer before an alert", "Чекати твоєї відповіді"), "int", "", 1, 240, tr("min", "хв")),
        Setting("quiet_from", tr("Quiet from", "Тиша з"), "int", "", 0, 23, tr("h", "год")),
        Setting("quiet_to", tr("Quiet until", "Тиша до"), "int", "", 0, 23, tr("h", "год")),
        Setting("urgent_words", tr("Urgent words", "Термінові слова"), "words",
                tr("Separated by commas. The beginning of a word is enough.", "Через кому. Достатньо початку слова.")),
    ]),
    ("store", tr("What to save and for how long", "Що і скільки зберігати"), [
        Setting("folders", tr("Folders that are saved", "Папки, що зберігаються"), "folders",
                tr("All the chats of these Telegram folders are saved automatically.", "Усі чати цих папок Telegram зберігаються автоматично.")),
        Setting("work_folders", tr("Work folders", "Робочі папки"), "folders",
                tr("For the tab \"Work\" and the choice \"only the work folders\". If none is chosen: all that are saved.",
                   "Для вкладки \"Робочі\" і вибору \"лише робочі папки\". Якщо не вибрано жодної - усі, що зберігаються.")),
        Setting("text_retention_days", tr("Storage time of messages", "Текст повідомлень"), "int", "", 90, 1825, tr("days", "днів"), shrink=True),
        Setting("retention_days", tr("Storage time of files and photos", "Файли і фото"), "int", "", 7, 365, tr("days", "днів"), shrink=True),
        Setting("backfill_days", tr("Read the history back", "Читати історію назад"), "int",
                tr("No further than messages are kept.", "Не далі, ніж зберігається текст."), 30, 1825, tr("days", "днів")),
        Setting("media_max_gb", tr("Space for files", "Місце під файли"), "int",
                tr("When the space runs out, the oldest files are removed.", "Коли місце закінчиться, найстаріші файли прибираються."),
                1, 60, tr("GB", "ГБ"), shrink=True),
        Setting("media_max_mb", tr("Largest file", "Найбільший файл"), "int",
                tr("Larger ones are not downloaded.", "Більші не завантажуються."), 1, 50, tr("MB", "МБ")),
    ]),
    ("work", tr("Work of the collector", "Робота збирача"), [
        Setting("poll_sec", tr("Check the chats every", "Перевіряти чати кожні"), "int", "", 60, 900, tr("s", "с")),
        Setting("regular_days", tr("Regular contact from", "Регулярне спілкування від"), "int",
                tr("By this rule the panel suggests which private chats to save.", "За цим правилом адмінка підказує, які особисті чати зберігати."),
                2, 30, tr("days a month", "днів на місяць")),
        Setting("stale_min", tr("Warn if the collector is silent for", "Попередити, якщо збирач мовчить"), "int", "", 5, 240, tr("min", "хв")),
    ]),
]
SETTINGS = {s.key: s for _, _, items in GROUPS for s in items}
GROUP_OF = {s.key: gid for gid, _, items in GROUPS for s in items}
# what the agent cannot look at or ask for in the light edition: it has neither photos as text, nor alerts, nor the panel, and voice
# is turned on by the owner alone, in a terminal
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
    if key == "folders":   # voice messages and photos of one more go to another service: by "all the saved chats", or as a work folder
        reach = {scope for on, scope in ((c.stt_on, c.stt_scope), (c.img_on, c.img_scope)) if on}
        return not set(then) <= set(now) and ("all" in reach or "work" in reach and not c.work_folders)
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
    limits = tr(f" (from {s.lo} to {s.hi})", f" (від {s.lo} до {s.hi})") if s.kind == "int" else ""
    raise ValueError(tr(f'"{s.label}": the value is wrong{limits}', f'"{s.label}": неправильне значення{limits}'))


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
