# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The agent's sql on SQLite. There are no roles here: what a query may read is decided for every table and column of it
by SQLite's authorizer, on a connection made for this one query.

The views have two halves. The agent knows the outer one, v_messages; it reads the inner one, whose name is made up anew for
every query, and only the inner one may read the tables. The authorizer is told the name of the view a table is read in,
and to it WITH v_messages AS (SELECT * FROM messages) looks like the view: that is why the name has to be a secret. The file
is attached under a secret name too: of a table none of whose columns is needed (SELECT count(*)) the authorizer is told
only that name, as the query wrote it."""
import asyncio
import json
import math
import re
import secrets
import sqlite3
import time
from decimal import Decimal
from itertools import islice
from pathlib import Path
from zoneinfo import ZoneInfo

from .. import schema
from ..config import cfg
from ..docs import col_index
from ..lang import tr
from .db import EPOCH
from .functions import like, register
from .store import CHOSEN
from .translate import translate

SECONDS = 30.0
ROWS, COLUMNS = 500, 60
CELL = 4300            # characters of one value; the answer shows fewer and says that it was cut
BIGGEST = 2_000_000    # bytes of one value inside a query: instr() of two such ones takes seconds, and nothing stops it
STEPS = 500            # of SQLite between two looks at the clock: one may handle a value of BIGGEST
PATTERN = 500          # characters of a LIKE: it is compared in Python, where nobody can stop it
_QUOTED = re.compile(r"'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|--[^\n]*|/\*.*?(?:\*/|$)", re.S)
_SKIP = re.compile(r"(?:\s+|--[^\n]*(?:\n|$)|/\*.*?(?:\*/|$))*", re.S)

# FILE stands for the name the database is attached under
_OPEN = "c.enabled AND " + translate(schema.visible("c.id", at="FILE.")).sql
_ANY = "NOT EXISTS (SELECT 1 FROM FILE.chosen_only)"   # as in reader/schema.py
VIEWS = {
    "v_messages": f"""SELECT m.chat_id, c.title AS chat, m.msg_id, local(m.date) AS date, m.sender_id, m.sender_name, m.mentioned, m.text, m.media,
        m.reply_to, m.topic_id, t.title AS topic, m.fwd_from, CASE WHEN NOT m.edit_hide THEN local(m.edited_at) END AS edited_at, m.out, m.media_kind, m.media_size,
        m.media_status, m.media_name, m.recognized, m.links, m.quote, m.reactions
        FROM FILE.messages m JOIN FILE.chats c ON c.id = m.chat_id AND {_OPEN}
        LEFT JOIN FILE.topics t ON t.chat_id = m.chat_id AND t.topic_id = m.topic_id WHERE NOT m.deleted""",
    "v_chats": f"SELECT c.id, c.title, c.kind FROM FILE.chats c WHERE {_OPEN}",
    "v_dialogs": f"""SELECT d.id, d.title, d.kind, d.username, d.folders, local(d.last_date) AS last_date, d.unread, d.archived,
        coalesce(c.enabled, 0) AS saved, r.mode AS rule FROM FILE.dialogs d LEFT JOIN FILE.chats c ON c.id = d.id
        LEFT JOIN FILE.chat_rules r ON r.chat_id = d.id WHERE {translate(schema.visible("d.id", at="FILE.")).sql}""",
    "v_directory": """SELECT d.id, coalesce(d.person_id, p.id) AS person_id, d.username, d.name, d.role,
        (SELECT json_group_array(x.name) FROM (SELECT g.name FROM FILE.people_group_members m JOIN FILE.people_groups g ON g.id = m.group_id
            WHERE m.directory_id = d.id ORDER BY g.key) x) AS groups, d.team, d.alert, d.note
        FROM FILE.directory d LEFT JOIN (SELECT e.id AS entry, min(k.id) AS id FROM FILE.directory e JOIN FILE.people k
            ON lower(k.username) = lower(e.username) GROUP BY e.id HAVING count(*) = 1) p
        ON p.entry = d.id AND NOT EXISTS (SELECT 1 FROM FILE.directory o WHERE o.person_id = p.id)""",
    "v_decisions": f"""SELECT d.id, d.decided_on, d.topic, d.text, d.who, d.chat_id, d.msg_id, d.status, d.note, local(d.created_at) AS created_at
        FROM FILE.decisions d WHERE d.chat_id IS NULL OR {translate(schema.visible("d.chat_id", "d.account_id", "FILE.")).sql}""",
    "v_files": f"""SELECT f.chat_id, c.title AS chat, f.msg_id, local(m.date) AS date, m.sender_name, f.name, f.kind, f.sheets, f.rows, f.cut, f.notes, f.error
        FROM FILE.doc_files f JOIN FILE.messages m ON m.chat_id = f.chat_id AND m.msg_id = f.msg_id JOIN FILE.chats c ON c.id = f.chat_id AND {_OPEN}
        WHERE NOT m.deleted""",
    "v_doc_rows": f"""SELECT r.chat_id, c.title AS chat, r.msg_id, local(m.date) AS date, f.name AS file, r.sheet + 1 AS sheet_no,
        json_extract(f.sheets, '$[' || r.sheet || '].name') AS sheet, r.row_num, r.cells, r.line,
        coalesce(json_extract(f.sheets, '$[' || r.sheet || '].header_row'), 0) AS header_row,
        coalesce(json_extract(f.sheets, '$[' || r.sheet || '].header'), '[]') AS hdr
        FROM FILE.doc_rows r JOIN FILE.doc_files f ON f.chat_id = r.chat_id AND f.msg_id = r.msg_id
        JOIN FILE.messages m ON m.chat_id = r.chat_id AND m.msg_id = r.msg_id JOIN FILE.chats c ON c.id = r.chat_id AND {_OPEN}
        WHERE NOT m.deleted""",
    "v_tool_calls": f"""SELECT id, local(at) AS at, tool, CASE WHEN {_ANY} THEN args END AS args, ms, chars, CASE WHEN {_ANY} THEN head END AS head,
        CASE WHEN {_ANY} THEN tail END AS tail, CASE WHEN {_ANY} THEN error END AS error FROM FILE.tool_calls"""}
TOLD = ("""Any SELECT, read-only, for counts and summaries. The database is SQLite. Views:
    v_messages (chat_id, chat, msg_id, date, sender_id, sender_name, mentioned, text, media, reply_to, topic_id,
    topic: the title of the forum topic, fwd_from, edited_at, out, media_kind, media_size, media_status, media_name,
    recognized: words of a voice message, links: lines "<address> <words>", quote, reactions: JSON [{"emoji", "count", "mine", "by": [{"id", "name"}]}]),
    v_chats, v_dialogs, v_directory (groups: of people, not chats, a JSON list), v_decisions; v_tool_calls: the log of tool calls (at, tool, args,
    ms, chars, head/tail of the answer, error);
    files: v_files (chat_id, chat, msg_id, date, sender_name, name, kind, sheets: JSON, rows, cut, notes, error),
    v_doc_rows (chat_id, chat, msg_id, date, file, sheet_no from 1, sheet, row_num: the row in the file,
    cells: a JSON list, one cell is cell(cells, 'A') or cell(cells, 1), line: the cells joined with " | ",
    header_row: the header row (0 if it was not found), hdr: the header, a JSON list too).
    Cells are text: compare and add them as numbers only through num(cell(cells, 'D')) (NULL if it is not one, for "$5" too;
    a single comma is the decimal one). num() is a floating-point number: two of them are the same if round(a - b, 2) = 0. So where "1,234" is a thousand, or a currency sign stands in front: num(translate(cell(cells, 'D'), '$€£,', '')). Dates (those of Excel cells
    are written 17.12.2026): dt(cell(cells, 'B')) reads that and 2026-12-17. Leave out the header (row_num <= header_row)
    and the rows of totals. Example: SELECT cell(cells, 'B') AS city, sum(num(cell(cells, 'D'))) FROM v_doc_rows
    WHERE chat_id = -100123 AND msg_id = 123 AND row_num > header_row AND cell(cells, 'A') LIKE '%watch%'
    GROUP BY 1. LIKE takes no notice of the case. Dates are text in the time zone {tz}, "2026-12-17 14:30:00": date(date),
    strftime('%Y-%m', date), date >= date(now(), '-7 day'); now() is the present moment in the same zone.
    Up to 500 rows in the answer, 30 s per query.""",
    """Довільний SELECT лише на читання - для підрахунків і зведень. База - SQLite. Views:
    v_messages (chat_id, chat, msg_id, date, sender_id, sender_name, mentioned, text, media, reply_to, topic_id,
    topic: назва теми форуму, fwd_from, edited_at, out, media_kind, media_size, media_status, media_name,
    recognized: слова голосового, links: рядки "<адреса> <слова>", quote: цитата, reactions: JSON [{"emoji", "count", "mine", "by": [{"id", "name"}]}]),
    v_chats, v_dialogs, v_directory (groups: людей, не чатів, список JSON), v_decisions; v_tool_calls: журнал викликів інструментів (at, tool, args,
    ms, chars, head/tail відповіді, error);
    файли: v_files (chat_id, chat, msg_id, date, sender_name, name, kind, sheets: JSON, rows, cut, notes, error),
    v_doc_rows (chat_id, chat, msg_id, date, file, sheet_no від 1, sheet, row_num: номер рядка у файлі,
    cells: список JSON, одна клітинка - cell(cells, 'A') або cell(cells, 1), line: клітинки через " | ",
    header_row: рядок заголовка (0, якщо не знайдено), hdr: заголовок, теж список JSON).
    Клітинки - текст: порівнюй і додавай їх як числа лише через num(cell(cells, 'D')) (NULL, якщо не число, для "$5" теж;
    одна кома - десяткова). num() - число з рухомою комою: два однакові, якщо round(a - b, 2) = 0. Тож де "1,234" - тисяча або попереду стоїть знак валюти: num(translate(cell(cells, 'D'), '$€£,', '')).
    Дати (в Excel вони пишуться як 17.12.2026): dt(cell(cells, 'B')) читає і так, і 2026-12-17. Рядок заголовка й підсумки
    теж тут: відсікай row_num <= header_row і рядки "Разом"/"Итого". Приклад: SELECT cell(cells, 'B') AS city,
    sum(num(cell(cells, 'D'))) FROM v_doc_rows WHERE chat_id = -100123 AND msg_id = 123 AND row_num > header_row
    AND cell(cells, 'A') LIKE '%годинник%' GROUP BY 1. LIKE не зважає на регістр. Дати - текст у часовому поясі {tz},
    "2026-12-17 14:30:00": date(date), strftime('%Y-%m', date), date >= date(now(), '-7 day'); now() - поточний момент у тому ж поясі.
    До 500 рядків відповіді, 30 с на запит.""")


class Refused(ValueError):
    """The text is for the agent."""


class SQLiteError(Refused):
    """The words are SQLite's own: they may quote a value of the query, a part of a message."""


# ---------- what Postgres refuses or reads rightly, and SQLite answers with something wrong ----------
_ARGS = r"\s*\((?:[^()]|\((?:[^()]|\([^()]*\))*\))*"           # of a function, without the last bracket
_CELL, _COMPARED = rf"\bcell{_ARGS}\)", r"(?:<>|!=|[<>]=?|==?)"
_DATE = r"\b(?:date|edited_at|last_date|created_at|decided_on|at)\b"
_MISTAKES = (
    (r"\w\[\s*\d+\s*\]",      # to SQLite [2] is a name: the whole list would come under it
     tr("there are no arrays here: one cell is cell(cells, 2) or cell(cells, 'B')",
        "масивів тут немає: одна клітинка - cell(cells, 2) або cell(cells, 'B')")),
    (rf"\bCAST\s*\(\s*{_CELL}\s*AS\s+(?:INT|BIGINT|REAL|NUM|DEC|FLOAT|DOUBLE)|\b(?:round|abs|ceil|ceiling|floor)\s*\(\s*{_CELL}"
     rf"|{_CELL}\s*(?:[*/%+]|-(?!>)|(?:{_COMPARED}|(?:NOT\s+)?(?:BETWEEN|IN\s*\())\s*[-+]?[\d.])|[*/%+-]\s*{_CELL}|(?<![\w.])\d[\d.]*\s*{_COMPARED}\s*{_CELL}",
     tr("a cell is a text, and SQLite takes \"1 234,50\" for 1: as a number it is num(cell(cells, 'B'))",
        "клітинка - це текст, і SQLite прочитає \"1 234,50\" як 1: число - це num(cell(cells, 'B'))")),
    (rf"\b(?:date|time|datetime|julianday|unixepoch|strftime|timediff){_ARGS}'[nz]'|\b(?:date|time|datetime|julianday|unixepoch)\s*\(\s*\)|\bCURRENT_(?:DATE|TIME|TIMESTAMP)\b",
     tr(f"'now', CURRENT_DATE and 'localtime' go by UTC, and the dates here are in {cfg.tz} already: now(), date(now()), datetime(now(), '-2 hours')",
        f"'now', CURRENT_DATE і 'localtime' рахують від UTC, а дати тут уже в поясі {cfg.tz}: now(), date(now()), datetime(now(), '-2 hours')")),
    (rf"(?:{_DATE}|\bdate{_ARGS}\))\s*(?:{_COMPARED}|(?:NOT\s+)?BETWEEN)\s*'d'|'d'\s*{_COMPARED}\s*(?:\w+\.)?{_DATE}",
     tr("dates are texts here, compared letter by letter: write them as '2026-12-17' or '2026-12-17 14:30:00' (a cell of a file: dt(cell(cells, 'B')))",
        "дати тут - текст і порівнюються посимвольно: пиши їх як '2026-12-17' або '2026-12-17 14:30:00' (клітинка файлу: dt(cell(cells, 'B')))")))
_MISTAKES = [(re.compile(rx, re.I), told) for rx, told in _MISTAKES]
_OTHER_DATE = re.compile(r"\d{4}-\d\d-\d\dT\d\d|\d\d?\.\d\d?\.\d{4}")


def _bare(m: re.Match) -> str:
    """The query without comments and with a letter for each text: n is 'now', z a time zone, d a date in another form."""
    if m[0][0] != "'":
        return "x" if m[0][0] == '"' else " "
    text = m[0][1:-1].strip().lower()
    return "'n'" if text == "now" else "'z'" if text in ("localtime", "utc") else "'d'" if _OTHER_DATE.match(m[0][1:-1]) else "'x'"


_ZONE, _MICRO = ZoneInfo(cfg.tz), EPOCH.resolution


def _local(moment) -> str | None:
    return (EPOCH + moment * _MICRO).astimezone(_ZONE).strftime("%Y-%m-%d %H:%M:%S") if moment is not None else None


def cell(cells, column) -> str | None:
    """cell(cells, 'A') or cell(cells, 1): the first one."""
    if cells is None or column is None:
        return None
    n = col_index(column) if isinstance(column, str) and not column.isdigit() else int(column) - 1
    row = json.loads(cells)
    return row[n] if n is not None and 0 <= n < len(row) else None


class _Sum:
    """Numbers only: SQLite itself takes "1 234,50" for 1 and says nothing."""
    empty = None

    def __init__(self) -> None:
        self.all, self.n = 0, 0

    def _number(self, v):
        """Decimal, as the numeric of the server: 0.1 and 0.2 are 0.3."""
        if isinstance(v, (str, bytes)):
            raise TypeError("a text")
        return Decimal(repr(v)) if isinstance(v, float) else v

    def step(self, v) -> None:
        if v is not None:
            self.all, self.n = self.all + self._number(v), self.n + 1

    def inverse(self, v) -> None:
        if v is not None:
            self.all, self.n = self.all - self._number(v), self.n - 1

    def _plain(self, v):
        return float(v) if isinstance(v, Decimal) else v

    def value(self):
        return self._plain(self.all) if self.n else self.empty

    def finalize(self):
        return self.value()


class _Total(_Sum):
    empty = 0.0


class _Avg(_Sum):
    def value(self):
        return float(self.all / self.n) if self.n else None


def _guard(secret: str, real: set[str]):
    """What SQLite asks before it runs a query: may it do this?"""
    ok, no = sqlite3.SQLITE_OK, sqlite3.SQLITE_DENY

    def may(action, what, column, database, inside):
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
            return ok
        if action == sqlite3.SQLITE_FUNCTION:
            return no if str(column).lower() in ("load_extension", "fts3_tokenizer") else ok
        if action != sqlite3.SQLITE_READ:
            return no
        name, inside = str(what).lower(), str(inside or "").lower()   # of a view: as the query writes it
        if inside.startswith(secret) or name in VIEWS and database in ("temp", None) or name in ("json_each", "json_tree"):
            return ok
        if name.startswith(secret):
            return ok if inside in VIEWS or not column else no
        if column:
            return no
        # none of its columns is needed. Either a view of ours names it, or it is the query's own WITH
        return ok if database == secret + "file" or database is None and name not in real and not name.startswith(("sqlite_", "pragma_")) else no
    return may


def _like(pattern, text, escape="\\"):
    if pattern is not None and len(str(pattern)) > PATTERN:
        raise ValueError("a long pattern")
    return like(pattern, text, escape)


def _open(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(":memory:", uri=True, timeout=10, isolation_level=None, check_same_thread=False)
    con.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)   # a name in "quotes" that does not exist would be a text
    register(con, patterns=False)
    for n in (2, 3):
        con.create_function("like", n, _like, deterministic=True)
    con.create_function("local", 1, _local, deterministic=True)
    con.create_function("now", 0, lambda: _local(time.time_ns() // 1000))
    con.create_function("cell", 2, cell, deterministic=True)
    for name, kind in (("sum", _Sum), ("total", _Total), ("avg", _Avg)):
        con.create_window_function(name, 1, kind)
    con.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, BIGGEST)
    secret = "x" + secrets.token_hex(12) + "_"
    con.execute(f"ATTACH ? AS {secret}file", (path.absolute().as_uri() + "?mode=ro",))

    def there(query: str) -> str:
        return query.replace("FILE.chosen_now", f"temp.{secret}chosen_now").replace("FILE.", secret + "file.")
    # made here once more: in the view of the file the guard would let nothing be read
    con.execute(f"CREATE TEMP VIEW {secret}chosen_now AS {there(CHOSEN.replace('{at}', 'FILE.'))}")
    for name, query in VIEWS.items():
        # LIMIT -1: SQLite does not look into a view that has a limit. Without one it would try the conditions of the agent
        # on the rows of the table before ours, and an error in them quotes a closed chat
        con.execute(f"CREATE TEMP VIEW {secret}{name} AS {there(query)} LIMIT -1")
        con.execute(f"CREATE TEMP VIEW {name} AS SELECT * FROM temp.{secret}{name}")
    real = {str(r[0]).lower() for r in con.execute(f"SELECT name FROM {secret}file.sqlite_master")} - VIEWS.keys()
    con.execute("PRAGMA query_only = ON")
    con.set_authorizer(_guard(secret, real))
    return con


def _shown(name: str, value) -> tuple[str, str | None, str]:
    """name, text, kind: as the answer of the server's sql gives them (mcp_server._sql_cell)."""
    if value is None:
        return name, None, "null"
    if isinstance(value, bytes):
        return name, value[:CELL // 2].hex(), "string"
    if isinstance(value, str):
        return name, value[:CELL], "array" if _is_list(value) else "string"
    if isinstance(value, float):
        whole = math.isfinite(value) and abs(value) <= 2 ** 53 and value == int(value)
        return name, str(int(value)) if whole else format(value, ".15g"), "number"
    return name, str(value), "number"


def _is_list(text: str) -> bool:
    """Cells of a row, whatever the name of the column: a password is told by the cell before it."""
    if not text.startswith("[") or len(text) > CELL:
        return False
    try:
        cells = json.loads(text)
    except ValueError:
        return False
    return bool(cells) and all(c is None or isinstance(c, str) for c in cells)


def _words(e: sqlite3.Error, seconds: float) -> str:
    text = str(e)
    if "interrupted" in text:
        return tr(f"the query took longer than {seconds:g} s: narrow it", f"запит довший за {seconds:g} с: звузь його")
    if "prohibited" in text or "not authorized" in text:
        return tr(f"only the views can be read: {', '.join(VIEWS)}. If this is the name of your own WITH, choose another: there is a table called so",
                  f"читати можна лише views: {', '.join(VIEWS)}. Якщо це імʼя твого WITH, вибери інше: є таблиця з такою назвою")
    if m := re.match(r"unrecognized token: (.*)", text, re.S):   # as it is, "token:" is taken for the beginning of a secret
        return tr(f"SQLite does not know what {m[1]} is; a type is CAST(x AS INTEGER) or date(x), not x::type",
                  f"SQLite не знає, що таке {m[1]}; тип - це CAST(x AS INTEGER) або date(x), а не x::type")
    if "user-defined function" in text:
        return tr(f"a function was given what it cannot take; a pattern of LIKE has up to {PATTERN} characters",
                  f"функція отримала те, чого не може прийняти; шаблон LIKE - до {PATTERN} символів")
    if "user-defined aggregate" in text:
        return tr("there is text among what is added up: sum(num(...))", "серед того, що додається, є текст: sum(num(...))")
    if "one statement" in text:
        return tr("one query at a time: remove ; and everything after it", "лише один запит: прибери ; і все після неї")
    if "bindings" in text:
        return tr("parameters are not supported in the query: write the values in it", "параметри у запиті не підтримуються: впиши значення прямо")
    return f"SQLite: {text}"


def _columns(con: sqlite3.Connection, query: str) -> str:
    """The columns of the views the query names: the description does not list them all."""
    return "".join(f"\n{v}: {', '.join(c[0] for c in con.execute(f'SELECT * FROM {v} LIMIT 0').description)}"
                   for v in VIEWS if re.search(rf"\b{v}\b", query, re.I))


async def run(path: Path, query: str, seconds: float = SECONDS) -> tuple[list[list[tuple[str, str | None, str]]], bool]:
    """The rows of the answer, each a list of (column, text, kind), and whether there are more."""
    if not re.match(r"(?:SELECT|WITH|VALUES)\b", query[_SKIP.match(query).end():], re.I):
        raise Refused(tr("only SELECT / WITH / VALUES", "лише SELECT / WITH / VALUES"))
    bare = _QUOTED.sub(_bare, query)
    for mistake, told in _MISTAKES:
        if mistake.search(bare):
            raise Refused(told)
    live: list[sqlite3.Connection] = []

    def work():
        until = time.monotonic() + seconds
        con = _open(path)
        live.append(con)
        try:
            con.set_progress_handler(lambda: time.monotonic() > until, STEPS)
            cur = con.execute(query)
            names = [c[0] for c in cur.description or ()]
            if len(names) > COLUMNS:
                raise Refused(tr(f"columns: {len(names)}; up to {COLUMNS} are shown, choose the ones you need",
                                 f"колонок {len(names)}: показую до {COLUMNS}, вибери потрібні"))
            rows = [[_shown(n, v) for n, v in zip(names, r)] for r in islice(cur, ROWS + 1)]
            return rows[:ROWS], len(rows) > ROWS
        except (sqlite3.Error, UnicodeEncodeError) as e:
            raise SQLiteError(_words(e, seconds) + (_columns(con, query) if "no such column" in str(e) else "")) from None
        finally:
            con.close()
    task = asyncio.ensure_future(asyncio.to_thread(work))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        for con in live:
            try:
                con.interrupt()
            except sqlite3.ProgrammingError:
                pass   # it has just ended
        raise
