# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Documents as rows: one parser for the MCP (get_attachment) and the indexer (search inside files, sql).

extract() turns a file into a Doc: sheets of numbered rows of cell strings. Excel and CSV keep their sheets, rows
and columns; Word keeps paragraphs and table rows in document order; PDF is one "sheet" per page, one row per line;
plain text is one row per line. Nothing here touches the network or the database, so it can run on untrusted files
in any container.

Limits keep a hostile or huge file from eating the container: files over MAX_BYTES or unpacking to more than
MAX_UNZIPPED are refused, and at most MAX_ROWS rows / MAX_CELLS cells / MAX_TEXT bytes of text are kept (the Doc
says what was cut). A paragraph over CELL_MAX characters becomes several rows, a cell of a table is cut. Callers still
run extract() in a child process with a memory limit (parse_file).
"""
import csv
import io
import math
import re
import shutil
import zipfile
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from itertools import chain

from .lang import tr

# what is known of a file is kept in the database with the words it was told in: both are known (AGENT_LANG may change)
NO_FORMAT = "this format is not parsed", "формат не розбирається"
UNFINISHED = "the parsing did not finish", "розбір не завершився"
NO_TEXT = tr("the PDF has no text: it is a scan", "тексту в PDF немає - це скан")   # get_attachment adds to these three
SCANS = tr("pages without text (scans)", "сторінки без тексту (скани)")
PART_SCANS = tr("pages with little text, the rest of it may be in an image", "сторінки, де тексту мало, а решта може бути на зображенні")
FORMULA = tr("=formula", "=формула")   # in place of a formula without a saved value
PAGE = re.compile(r"(?i)(?:page|стор\.)\s*(\d+)")
_CYRILLIC = re.compile("[\u0400-\u045fҐґ]+")

MAX_BYTES = 30 * 1024 * 1024          # file size we parse at all
MAX_UNZIPPED = 400 * 1024 * 1024      # xlsx/docx are zips: refuse zip bombs
MAX_ROWS = 200_000                    # rows kept per file (all sheets)
MAX_CELLS = 2_000_000                 # cells kept per file
MAX_TEXT = 40 * 1024 * 1024           # UTF-8 bytes of text kept per file (2M cells of 2000 characters would be 16G)
WORD_XML_MAX = 60 * 1024 * 1024       # document.xml of a .docx: python-docx holds it whole, many times over
FORMULA_PASS_BYTES = 8 * 1024 * 1024  # files up to this size are also read for formulas without values
MAX_SCAN = 1_500_000                  # rows read per file, empty ones included (styled sheets run to 1M rows)
CELL_MAX = 2000                       # characters of one cell
PDF_PAGES = 300
SCAN_TEXT = 500           # a PDF page with less text than this (the stamp of an electronic signature runs to hundreds)
SCAN_PIXELS = 500_000     # and with this much of images (A4 at 75 dpi) may be a scan somebody has stamped
DRAWN_MAX = 2000          # images and forms looked at on one PDF page

EXCEL = (".xlsx", ".xlsm", ".xltx", ".xltm")
TEXT = (".txt", ".md", ".log", ".json", ".xml", ".html", ".htm")
CSV = (".csv", ".tsv")


@dataclass
class Sheet:
    name: str
    rows: list[tuple[int, list[str]]] = field(default_factory=list)   # (row number as in the file, cells)
    hidden: bool = False
    scanned: int = 0          # rows looked at (with data), including ones over the limit
    cut: bool = False         # rows over the limit were not kept
    header_row: int | None = None   # row number of the column names (1C reports put a title above them)
    formulas: int = 0         # formula cells without a saved value (shown as FORMULA)

    def header(self) -> list[str] | None:
        if self.header_row is None:
            return None
        return next((c for n, c in self.rows if n == self.header_row), None)


@dataclass
class Doc:
    kind: str                 # excel | csv | word | pdf | text
    name: str
    sheets: list[Sheet] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    scans: list[int] = field(default_factory=list)    # PDF pages without text (numbers from 1)
    part_scans: list[int] = field(default_factory=list)   # PDF pages with a little text and big images
    raw: bytes | None = field(default=None, repr=False)  # the PDF itself: scan images are taken on demand

    @property
    def rows(self) -> int:
        return sum(len(s.rows) for s in self.sheets)

    @property
    def cut(self) -> bool:
        return any(s.cut for s in self.sheets)

    @property
    def tabular(self) -> bool:
        return self.kind in ("excel", "csv")


class DocError(ValueError):
    """The file cannot be read; the message is for the agent."""


def kind_of(name: str, mime: str = "") -> str | None:
    """By the name, and by the type only when the name says nothing: browsers on Windows with Excel send .csv as
    application/vnd.ms-excel."""
    n, mime = (name or "").lower(), (mime or "").lower()
    for ends, kind in ((EXCEL, "excel"), (".xls", "xls"), (".docx", "word"), (".pdf", "pdf"), (CSV, "csv"), (TEXT, "text")):
        if n.endswith(ends):
            return kind
    if "spreadsheetml" in mime:
        return "excel"
    if mime == "application/vnd.ms-excel":
        return "xls"
    if "wordprocessingml" in mime:
        return "word"
    if mime == "application/pdf":
        return "pdf"
    if mime in ("text/csv", "text/tab-separated-values"):
        return "csv"
    return "text" if mime.startswith("text/") else None


@lru_cache(1000)
def _codes(fmt: str) -> str:
    """What a number format does, without the text it only adds: that in quotes, a character after "\\", "_" (a space as wide
    as the character) or "*" (repeated to fill the cell), and colours and languages in brackets ([h], hours over a day, stays)."""
    return re.sub(r'"[^"]*"|\\.|_.|\*.|\[(?!(?:h+|m+|s+)\])[^]]*\]', "", fmt.lower())


def _unescaped(v):
    """Excel writes a character XML does not take by its code (_x000D_), and "_" itself (_x005F_) where that is the text."""
    if isinstance(v, str) and "_x00" in v:
        return re.sub("_x(00[01][0-9A-Fa-f]|005[Ff])_", lambda m: chr(int(m[1], 16)), v)
    return v


def cell_text(v, fmt: str | None = None) -> str:
    """A cell as a person reads it: 12.5 not 12.500000000001, 1500 not 1500.0, dates as 17.12.2026,
    0.817 with a percent format as 81.7%, a time with seconds when the format has them."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)) and fmt and "%" in _codes(fmt):
        return cell_text(round(float(v) * 100, 2)) + "%"
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return ""
        v = round(v, 9)
        if v.is_integer() and abs(v) < 1e16:
            return str(int(v))
        return repr(v)
    if isinstance(v, (datetime, time)):
        at = v if isinstance(v, datetime) else datetime.combine(date(1900, 1, 1), v)
        if at.microsecond and at.year < 9999:
            at = (at + timedelta(microseconds=500_000)).replace(microsecond=0)
        # seconds as the cell shows them: a call of 45 is not 00:00, and those hidden behind a date (1C) stay hidden
        clock = at.strftime("%H:%M:%S" if at.second and (fmt in (None, "General") or "s" in _codes(fmt)) else "%H:%M")
        if isinstance(v, time):
            return clock
        return at.strftime("%d.%m.%Y") + (f" {clock}" if at.time() != time(0) else "")
    if isinstance(v, date):
        return v.strftime("%d.%m.%Y")
    if isinstance(v, timedelta):   # a duration, over a day too: 26:05
        m, sec = divmod(abs(round(v.total_seconds())), 60)
        return f"{'-' if v < timedelta(0) else ''}{m // 60}:{m % 60:02d}" + (f":{sec:02d}" if sec else "")
    s = _clean(str(v))
    return s if len(s) <= CELL_MAX else s[:CELL_MAX] + "…"


_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")   # NUL can not go into Postgres text at all


def _clean(s: str) -> str:
    # a tab down and a new page part words as a new line does
    return _CTRL.sub("", re.sub(r"\r\n|[\r\v\f]", "\n", s)).strip()


def _trim(cells: list[str]) -> list[str]:
    while cells and not cells[-1]:
        cells.pop()
    return cells


class _Budget:
    def __init__(self):
        self.rows = self.cells = self.scanned = self.chars = 0

    def full(self) -> bool:
        return self.rows >= MAX_ROWS or self.cells >= MAX_CELLS or self.chars >= MAX_TEXT

    def add(self, sheet: Sheet, num: int, cells: list[str]) -> None:
        sheet.scanned += 1
        if self.full():
            sheet.cut = True
            return
        sheet.rows.append((num, cells))
        self.rows += 1
        self.cells += len(cells)
        self.chars += sum(len(c) if c.isascii() else len(c.encode()) for c in cells)


def _zip_check(data: bytes, member_max: int | None = None) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = z.infolist()
            if sum(i.file_size for i in infos) > MAX_UNZIPPED or (
                    member_max and any(i.file_size > member_max for i in infos)):
                raise DocError(tr("the file unpacks into too much data, not parsed",
                                  "файл розпаковується у завеликий обсяг, не розбираю"))
    except zipfile.BadZipFile:
        raise DocError(tr("the file is damaged or is not what its name says",
                          "файл пошкоджений або це не той формат, що в назві")) from None


_REF = re.compile(r"([A-Z]+)(\d+)")
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _formulas_without_values(archive: zipfile.ZipFile, path: str) -> dict[int, list[int]]:
    """(row, column index) of formula cells with no saved value: <c><f>..</f></c> without <v>. A formula whose
    saved result is an empty string has <v></v> and is not one of them."""
    from xml.etree.ElementTree import iterparse
    out: dict[int, list[int]] = {}
    with archive.open(path) as f:
        for _, el in iterparse(f, events=("end",)):
            if el.tag == _NS + "c":
                v = el.find(_NS + "v")
                # no <v>, or an empty <v/> that is not a text result (Excel writes t="str" for "")
                if el.find(_NS + "f") is not None and el.get("t") not in ("inlineStr", "str") and (
                        v is None or not (v.text or "").strip()) or (
                        el.find(_NS + "f") is not None and el.get("t") == "str" and v is None):
                    m = _REF.fullmatch(el.get("r") or "")
                    if m:
                        out.setdefault(int(m.group(2)), []).append(col_index(m.group(1)))
                el.clear()
            elif el.tag == _NS + "row":
                el.clear()
    return out


def _part_names(data: bytes) -> bytes:
    """The same file with the parts under the names its own list of parts gives them too: 1C writes xl/SharedStrings.xml
    and lists xl/sharedStrings.xml, which Excel takes for the same name and openpyxl does not. The old name stays: the
    links between the parts may use it."""
    from xml.etree.ElementTree import fromstring
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
        listed = {p.lower(): p for el in fromstring(z.read("[Content_Types].xml"))
                  if (p := el.get("PartName", "").lstrip("/")) and p not in names}
        if not any(n.lower() in listed for n in names):
            return data
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as new:
            for i in z.infolist():
                for name in {i.filename, listed.get(i.filename.lower(), i.filename)}:
                    with z.open(i) as src, new.open(name, "w") as dst:
                        shutil.copyfileobj(src, dst)
    return out.getvalue()


def _excel(data: bytes, doc: Doc) -> None:
    """Values as Excel saved them. A file written by a program (1C, scripts) may have formulas without saved
    values: in files up to FORMULA_PASS_BYTES such cells read FORMULA, so an empty total is never taken for
    zero."""
    from openpyxl import load_workbook
    _zip_check(data)
    small = len(data) <= FORMULA_PASS_BYTES   # as it came: with its parts renamed it may be bigger
    data = _part_names(data)
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    budget = _Budget()
    try:
        if not wb.sheetnames:   # openpyxl leaves out what it does not understand, all of a "strict" book
            if any(b"purl.oclc.org/ooxml" in wb._archive.read(n) for n in wb._archive.namelist() if n.lower() == "xl/workbook.xml"):
                raise DocError(tr("the workbook is saved as Strict Open XML, which cannot be read: save it again as an ordinary "
                                  "Excel workbook (.xlsx)",
                                  "книгу збережено у форматі Strict Open XML, він не читається: перезбережи її як звичайну "
                                  "книгу Excel (.xlsx)"))
            raise DocError(tr("the sheets could not be read", "аркушів прочитати не вдалося"))
        for ws in wb.worksheets:
            sheet = Sheet(ws.title, hidden=getattr(ws, "sheet_state", "visible") != "visible")
            doc.sheets.append(sheet)
            if not hasattr(ws, "reset_dimensions"):   # a chartsheet: no cells
                continue
            missing: dict[int, list[int]] = {}
            if small and getattr(ws, "_worksheet_path", None):
                try:
                    missing = _formulas_without_values(wb._archive, ws._worksheet_path)
                except Exception:  # noqa: BLE001 - only a hint; the values themselves are still read
                    missing = {}
            ws.reset_dimensions()   # a stale <dimension> in the file must not cut or pad the rows
            for num, row in enumerate(ws.iter_rows(), start=1):
                budget.scanned += 1
                if budget.scanned > MAX_SCAN:
                    sheet.cut = True
                    doc.notes.append(tr(f"the first {MAX_SCAN} rows of the file are read (empty ones too)",
                                        f"прочитано перші {MAX_SCAN} рядків файлу (разом з порожніми)"))
                    break
                out = [cell_text(_unescaped(c.value), getattr(c, "number_format", None)) for c in row]
                for i in missing.get(num, ()):
                    if i < 512:
                        out.extend([""] * (i + 1 - len(out)))
                        if not out[i]:
                            out[i] = FORMULA
                            sheet.formulas += 1
                cells = _trim(out)
                if cells:
                    budget.add(sheet, num, cells)
            if budget.scanned > MAX_SCAN:
                break
            if sheet.formulas:
                doc.notes.append(tr(f'sheet "{sheet.name}": cells with formulas and no saved value: {sheet.formulas} '
                                    '(shown as "=formula": the file was not calculated in Excel)',
                                    f'аркуш "{sheet.name}": {sheet.formulas} клітинок з формулами без збережених значень '
                                    '(показано "=формула": файл не перераховано в Excel)'))
    finally:
        wb.close()


def _xls(data: bytes, doc: Doc) -> None:
    import xlrd
    try:
        return _xls_book(data, doc, True)
    except Exception:  # noqa: BLE001 - it may be only the formats, written by another program, that cannot be read
        doc.sheets.clear()
    try:
        _xls_book(data, doc, False)
    except xlrd.XLRDError as e:
        raise DocError(tr(f"an old Excel file (.xls) that cannot be read: {e}",
                          f"старий Excel (.xls) не читається: {e}")) from None


def _xls_book(data: bytes, doc: Doc, formats: bool) -> None:
    import xlrd
    book, budget = xlrd.open_workbook(file_contents=data, on_demand=True, formatting_info=formats), _Budget()

    def fmt(cell) -> str | None:
        return book.format_map[book.xf_list[cell.xf_index].format_key].format_str if formats else None
    for idx in range(book.nsheets):
        sh = book.sheet_by_index(idx)
        sheet = Sheet(sh.name, hidden=getattr(sh, "visibility", 0) != 0)
        doc.sheets.append(sheet)
        for r in range(sh.nrows):
            out = []
            for c, kind in enumerate(sh.row_types(r)):
                if kind in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK, xlrd.XL_CELL_ERROR):
                    out.append("")   # with the formats come also the empty cells that have one, there may be millions
                    continue
                cell = sh.cell(r, c)
                if kind == xlrd.XL_CELL_DATE:
                    codes = _codes(fmt(cell) or "")
                    try:
                        at = xlrd.xldate_as_datetime(cell.value, book.datemode)
                        if "[" in codes:             # [h]:mm
                            at = timedelta(days=cell.value)
                        elif 0 <= cell.value < 1:    # below 1 there is no date
                            at = at.time()
                        elif cell.value < 366 and "d" not in codes and "y" not in codes:   # hours, not a day of 1900
                            at = timedelta(days=cell.value)
                        out.append(cell_text(at, fmt(cell)))
                    except (ValueError, OverflowError):
                        out.append(cell_text(cell.value))
                elif kind == xlrd.XL_CELL_BOOLEAN:
                    out.append(cell_text(bool(cell.value)))
                elif kind == xlrd.XL_CELL_NUMBER:
                    out.append(cell_text(cell.value, fmt(cell)))
                else:
                    out.append(cell_text(cell.value))
            cells = _trim(out)
            if cells:
                budget.add(sheet, r + 1, cells)
        book.unload_sheet(idx)


def decode(data: bytes) -> str:
    """UTF-8 (with or without BOM), UTF-16, else Windows-1251 (1C and old Excel save CSV that way)."""
    if data[:3] == b"\xef\xbb\xbf":
        return data[3:].decode("utf-8", "replace")
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", "replace")
    for end, name in ((b"\r\0\n\0", "utf-16-le"), (b"\0\r\0\n", "utf-16-be")):
        # the same without the mark: read as anything else it is rows of nonsense, not an error. At an odd byte the end of
        # a line is one of the other order, and -1, no such end, is odd too
        if data.find(end) % 2 == 0:
            return data.decode(name, "replace")
    text = data.decode("utf-8", "replace")
    bad = text.count("\ufffd") - data.count(b"\xef\xbf\xbd")
    if bad:   # a letter cut in half among whole ones, or Windows-1251: two of its letters may pass for one character
        # of UTF-8 ("Ні" does), but hardly ever for a Cyrillic one. Not findall(): its list takes 30 times the file
        if bad * 10 > sum(m.end() - m.start() for m in _CYRILLIC.finditer(text)):
            return data.decode("cp1251", "replace")
    return text


def _records(text: str, delim: str) -> Iterator[tuple[list[str], bool]]:
    """The rows of a CSV, and whether the quotes in a row are plain characters. So are read the lines that a cell would
    take in because its quote is not closed: up to the line where the next quote opens another, or to the end of the
    file."""
    in_quotes = r'(?:[^"]++|"")*+'
    # a line that ends inside a cell in quotes; text after the quote that closes one is a part of that cell
    unclosed = re.compile(rf'(?:(?:"{in_quotes}"|(?!"))[^{delim}]*+{re.escape(delim)})*+"{in_quotes}')
    lines, part, size, inside = io.StringIO(text, newline=None), [], 0, False   # None: a line may end with \r alone

    def plain(part: Iterable[str]) -> Iterator[tuple[list[str], bool]]:
        return ((row, True) for row in csv.reader(part, delimiter=delim, quoting=csv.QUOTE_NONE))

    def goes_on(line: str) -> bool:
        """Whether a line that starts with a quote goes on with the cell and is no new row. In a file that does not double
        its quotes the first cell of `"Сіті" 5 шт";100` has one too many, at its end; the row then has as many cells as the
        widest one above. A cell with a delimiter in it more likely has a quote that is never closed."""
        first = line.partition(delim)[0].rstrip()
        if not first.endswith('"') or first.count('"') % 2 == 0 or size + len(line) > csv.field_size_limit():
            return False
        row, rest = (next(csv.reader(x, delimiter=delim)) for x in (part, ['"' + line]))
        return len(row) > 1 and delim not in row[-1] and len(row) + len(rest) - 1 == width
    width = 0
    for line in lines:
        if '"' in line:
            if inside:
                at = re.match(in_quotes, line).end()   # the quote that closes the cell, or opens one: text goes after it
                before, after = line[:at].rstrip('"'), line[at + 1:].strip(" \n")
                if (before.endswith(delim) or not before and not goes_on(line)) and after and not after.startswith(delim):
                    yield from plain(part)
                    part, size, inside = [], 0, False
            inside = unclosed.fullmatch('"' + line if inside else line) is not None
        part.append(line)
        size += len(line)
        if inside:
            if size > csv.field_size_limit():   # a big file as a list of its lines takes more memory than there is
                break
            continue
        try:
            rows = list(csv.reader(part, delimiter=delim))
        except csv.Error:   # a cell over the limit
            break
        yield from ((row, False) for row in rows)
        width = max(width, len(rows[-1]))
        part, size = [], 0
    yield from plain(chain(part, lines))


def _delimiter(text: str) -> str:
    """The character that gives the most rows the same number of columns, and leaves fewer quotes in them: a wrong one
    cuts quoted cells in two. A comma comes last, it is in decimals and in names ("Ціна, грн")."""
    lines, cut = text[:20000].splitlines(keepends=True), len(text) > 20000
    if cut and len(lines) > 1:
        lines.pop()
    # a title above the table, a group in it or a signature below is not a row to judge by: its commas are those of a
    # sentence, with a space after each. An odd number of quotes: a cell of several lines begins or ends there
    table = [line for line in lines if re.search(r"[;\t|]|,(?!\s)", line) or line.count('"') % 2]
    # but where each line left has a comma too, and not one of a decimal, that may have been the header: "Назва, Розміри".
    # It stands before the first ";" there: after it, it is one of an address or a name in a table with ";"
    if len(table) * 2 >= sum(1 for line in lines if line.strip()) and not all(
            re.match(r"[^;\t|]*?(?:,(?!\d)|(?<!\d),)", line) for line in table):
        lines = table

    def fits(delim: str, text: str) -> tuple[float, int]:
        rows = list(_records(text, delim))
        n = len(rows)
        while cut and n and rows[n - 1][1]:   # the quote may be closed below these lines
            n -= 1
        rows = [row for row, _ in rows[:n or None] if row]
        widths = Counter(map(len, rows))
        share = max((n for width, n in widths.items() if width > 1), default=0) / (len(rows) or 1)
        return share, -sum(cell.count('"') for row in rows for cell in row)
    text = "".join(lines)
    found = {delim: fits(delim, text) for delim in ";\t|,"}
    # the columns are counted as they will be read, the quotes as they stand: gone with the space, they would speak for a comma
    # in a table with ";" where names are in quotes
    found[","] = fits(",", _unspaced(text))[0], found[","][1]
    return max(found, key=found.get)


def _unspaced(text: str) -> str:
    """`1, "Лего, куб", 5`: the space takes a cell out of its quotes. One closed where the cell ends."""
    return re.sub(r', +(?="(?:[^"\n]|"")*+"(?:[,\r\n]|$))', ",", text)


def _csv(data: bytes, doc: Doc) -> None:
    text = decode(data)
    csv.field_size_limit(1_000_000)
    delim = _delimiter(text)
    if delim == ",":
        text = _unspaced(text)
    sheet, budget, num, open_at, last = Sheet(doc.name), _Budget(), 0, [], False
    doc.sheets.append(sheet)
    for row, plain in _records(text, delim):
        num += 1
        if num > MAX_SCAN:
            sheet.cut = True
            break
        if plain and not last:
            open_at.append(num)
        last = plain
        cells = _trim([cell_text(v) for v in row])
        if cells:
            budget.add(sheet, num, cells)
    if open_at:
        more = tr(f" (and {len(open_at) - 1} more below)", f" (і ще {len(open_at) - 1} нижче)") if len(open_at) > 1 else ""
        doc.notes.append(tr(f"row {open_at[0]}{more}: a quote is not closed or the cell is too big, "
                            "so in it, and maybe further on, quotes are shown as ordinary characters",
                            f"рядок {open_at[0]}{more}: лапку не закрито або клітинка завелика, "
                            "тому в ньому і, можливо, далі лапки показано як звичайні символи"))


def _pieces(line: str) -> list[str]:
    """A line of text as rows of at most CELL_MAX characters, cut after a space (else a comma, else anywhere): a
    paragraph has no columns to keep, so none of it is dropped."""
    line, out, pos = _clean(line), [], 0
    while len(line) - pos > CELL_MAX:
        end = pos + CELL_MAX
        at = line.rfind(" ", pos, end)
        if at < 0:
            at = line.rfind(",", pos, end)
        end = at + 1 if at >= 0 else end
        out.append(line[pos:end].strip())
        pos = end
    return out + [line[pos:].strip()]


def _lines(text: str, sheet: Sheet, budget: _Budget, num: int = 0) -> int:
    """The lines as rows numbered from num + 1; returns the last number."""
    for line in text.splitlines():
        for piece in _pieces(line):
            num += 1
            if piece:
                budget.add(sheet, num, [piece])
    return num


def _text(data: bytes, doc: Doc) -> None:
    sheet, text = Sheet(doc.name), decode(data)
    doc.sheets.append(sheet)
    if _lines(text, sheet, _Budget()) > len(text.splitlines()):
        doc.notes.append(tr(f"lines longer than {CELL_MAX} characters are split in several: the numbers of rows are not those of the file",
                            f"рядки, довші за {CELL_MAX} символів, поділено на кілька: номери рядків не ті, що у файлі"))


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_WRAPPERS = [_W + t for t in ("sdt", "smartTag", "customXml", "fldSimple", "ins", "moveTo")]
_REMOVED = [_W + t for t in ("del", "moveFrom")]


def _unwrap(body) -> bool:
    """python-docx sees only what lies directly in the body, a paragraph or a table row, not what form fields and
    insertions under review hold: put their content in their place, take out what was deleted or moved away.
    Returns whether there are changes nobody has accepted."""
    review = False
    for el in list(body.iter(*_WRAPPERS, *_REMOVED)):
        review = review or el.tag in (_W + "ins", _W + "moveTo", *_REMOVED)
        if el.tag not in _REMOVED:
            for child in el.findall(_W + "sdtContent/*") if el.tag == _W + "sdt" else list(el):
                el.addprevious(child)
        el.getparent().remove(el)
    return review


def _words(xml: bytes) -> str:
    """The text of a part beside the body. An empty or a broken one is no reason to lose the body: what can be read of it."""
    from lxml import etree
    try:
        root = etree.fromstring(xml, etree.XMLParser(recover=True, resolve_entities=False))
    except etree.XMLSyntaxError:
        root = None
    return "" if root is None else "".join(t.text or "" for t in root.iter(_W + "t"))


def _beside(d) -> list[str]:
    """What text the document has outside its body: it has no place in the order of the rows, and the answer must say so."""
    text = {"box": "".join(t.text or "" for box in d.element.body.iter(_W + "txbxContent") for t in box.iter(_W + "t"))}
    for rel in d.part.rels.values():
        kind = rel.reltype.rsplit("/", 1)[-1]
        if kind in ("header", "footer", "footnotes", "endnotes", "comments") and not rel.is_external:
            text[kind] = text.get(kind, "") + _words(rel.target_part.blob)
    page = text.get("header", "") + text.get("footer", "")   # a number of the page alone is not worth a word
    return [what for what, there in ((tr("text boxes", "написи"), text["box"].strip()),
                                     (tr("headers and footers", "колонтитули"), any(c.isalpha() for c in page)),
                                     (tr("footnotes", "виноски"), (text.get("footnotes", "") + text.get("endnotes", "")).strip()),
                                     (tr("comments of reviewers", "примітки рецензентів"), text.get("comments", "").strip())) if there]


def _table(table, sheet: Sheet, budget: _Budget, num: int) -> int:
    """The rows of a table numbered from num + 1; returns the last number. A table inside a cell comes after the row of that
    cell: as a part of its text it would be cut with it. lxml takes no file with more than some 80 of them in each other."""
    from docx.table import _Cell
    above: dict[int, str] = {}   # the texts of the row above by the column they start in
    for line in table._tbl.tr_lst:
        num += 1
        row, inside, at = {}, [], line.grid_before
        for tc in line.tc_lst:
            if tc.vMerge == "continue" and at in above:   # a cell merged down is again in every row it takes up. Not
                row[at] = above[at]                       # row.cells: that looks for its top anew from each of them
            else:
                cell = _Cell(tc, table)
                row[at] = cell_text(cell.text)
                inside += cell.tables
            at += tc.grid_span
        above, cells = row, _trim(list(row.values()))
        if cells:
            budget.add(sheet, num, cells)
        for t in inside:
            num = _table(t, sheet, budget, num)
    return num


def _word(data: bytes, doc: Doc) -> None:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    _zip_check(data, WORD_XML_MAX)
    d = Document(io.BytesIO(data))
    sheet, budget, num = Sheet(tr("text", "текст")), _Budget(), 0
    doc.sheets.append(sheet)
    if _unwrap(d.element.body):
        doc.notes.append(tr("the document has changes that are not accepted: the text is shown as if they were",
                            "у документі є неприйняті правки: текст показано так, ніби їх прийнято"))
    if beside := _beside(d):
        doc.notes.append(tr(f"the document has more text that is not shown here: {', '.join(beside)}",
                            f"у документі є ще текст, якого тут не показано: {', '.join(beside)}"))
    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            num = _lines(Paragraph(child, d).text or "\n", sheet, budget, num)   # an empty paragraph has a number too
        elif tag == "tbl":
            num = _table(Table(child, d), sheet, budget, num)


def _by_name(name, lists: tuple) -> dict:
    """An image or a form that a page or a form draws. lists: its own /Resources, then of whatever draws it, up to the page:
    the list of a form may lack an image it draws, and people see it all the same. An empty object: it is in none."""
    for resources in lists:
        try:
            if isinstance(x := resources["/XObject"][name], dict):
                return x
        except (KeyError, TypeError):
            continue
    return {}


def drawn(page) -> list[tuple]:
    """What a PDF page draws besides its own text and lines, in its order: (image or form, the Transformation of its
    place). Not the list in /Resources: some programs give every page the images of the whole file. An image may lie in a
    form, that one in another form or, in a hostile file, in itself. An empty object: something is drawn, but it can not
    be taken."""
    from pypdf import Transformation
    from pypdf.generic import ContentStream
    out, forms = [], {}

    def places(operations) -> list[tuple]:
        """What a page or a form draws: (its name, None for an inline image; the Transformation of its place). Kept instead
        of the operators: a plan moves to thousands of places only to draw lines there."""
        found, place, saved = [], Transformation(), []
        for args, op in operations:
            if op == b"q":
                saved.append(place)
            elif op == b"Q" and saved:
                place = saved.pop()
            elif op == b"cm":
                try:
                    place = Transformation(tuple(map(float, args))).transform(place)
                except (IndexError, TypeError, ValueError):
                    pass
            elif op in (b"Do", b"INLINE IMAGE"):
                found.append((args[0] if op == b"Do" and args else None, place))
        return found

    def inside(x) -> list[tuple]:
        """places() of a form, read once: a plan may draw one symbol of many lines a thousand times."""
        if id(x) not in forms:
            forms[id(x)] = []   # stays so if the form is broken
            forms[id(x)] = places(ContentStream(x, page.pdf).operations)
        return forms[id(x)]

    def walk(found, lists, outer, parents):
        for name, place in found:
            if len(out) >= DRAWN_MAX:
                return
            x, place = _by_name(name, lists), place.transform(outer)
            out.append((x, place))
            if x.get("/Subtype") != "/Form" or any(x is p for p in parents):
                continue
            try:   # one broken form is not the whole page
                walk(inside(x), (x["/Resources"], *lists) if "/Resources" in x else lists,
                     Transformation(tuple(map(float, x["/Matrix"]))).transform(place) if "/Matrix" in x else place,
                     (*parents, x))
            except Exception:  # noqa: BLE001 - pypdf raises many kinds on broken files
                continue
    resources = page.get("/Resources")
    try:
        content = page.get_contents()
        operations = content.operations if content is not None else []
    except Exception:  # noqa: BLE001
        operations = []
    if operations:
        walk(places(operations), (resources,), Transformation(), ())
        return out
    try:   # what the page draws is damaged: the list is all there is
        found = [resources["/XObject"][name] for name in list(resources["/XObject"])[:DRAWN_MAX]]
    except (KeyError, TypeError):
        found = []
    return [(x, Transformation()) for x in found if isinstance(x, dict)]


def image_size(x) -> tuple[int, int]:
    """Of an image of a PDF, as it says itself: known before it is unpacked. (0, 0): it does not."""
    try:
        return int(x["/Width"]), int(x["/Height"])
    except (KeyError, TypeError, ValueError):
        return 0, 0


_DRAWS = re.compile(rb"(/[^\s\0/%()<>\[\]{}]+)[\s\0]+Do\b")   # the names of the images and forms in what a page draws


def _big_images(page) -> bool:
    """Not by drawn(): it reads every line of a plan or a drawing, as long as reading the text of the page takes."""
    from pypdf.generic import ContentStream, NameObject
    pixels, seen, todo = 0, {}, [(page.get("/Contents"), (page.get("/Resources"),))]
    while todo and pixels < SCAN_PIXELS:
        content, lists = todo.pop()
        try:
            for name in dict.fromkeys(_DRAWS.findall(ContentStream(content, page.pdf).get_data())):
                x = _by_name(NameObject.read_from_stream(io.BytesIO(name), None), lists)
                if not x or id(x) in seen or len(seen) >= DRAWN_MAX:
                    continue
                seen[id(x)] = x
                if x.get("/Subtype") == "/Image":
                    pixels += math.prod(image_size(x))
                elif x.get("/Subtype") == "/Form":
                    todo.append((x, (x["/Resources"], *lists) if "/Resources" in x else lists))
        except Exception:  # noqa: BLE001 - only a hint; the text of the page is read
            continue
    return pixels >= SCAN_PIXELS


def _listed(pages: list[int]) -> str:
    more = tr(f" and {len(pages) - 30} more", f" і ще {len(pages) - 30}") if len(pages) > 30 else ""
    return ", ".join(map(str, pages[:30])) + more


def _pdf(data: bytes, doc: Doc) -> None:
    from pypdf import PdfReader
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise DocError(tr("the PDF is protected with a password", "PDF захищений паролем"))
        pages = reader.pages
        n = len(pages)
    except DocError:
        raise
    except Exception as e:  # noqa: BLE001 - pypdf raises many kinds on broken files
        raise DocError(tr(f"the PDF cannot be read ({type(e).__name__})", f"PDF не читається ({type(e).__name__})")) from None
    budget, empty = _Budget(), []
    for i, page in enumerate(pages):
        if i >= PDF_PAGES:
            doc.notes.append(tr(f"the first {PDF_PAGES} pages of {n} are read", f"прочитано перші {PDF_PAGES} сторінок з {n}"))
            break
        sheet = Sheet(tr(f"page {i + 1}", f"стор. {i + 1}"))
        doc.sheets.append(sheet)
        try:
            # an emoji may come as two halves of a pair, which UTF-8 does not take: joined, a half alone is replaced
            text = (page.extract_text() or "").encode("utf-16", "surrogatepass").decode("utf-16", "replace")
        except Exception:  # noqa: BLE001 - one broken page is not the whole file
            text = ""
        _lines(text, sheet, budget)
        if not sheet.rows:
            empty.append(i)
        elif len(text.strip()) < SCAN_TEXT and _big_images(page):
            doc.part_scans.append(i + 1)
    doc.scans = [i + 1 for i in empty]
    if empty and len(empty) == len(doc.sheets):
        doc.notes.append(NO_TEXT)
    elif empty:
        doc.notes.append(f"{SCANS}: {_listed(doc.scans)}")
    if doc.part_scans:
        doc.notes.append(f"{PART_SCANS}: {_listed(doc.part_scans)}")


OLE, ZIP = b"\xd0\xcf\x11\xe0", b"PK\x03\x04"
# Excel's own password for files that open without asking ("read-only recommended", protected structure)
DEFAULT_PASSWORD = "VelvetSweatshop"


def _decrypt(data: bytes) -> bytes:
    """An encrypted Office file (a new one is an OLE container with the real file inside): the file itself when
    Excel's default password opens it; a clear error when only the author's password would."""
    import msoffcrypto
    try:
        f = msoffcrypto.OfficeFile(io.BytesIO(data))
        if not f.is_encrypted():
            return data
    except Exception:  # noqa: BLE001 - not an encrypted Office file: parsed as it is
        return data
    try:
        f.load_key(password=DEFAULT_PASSWORD)
        out = io.BytesIO()
        f.decrypt(out)
    except Exception:  # noqa: BLE001
        raise DocError(tr("the file is protected with a password and can be read only when the author takes the password off "
                          "(or sends a copy without one)",
                          "файл захищений паролем: прочитати можна, лише коли автор зніме пароль "
                          "(або надішле копію без пароля)")) from None
    if out.tell() > MAX_BYTES:
        raise DocError(tr(f"{out.tell() // 1048576} MB once decrypted, too big to parse",
                          f"{out.tell() // 1048576} МБ після розшифрування, для розбору завеликий"))
    return out.getvalue()


def extract(data: bytes, name: str, mime: str = "") -> Doc:
    """Parse a file into rows. Raises DocError with a message for the agent when it cannot."""
    kind = kind_of(name, mime)
    if kind is None:
        raise DocError(tr("this format is not parsed", "такий формат не розбираю"))
    if len(data) > MAX_BYTES:
        raise DocError(tr(f"{len(data) / 1048576:.1f} MB, too big to parse (up to {MAX_BYTES // 1048576} MB)",
                          f"{len(data) / 1048576:.1f} МБ, для розбору завеликий (до {MAX_BYTES // 1048576} МБ)"))
    if kind in ("excel", "xls", "csv", "word") and data[:4] == OLE:
        data = _decrypt(data)
    if kind in ("excel", "xls", "csv"):   # an old-format file saved with a new extension, or the other way round
        kind = {OLE: "xls", ZIP: "excel"}.get(data[:4], kind)
    doc = Doc("excel" if kind == "xls" else kind, name)
    try:
        {"excel": _excel, "xls": _xls, "csv": _csv, "text": _text, "word": _word, "pdf": _pdf}[kind](data, doc)
    except DocError:
        raise
    except MemoryError:
        raise DocError(tr("the file is too big to parse", "файл завеликий для розбору")) from None
    except Exception as e:  # noqa: BLE001 - a broken file is an answer, not a crash
        hint = tr(" It looks like the old format .doc: save it as .docx.",
                  " Схоже, це старий формат .doc: збережи як .docx.") if data[:4] == OLE and kind == "word" else ""
        raise DocError(tr(f"could not be parsed ({type(e).__name__}).{hint}",
                          f"не вдалося розібрати ({type(e).__name__}).{hint}")) from None
    if doc.cut:
        doc.notes.append(tr(f"the first {doc.rows} rows of the file are kept (the limit is {MAX_ROWS} rows / {MAX_CELLS} cells / "
                            f"{MAX_TEXT // 1048576} MB of text)",
                            f"збережено перші {doc.rows} рядків файлу (ліміт {MAX_ROWS} рядків / {MAX_CELLS} клітинок / "
                            f"{MAX_TEXT // 1048576} МБ тексту)"))
    long = sum(len(c) > CELL_MAX for s in doc.sheets for _, cells in s.rows for c in cells)
    if long:
        doc.notes.append(tr(f"cells cut to {CELL_MAX} characters: {long}, the rest of their text is only in the file itself",
                            f"клітинок, обрізаних до {CELL_MAX} символів: {long}, решта їх тексту лише в самому файлі"))
    if doc.tabular:
        for sheet in doc.sheets:
            sheet.header_row = find_header(sheet.rows)
    return doc


_NUMLIKE = re.compile(r"^[\s\d.,%\-+'’₴$€=]*$|^\d{1,2}\.\d{1,2}\.\d{2,4}")


_YEAR = re.compile(r"(19|20)\d\d")


def find_header(rows: list[tuple[int, list[str]]]) -> int | None:
    """The row with the column names: 1C and other reports put a title, the company and the period above it.
    The first row among the top 30 that fills most of the table's usual width with mostly non-numeric text."""
    if len(rows) < 2:
        return None
    filled = sorted(sum(1 for c in cells if c) for _, cells in rows[:300])
    width = filled[len(filled) * 3 // 4]          # the width of a typical data row (upper quartile)
    need = max(2, int(width * 0.6 + 0.5)) if width > 1 else 1
    for num, cells in rows[:30]:
        vals = [c for c in cells if c]
        if len(vals) < need:
            continue
        texty = sum(1 for c in vals if not _NUMLIKE.match(c) or _YEAR.fullmatch(c))   # "2025" heads a column
        if texty >= max(1, len(vals) * 0.6):
            return num
    return None


# ---------- columns ----------
def col_letter(i: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def col_index(s: str) -> int:
    s = s.strip().upper()
    if s.isdigit():
        return int(s) - 1
    if not re.fullmatch(r"[A-Z]{1,3}", s):
        raise ValueError(tr(f"column {s!r}: give a letter (A, BC) or a number (1, 2)",
                            f"колонка {s!r}: вкажи літеру (A, BC) або номер (1, 2)"))
    n = 0
    for ch in s:
        n = n * 26 + ord(ch) - 64
    return n - 1


def parse_columns(spec: str | None) -> list[int] | None:
    """"A,C:E" or "1,3-5" -> [0, 2, 3, 4]."""
    if not spec or not spec.strip():
        return None
    out: list[int] = []
    for part in re.split(r"[,;\s]+", spec.strip()):
        if not part:
            continue
        m = re.fullmatch(r"([A-Za-z]+|\d+)\s*[:\-]\s*([A-Za-z]+|\d+)", part)
        if m:
            a, b = col_index(m.group(1)), col_index(m.group(2))
            out += range(min(a, b), max(a, b) + 1)
        else:
            out.append(col_index(part))
    if not out or min(out) < 0 or max(out) > 16383:
        raise ValueError(tr("columns: from A (1) to XFD", "columns: колонки від A (1) до XFD"))
    return sorted(set(out))


def parse_rows(spec: str | None) -> tuple[int, int] | None:
    """"100-250", "100:250", "100-" or "100" -> (from, to) inclusive."""
    if spec is None or not str(spec).strip():
        return None
    m = re.fullmatch(r"\s*(\d+)\s*(?:([:\-])\s*(\d*))?\s*", str(spec))
    if not m:
        raise ValueError(tr("rows: write 100-250, 100- (from 100 to the end) or 100",
                            "rows: формат 100-250, 100- (від 100 до кінця) або 100"))
    a = int(m.group(1))
    b = int(m.group(3)) if m.group(3) else (10 ** 9 if m.group(2) else a)
    return (a, b) if a <= b else (b, a)
