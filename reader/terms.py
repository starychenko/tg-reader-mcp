# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Search terms shared by the MCP tools: word forms, Ukrainian/Russian spelling, any-word and exact phrases."""
import re

from .lang import tr

# Letters that differ between Ukrainian and Russian spelling of the same word (акція / акции, телевізор / телевизор).
_LETTERS = {"і": "[іиїы]", "и": "[іиїы]", "ї": "[іиїы]", "ы": "[іиїы]", "е": "[еєэ]", "є": "[еєэ]", "э": "[еєэ]",
            "г": "[гґ]", "ґ": "[гґ]", "'": "['ʼ’]?", "ʼ": "['ʼ’]?", "’": "['ʼ’]?"}
_ENDINGS = sorted(("ами", "ями", "ові", "еві", "ого", "ому", "ими", "ої", "ою", "ею", "ах", "ях", "ам", "ям",
                   "ів", "ов", "ей", "ий", "ій", "ом", "ем", "им", "их", "ая", "яя", "ое", "ые", "а", "я", "о",
                   "е", "у", "ю", "і", "и", "ї", "ь", "й", "ы", "є"), key=len, reverse=True)
_TERM = re.compile(r'"([^"]+)"|(\||[^\s|]+)')
_COMMA = re.compile(r"(?<!\d),|,(?!\d)|;")     # "ціна,строк" is two words, "1,5" is one
_AROUND = ",;:?!()«»“”„…"                      # punctuation around a word; signs inside it stay: топ-7, 50%, @name, a link


# a vowel that drops out before the last consonant: подарунок / подарунки, картка / карток, покупець / покупці
_DROPS = re.compile(r"(.{2,}[^аеиіїоуюяєыэё])([ое]?)([кц])")
# і of a closed last syllable is often о in an open one: договір / договору, колір / кольору. Not before й, в, м, х:
# those are endings (останній, останнім, останніх); not before г, which changes itself (каталог / каталозі)
_CLOSED = re.compile(r"(.+)і([бджзклнпрстфцчшщ])")
_OPEN = re.compile(r"(.{3,})о([бджклнпртфчшщ])")
# a word starts and ends at anything but a letter, "_" and digits too: Нові_ціни_2026.xlsx. Written this way and not with
# \m, \M of Postgres, because Python reads the same patterns
_WORD_CHAR = r"[^\W\d_]"
_START, _END = f"(?<!{_WORD_CHAR})", f"(?!{_WORD_CHAR})"
# where an apostrophe may be missing: обєм / об'єм. Only where it is really written: one more optional sign in a short
# word (люди, взяти, узяти, уряд, свято, одяг) leaves the trigram index of the database nothing to go by
_GAP = re.compile(r"(?:(?<![сц]в)(?<=[бпвмф])|(?<=\bз)|(?<=\B[аеєиіїоуюя][рнз])|(?<=\b(?:ар|ін|юр))|(?<=[аеі]д))(?=[яюєї])")
_WHOLE = {"лего", "лєго"}                 # never declined, and what is left of it would find "легко"


def _spell(text: str) -> str:
    return "".join(_LETTERS.get(ch) or re.escape(ch) for ch in text)


def _loose(stem: str) -> str:
    return _spell(_GAP.sub("'", stem))


def _stem(word: str) -> str:
    """A regex for the other forms of a word too: "подарунки" also finds "подарунок", "наявність" - "в наявності"."""
    if m := re.fullmatch(r"([а-яіїєґё'ʼ’-]+-)([а-яіїєґё'ʼ’]{4,})", word):
        return _spell(m[1]) + _stem(m[2])     # only the last part has other forms: екшн-камера / екшн-камери
    if not re.fullmatch(r"[а-яіїєґё'ʼ’]+", word):
        return _spell(word)               # brands in Latin, codes, numbers, @names, links: exact
    if word in _WHOLE:
        return _START + _spell(word)
    end = next((e for e in _ENDINGS if word.endswith(e) and len(word) - len(e) >= 3), "")
    stem = word[:len(word) - len(end)]
    has_ending = end not in ("", "ь")
    if (m := _DROPS.fullmatch(stem)) and (not m[2] and len(stem) <= 5 if has_ending else m[2]):
        return f"{_loose(m[1])}[оеєэ]?{m[3]}"
    if m := re.fullmatch("(.{2,})([іо])ст", stem):         # кількість / кількості
        return _loose(m[1]) + ("[іиїыо]" if m[2] == "і" else "[іо]") + ("с" if len(stem) >= 6 else "ст")
    if not end and (m := _CLOSED.fullmatch(stem)):
        # the form with о is only a noun with an ending: рік / року, but not строк or рокфор; набір / наборами
        start, most = (_START, 2) if len(stem) == 3 else ("", 3)
        return rf"{start}{_loose(m[1])}(?:[іиїы]{m[2]}|ь?о{m[2]}{_WORD_CHAR}{{1,{most}}}{_END})"
    if has_ending and (m := _OPEN.fullmatch(stem)):
        # the form with і has no ending: робота / робіт, сторони / сторін but not сторінка, кольору / колір but not колорит
        start, soft = (m[1][:-1], "ь") if m[1][-1] == "ь" else (m[1], "")
        # a last letter that changes itself is cut, as in any long word below: допоможе / допомога, запрошу / запросити
        last = "" if len(stem) >= 6 and m[2] in "жкчшщ" else m[2]
        return f"{_loose(start)}(?:{soft}о{last}|[іиїы]{m[2]}{_END})"
    if end and len(re.sub("['ʼ’]", "", stem)) <= 3:       # "ціна" is not "офіційна": so little is part of many words
        return _START + _loose(stem)
    return _loose(stem[:-1] if len(stem) >= 6 else stem)   # постачальник / постачальниця, вартість / вартісний


def _pattern(term: str, stem: bool) -> str:
    term = term.lower()
    return _stem(term) if stem else _spell(term)


def parse_query(query: str) -> tuple[list[str], list[list[str]], bool]:
    """A query -> (labels, groups of regex patterns, any_group). Words of one group go together (all of them);
    groups are split by " | " or " або " (any of them): "поставка ціна | форум" = (поставка і ціна) або форум.
    "A phrase in quotes" stays exact. One-letter words are left out: they would match almost everything."""
    labels, groups = [], []
    g_labels, g_pats = [], []

    def close() -> None:
        if g_pats:
            labels.append(tr(" and ", " і ").join(g_labels))
            groups.append(list(g_pats))
        g_labels.clear()
        g_pats.clear()
    # tokens first: "|" or "або" inside quotes is part of the phrase, not a separator
    for m in _TERM.finditer(query.strip()):
        phrase, word = m.group(1), m.group(2)
        for part in [phrase] if phrase else _COMMA.split(word):
            text = part.strip() if phrase else part.strip(_AROUND).rstrip(_AROUND + ".")
            if not phrase and text.lower() in ("|", "або", "or", "или"):
                close()
                continue
            if not text or (not phrase and len(text) < 2 and not text.isdigit()):
                continue                  # a lone letter would match almost everything
            if text not in g_labels:
                g_labels.append(text)
                g_pats.append(_pattern(text, stem=not phrase))
    close()
    if not groups:
        raise ValueError(tr("The query has no words to search for (a word has 2 letters or more).",
                            "У запиті немає слів для пошуку (слова від 2 літер)."))
    if sum(len(g) for g in groups) > 10:
        raise ValueError(tr("Too many words in the query (over 10): narrow the search.", "Забагато слів у запиті (більше 10) - звузь пошук."))
    return labels, groups, len(groups) > 1


def matches(groups: list[list], text: str) -> bool:
    """Python side of the same rule (patterns compiled or not): any group with all its words."""
    return any(all(re.search(p, text) for p in g) for g in groups)
