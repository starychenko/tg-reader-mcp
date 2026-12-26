"""The documents in two languages, offline: python tests/docs.py

English in docs/, Ukrainian in docs/uk/ under the same names, and the two READMEs. What can be compared without knowing the languages
is: headings, examples, numbers, names, what stands in `code`, rows of tables and items of lists. A sentence changed in one of them with
nothing of that in it is not seen here."""
import re
from collections import Counter
from pathlib import Path

_ROOT = Path(__file__).parent.parent
_CYR = "\u0400-\u04ff"
_HERE = r"https://(?:github\.com/starychenko/tg-reader-mcp/blob|raw\.githubusercontent\.com/starychenko/tg-reader-mcp)/main/"   # PyPI shows README.md too
# What is in Ukrainian only: the headings, with all that is under them
_SHORTER = {"operations.md": {"Перехід на етап 1", "Перехід на етап 2"}}


class Section:
    def __init__(self, level: int, title: str) -> None:
        self.level, self.title, self.text, self.code = level, title, "", []


def sections(source: str) -> list[Section]:
    """The first one is what stands before any heading. code: the blocks, each a list of its lines, the language first."""
    out, fence = [Section(0, "")], ""
    for line in source.splitlines():
        if mark := re.match(r"\s*(```+)\s*(\w*)", line):
            if not fence:
                fence = mark[1]
                out[-1].code.append([mark[2]])
                continue
            if line.strip() == fence:
                fence = ""
                continue
        if fence:
            out[-1].code[-1].append(line)
        elif head := re.match(r"(#{1,6}) +(.+?)\s*$", line):
            out.append(Section(len(head[1]), head[2]))
        else:
            out[-1].text += line + "\n"
    return out


def anchors(source: str) -> set[str]:
    """As GitHub makes them of headings."""
    seen, out = Counter(), set()
    for s in sections(source)[1:]:
        words = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", s.title).lower()
        slug = re.sub(r"[^\w\- ]", "", words).replace(" ", "-")
        out.add(f"{slug}-{seen[slug]}" if seen[slug] else slug)
        seen[slug] += 1
    return out


def links(source: str) -> list[str]:
    text = re.sub(r"`[^`\n]+`", "", "".join(s.title + "\n" + s.text for s in sections(source)))
    return [a or b for a, b in re.findall(r"\]\(([^)\s]+)\)|(?:src|href)=\"([^\"]+)\"", text)]


def broken(root: Path, name: str) -> list[str]:
    """Links of the file that lead nowhere in the repository, or to the documents in the other language."""
    out, shorter = [], name.startswith("docs/") and not ukrainian(name) and Path(name).name in _SHORTER   # it sends to the longer one
    for n, link in enumerate(links((root / name).read_text(encoding="utf-8"))):
        path, _, anchor = re.sub(_HERE, "/", link).partition("#")
        if re.match(r"\w+:", path):
            continue   # another site: this test has no network
        there = root / path[1:] if path.startswith("/") else (root / name).parent / path if path else root / name
        if not there.exists() or not there.resolve().is_relative_to(root.resolve()):
            out.append(f"{name}: there is no {link}")
            continue
        if anchor and anchor not in anchors(there.read_text(encoding="utf-8")):
            out.append(f"{name}: there is no such heading: {link}")
        to = there.resolve().relative_to(root.resolve())
        if n and to.suffix == ".md" and to.parts[0] == "docs" and (to.parts[1] == "uk") != ukrainian(name) and not shorter and name != "CHANGELOG.md":
            out.append(f"{name}: leads to the other language: {link}")
    return out


def ukrainian(name: str) -> bool:
    return name.startswith("docs/uk/") or name == "README.uk.md"


def example(block: list[str]) -> list[str]:
    """Without comments, empty lines and the spaces that put comments under each other."""
    out = []
    for line in block[1:]:
        line = re.sub(r"(^|\s)#(\s.*)?$", "", line)
        line = re.sub(r"(^|\s)--(\s.*)?$" if block[0] == "sql" else r"^\s*--\s.*$", "", line)
        if line := " ".join(line.split()):
            out.append(line)
    return out


def same_line(en: str, uk: str) -> bool:
    """The same but for the words: where the Ukrainian one has Ukrainian ones, the English one has some of its own."""
    word = rf"[\w'\u02bc-]*[{_CYR}][\w'\u02bc-]*"
    named = "|".join((r"'[^'\"]*'", r'"[^"\']*"', r"\[[^\[\]\"']*\]", r"\|[^|]*\|", r"<[^<>]*>"))   # quoted, or a label of a diagram: as a whole
    made, at = "", 0
    for m in re.finditer(rf"{named}|{word}(?:[ ,.:;]+{word})*", uk):
        if re.search(f"[{_CYR}]", m[0]):
            ends = (re.escape(m[0][0]), re.escape(m[0][-1])) if re.fullmatch(named, m[0]) else ("", "")
            made += re.escape(uk[at:m.start()]) + ends[0] + ".+" + ends[1]
            at = m.end()
    return re.fullmatch(made + re.escape(uk[at:]), en) is not None


def facts(s: Section) -> tuple[set[str], set[str]]:
    """Names and numbers of the text: written as figures in one language, they are written so in the other too."""
    text = re.sub(r"\]\([^)]*\)|<[^>]*>", " ", s.title + "\n" + s.text)
    names = set(re.findall(r"\b(?:[a-z][a-z0-9]*(?:_[a-z0-9]+)+|[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\b", text))
    text = re.sub(r"(?<=\d)[ ,\u00a0](?=\d{3}(?!\d))", "", text)
    return names, {str(int(n)) for n in re.findall(r"\d+", text)}


def code_apart(en: Section, uk: Section) -> tuple[list[str], list[str]]:
    """`Code` in the text that one of the two does not have; an example in words of the language may differ in the words."""
    x, y = ({" ".join(c.split()).replace("docs/uk/", "docs/") for c in re.findall(r"`([^`]+)`", s.text)} for s in (en, uk))
    worded = {c for c in x | y if re.search(f"[{_CYR}]", c)}
    return sorted(c for c in x - y - worded if not any(same_line(c, w) for w in y & worded)), sorted(y - x - worded)


def apart(name: str, en: str, uk: str) -> list[str]:
    """What one of the two says and the other does not."""
    left_out, ours, theirs, under = _SHORTER.get(name, set()), sections(en), [], 0
    for s in sections(uk):
        if under and s.level > under:
            continue
        under = s.level if s.title in left_out else 0
        if not under:
            theirs.append(s)
    if [s.level for s in ours] != [s.level for s in theirs]:
        n = next((n for n, (a, b) in enumerate(zip(ours, theirs)) if a.level != b.level), min(len(ours), len(theirs)))
        near = [" ".join(("#" * x[n].level, x[n].title)) if n < len(x) else "the end" for x in (ours, theirs)]
        return [f"{name}: other headings, {len(ours) - 1} and {len(theirs) - 1}, first at: {near[0]!r}, {near[1]!r}"]
    out = []
    for a, b in zip(ours, theirs):
        where = f"{name}, {(a.title or 'the beginning')!r}"
        for what, x, y in zip(("names", "numbers"), facts(a), facts(b)):
            if x != y:
                out.append(f"{where}: other {what}: in English {sorted(x - y)}, in Ukrainian {sorted(y - x)}")
        if any(only := code_apart(a, b)):
            out.append(f"{where}: other code: in English {only[0]}, in Ukrainian {only[1]}")
        for what, mark in (("rows of tables", r"\|"), ("items of lists", r"\s*(?:-|\d+\.) ")):
            x, y = (len(re.findall(rf"^{mark}", s.text, re.M)) for s in (a, b))
            if x != y:
                out.append(f"{where}: {x} {what} in English, {y} in Ukrainian")
        one, other = [example(c) for c in a.code], [example(c) for c in b.code]
        if len(one) != len(other):
            out.append(f"{where}: {len(one)} examples in English, {len(other)} in Ukrainian")
        for c, d in zip(one, other):
            if len(c) != len(d):
                out.append(f"{where}: an example of {len(c)} lines in English and {len(d)} in Ukrainian")
            elif bad := next(((x, y) for x, y in zip(c, d) if not same_line(x, y)), None):
                out.append(f"{where}: other lines in an example: {bad[0]!r}, {bad[1]!r}")
    return out


def in_english(uk: str) -> str:
    """The commands in which a Ukrainian reader names the language."""
    return uk.replace(" setup --lang uk\n", " setup\n").replace(" -e AGENT_LANG=uk ", " -e AGENT_LANG=en ")


def not_english(name: str, source: str) -> list[str]:
    """The link to the other language is in that language."""
    text = re.sub(r"`[^`\n]+`|\[Українською\]", "", "".join(s.title + "\n" + s.text for s in sections(source)))
    return [f"{name}: not plain English: {line.strip()[:90]!r}" for line in text.splitlines() if re.search(rf"[{_CYR}\u2013\u2014\u2018-\u201d]", line)]


# ---------- the checks see what they are for ----------
_EN = "# One\n\n[Українською](uk/x.md)\n\n## A `b`\nUp to 1,500 rows, `MCP_TOKEN` and max_rows.\n\n- `offset`, `=== Page ===`\n\n| a |\n|---|\n```bash\nsend <domain>   # a comment\n```\n### Deep\n```sql\nSELECT 'word' -- why\n```\n"
_UK = "# Один\n\n[English](../x.md)\n\n## А `б`\nДо 1 500 рядків, `MCP_TOKEN` і max_rows.\n\n- `offset`, `=== Сторінка ===`\n\n| а |\n|---|\n```bash\n# пояснення\nsend <домен>\n```\n### Глибше\n```sql\nSELECT 'слово'\n```\n"
assert not apart("x.md", _EN, _UK) and not not_english("x.md", _EN)
for _old, _new, _says in (("### Deep", "## Deep", "other headings"), ("### Deep\n", "", "other headings"), ("1,500", "1,501", "other numbers"), ("max_rows", "rows", "other names"),
                          ("MCP_TOKEN", "TOKEN", "other names"), ("`offset`", "`skip`", "other code"), ("=== Page", "== Page", "other code"),
                          ("| a |\n", "", "rows of tables"), ("- `off", "`off", "items of lists"), ("send", "post", "other lines"), ("'word'", "'word', 1", "other lines"),
                          ("send <domain>", "send <domain>\nmore", "of 2 lines"), ("```sql\nSELECT 'word' -- why\n```\n", "", "0 examples")):
    assert _old in _EN and [x for x in apart("x.md", _EN.replace(_old, _new), _UK) if _says in x], (_old, _new)
assert not_english("x.md", _EN + "слово\n") and not_english("x.md", _EN + "a \u2014 b\n") and not not_english("x.md", _EN + "`слово`\n")
_FULL = "# E\n## Перехід на етап 2\nold_name\n```bash\ngone\n```\n### Відкат\n## Далі\n"
assert not apart("operations.md", "# E\n## Next\n", _FULL) and apart("operations.md", "# E\n", _FULL) and apart("x.md", "# E\n## Next\n", _FULL)
assert same_line("A[AI agent] -->|which one is new| B[mcp]", "A[AI-агент] -->|яке з них нове| B[mcp]") and not same_line("A[AI agent] --> C", "A[AI-агент] --> B")
assert anchors("# A `b` (c.sh)\n## Що, як?\n## Що, як?\n```\n# no\n```\n## [L](x.md) 1.1.0\n") == {"a-b-csh", "що-як", "що-як-1", "l-110"}
assert links("[a](b.md) `[c](d.md)` <img src=\"e.png\">\n```\n[f](g.md)\n```\n") == ["b.md", "e.png"]

# ---------- the documents ----------
_uk = {p.name for p in (_ROOT / "docs/uk").glob("*.md")}
_en = {p.name for p in (_ROOT / "docs").glob("*.md")}
_bad = [f"docs/{n} is not there" for n in sorted(_uk - _en)] + [f"docs/uk/{n} is not there" for n in sorted(_en - _uk)]
_texts = {n: (_ROOT / n).read_text(encoding="utf-8") for n in ["README.md", "README.uk.md", "SECURITY.md", "CHANGELOG.md"] + [f"docs/{n}" for n in sorted(_en)] + [f"docs/uk/{n}" for n in sorted(_uk)]}
_bad += apart("README.md", _texts["README.md"], in_english(_texts["README.uk.md"]))
for _name in sorted(_en & _uk):
    _bad += apart(_name, _texts[f"docs/{_name}"], in_english(_texts[f"docs/uk/{_name}"]))
    _bad += [f"{_a}: does not begin with a link to {_b}" for _a, _b in ((f"docs/{_name}", f"uk/{_name}"), (f"docs/uk/{_name}", f"../{_name}")) if links(_texts[_a])[:1] != [_b]]
for _name, _text in _texts.items():
    _bad += broken(_ROOT, _name)
    if not ukrainian(_name):
        _bad += not_english(_name, _text.partition("\n## [1.1.0]")[0] if _name == "CHANGELOG.md" else _text)   # the older entries are in Ukrainian
assert not _bad, "\n" + "\n".join(_bad)

print("docs checks passed")
