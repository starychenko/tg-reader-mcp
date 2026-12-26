# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""A text with marks, as an agent writes it, into the text and its formatting. What the owner is shown and what is sent are both made
by of(), so they cannot differ.

    **bold**  *italic*  _italic_  ~~strike~~  `code`  a line of ``` with a language or without, up to a line of ```
    > a quote, every line of it so  [words](https://address)  a backslash before a mark: the mark itself

What does not make a pair is an ordinary character, so snake_case, 2 * 3 and f(**kwargs) stay as they are. The formatting is a list of
(kind, offset, length, extra), counted in UTF-16 units as Telegram counts; extra: the address of a link, the language of code."""
import re
from urllib.parse import urlsplit, urlunsplit

from . import permits
from .lang import tr

MOST = 100   # pieces of formatting in a message: Telegram takes it with more of them too and drops the rest without a word
FENCE = re.compile(r"```([\w+#.-]*)[ \t]*")
LINK = re.compile(r"\[((?:\\.|[^\[\]\\\n])+)\]\((https?://(?:[^\s()]|\([^\s()]*\))*)\)", re.I)
BARE = re.compile(r"https?://[^\s*~`<>\[\]\\]*[^\s*~`<>\[\]\\_.,;:!?)]", re.I)   # an address in the text: an underscore in it is no mark
CODE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
RUN, APART = re.compile(r"\*+|_+|~+"), re.compile(r"\n[ \t]*\n")
ESCAPED = re.compile(r"\\([\\*_~`\[\]()>])")
ADDRESS = re.compile(r"https?://[a-z0-9_-]+(\.[a-z0-9_-]+)*\.?(:\d{1,5})?([/?#].*)?", re.I | re.A)
IP = r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?![\d.]*\d)"   # four numbers: not a date, a time or a sum
ZONE = re.compile(r"\.[^\W\d_]|://|" + IP)   # what makes an address of a word, for Telegram too
AROUND = ".,;:!?()[]<>\"'\u00ab\u00bb*_~`"   # and what is no part of it
WIDTHS = {("*", 1): ("*",), ("*", 2): ("**",), ("*", 3): ("**", "*"), ("_", 1): ("_",), ("~", 2): ("~~",)}   # any other run of them is no mark
MARKS = {"**": "bold", "*": "italic", "_": "italic", "~~": "strike"}


def address(url: str) -> str:
    """As the owner can read it: letters of other alphabets look like ours, and what stands before @ looks like the host."""
    if not url.isascii() or not ADDRESS.fullmatch(url):
        raise ValueError(tr(f"the address of a link must be ASCII, with a host and nothing before it: {url[:200]} (another alphabet: punycode and percent-encoding)",
                            f"адреса посилання - лише ASCII, з назвою сайту і без нічого перед нею: {url[:200]} (інша абетка: punycode і percent-encoding)"))
    return url


def _units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


class _Text:
    """The text in pieces: a mark is a piece of its own until it finds its pair, then it is empty."""

    def __init__(self, links: bool):
        self.links = links                                   # False: an address is written out after its words
        self.pieces: list[str] = []
        self.found: list[tuple[str, int, int, str | None]] = []   # the kind, the pieces it covers, extra

    def cover(self, kind: str, start: int, extra: str | None = None) -> None:
        self.found.append((kind, start, len(self.pieces), extra))

    def inline(self, s: str, words: bool = False) -> None:
        """words: those of a link, in which there is neither a link nor code."""
        opened: list[tuple[str, int]] = []   # marks that wait for a pair, each with its piece
        i = 0
        while i < len(s):
            start = len(self.pieces)
            if m := ESCAPED.match(s, i):
                self.pieces.append(m[1])
            elif m := BARE.match(s, i):
                self.pieces.append(m[0])
            elif (m := CODE.match(s, i)) and m[1].strip():
                self.pieces.append(m[1].strip())
                if not words:
                    self.cover("code", start)
            elif (m := None if words else LINK.match(s, i)) and ESCAPED.sub(r"\1", m[1]).strip():
                url = address(ESCAPED.sub(r"\1", m[2]))
                self.inline(m[1].strip(), words=True)
                if self.links:
                    self.cover("link", start, url)
                else:
                    self.pieces.append(f" ({url})")
            elif m := RUN.match(s, i):
                self._run(m[0], s[i - 1:i], s[m.end():m.end() + 1], opened)
            else:
                if APART.match(s, i):   # a pair is within one paragraph
                    opened.clear()
                self.pieces.append(s[i])
                i += 1
                continue
            i = m.end()

    def _run(self, run: str, before: str, after: str, opened: list[tuple[str, int]]) -> None:
        """Marks that stand together close what is open, the innermost first, or open."""
        left = len(run)
        if before.strip() and not after.isalnum():
            while mark := next(((k, at) for k, at in reversed(opened) if k in WIDTHS.get((run[0], left), ())), None):
                del opened[opened.index(mark):]   # what was opened inside and has no pair is an ordinary character
                self.pieces[mark[1]] = ""
                self.cover(MARKS[mark[0]], mark[1])
                left -= len(mark[0])
        if after.strip() and not before.isalnum():
            for k in WIDTHS.get((run[0], left), ()):
                opened.append((k, len(self.pieces)))
                self.pieces.append(k)
                left -= len(k)
        self.pieces.append(run[:left])

    def done(self) -> tuple[str, list[tuple]]:
        at = [0]
        for piece in self.pieces:
            at.append(at[-1] + _units(piece))
        ranges = [(kind, at[a], at[b] - at[a], extra) for kind, a, b, extra in self.found]
        code = sorted((o, o + n) for kind, o, n, _ in ranges if kind == "code")
        out = []
        for kind, start, n, extra in ranges:
            if kind in MARKS.values():   # Telegram has no code that is bold: the formatting goes around it
                for a, b in code:
                    if start <= a and b <= start + n:
                        out.append((kind, start, a - start, extra))
                        start, n = b, start + n - b
            out.append((kind, start, n, extra))
        return "".join(self.pieces), _joined(out)


def _joined(found) -> list[tuple]:
    """In order, those of one kind that touch or overlap as one: Telegram gives them back so."""
    out: list[tuple] = []
    last: dict[tuple, int] = {}   # where the last one of a kind is
    for kind, start, n, extra in sorted((x for x in found if x[2] > 0), key=lambda x: (x[1], -x[2], x[0])):
        i = last.get((kind, extra))
        if i is not None and start <= out[i][1] + out[i][2]:
            out[i] = (kind, out[i][1], max(out[i][2], start + n - out[i][1]), extra)
        else:
            last[kind, extra] = len(out)
            out.append((kind, start, n, extra))
    return out


def parse(source: str, links: bool = True) -> tuple[str, list[tuple]]:
    """The text and its formatting. ValueError: a link whose address the owner could take for another one."""
    out, lines, i = _Text(links), source.split("\n"), 0
    plain: list[str] = []

    def paragraphs() -> None:
        if plain:
            out.inline("\n".join(plain))
            plain.clear()
    while i < len(lines):
        end = next((k for k in range(i + 1, len(lines)) if lines[k].rstrip() == "```"), 0) if FENCE.fullmatch(lines[i]) else 0
        code = "\n".join(lines[i + 1:end]).rstrip()
        quote = 0
        while i + quote < len(lines) and lines[i + quote].startswith(">"):
            quote += 1
        said = "\n".join(x[1:].removeprefix(" ") for x in lines[i:i + quote]).strip()
        if not code.strip() and not said:
            plain.append(lines[i])
            i += 1
            continue
        paragraphs()
        if out.pieces:
            out.pieces.append("\n")
        start = len(out.pieces)
        if said:
            out.inline(said)
            out.cover("quote", start)
            i += quote
        else:
            out.pieces.append(code)
            out.cover("pre", start, FENCE.fullmatch(lines[i])[1] or None)
            i = end + 1
        if i < len(lines):
            plain.append("")
    paragraphs()
    return out.done()


def of(p: dict, links: bool = True) -> tuple[str, list[tuple]]:
    """What is sent for {"text", "markdown"}: as it is written, or without the marks and with their formatting."""
    text = permits.body(p)
    return parse(text, links) if p.get("markdown") else (text, [])


def broken(p: dict) -> list[str]:
    """The addresses that are whole only in what is sent: where the owner reads the source, marks stand inside them. Not the words of
    a link: they lead where the link does."""
    if not p.get("markdown"):
        return []
    text, found = of(p)
    source, links = {x.strip(AROUND) for x in ESCAPED.sub(r"\1", permits.body(p)).split()}, [(at, at + n) for kind, at, n, _ in found if kind == "link"]
    out: dict[str, None] = {}
    for m in re.finditer(r"\S+", text):
        x = m[0].strip(AROUND)
        if ZONE.search(x) and x not in source:
            at = _units(text[:m.start() + m[0].index(x)])
            if not any(a <= at and at + _units(x) <= b for a, b in links):
                out[x] = None
    return list(out)


def words(text: str, offset: int, length: int) -> str:
    return text.encode("utf-16-le")[2 * offset:2 * (offset + length)].decode("utf-16-le", "ignore")


def ranges(found) -> list[list]:
    """The formatting to be compared: Telegram may give it back in other pieces, and an address in its own way."""
    return [list(x) for x in _joined((kind, start, n, _usual(extra) if kind == "link" else extra or None) for kind, start, n, extra in found)]


def _usual(url: str) -> str:
    try:
        p = urlsplit(url)
    except ValueError:   # of the owner's own message, not of ours
        return url
    return urlunsplit((p.scheme, p.netloc.lower(), p.path or "/", p.query, p.fragment))
