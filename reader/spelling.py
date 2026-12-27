# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""One name in its different spellings: Богдан, Bohdan and Bogdan, Юлія and Yuliia, Сергій and Sergey. Its other forms (Александр, Саша for
Олександр) are not here: whoever asks knows them better than a list would."""
import re
import unicodedata
from functools import lru_cache

# letters of one look on two keyboards; a word that has both alphabets was typed on the wrong one
_LATIN, _CYRILLIC = "abceihkmoptxy", "авсеінкмортху"
_TYPED = (str.maketrans(_LATIN, _CYRILLIC), str.maketrans(_CYRILLIC, _LATIN))
# letters that Latin writes with two; looked for before the single ones
_PAIRS = [(re.compile(pair), one) for pair, one in (("shch|sch|sh", "š"), ("ch", "č"), ("zh", "ž"), ("kh", "h"), ("ph", "f"), ("ck", "k"))]
# without accents: й is и here, ї is і. г and х are one sound, as h and g are written for both
_LETTERS = str.maketrans({**dict(zip("абвгґдежзиіклмнопрстуфхыэ", "abvhhdežziiklmnoprstufhie", strict=True)), "є": "ie", "ю": "iu", "я": "ia", "ц": "ts", "ч": "č", "ш": "š",
                          "щ": "š", "ь": "", "ъ": "", "g": "h", "w": "v", "y": "i", "j": "i", "c": "k", "q": "k", "x": "ks"} | dict.fromkeys("'’ʼ‘`′"))
_ENDING = "į"   # Сергій, Сергей, Serhii: the same as a single i (Dmitry), but a whole word, and Юрій is not looked for in "Юристи"
_DOUBLED = (re.compile(r"([^\W\d_])\1+"), r"\1")   # Anna, Mariia
_SOUNDS = [(re.compile(what), to) for what, to in (
    (r"\B[ie]i\b", _ENDING), _DOUBLED, (r"\bie", "e"), (r"\Bi([eu])", r"\1"), _DOUBLED)]   # Yevhen, Evgen; Сергєєв, Сергеев
_FIRST = re.compile(r"(?<![^\W_])ё")   # Ёлкин: Елкин, Yolkin
_SOFT = re.compile("ё|ьо")
_SOFT_O = re.compile(r"\Bio\B")   # Альона, Алёна: written with an e as well as with an o


def _cyrillic(word: str) -> int:
    return sum(0x400 <= ord(c) < 0x500 for c in word)


def _one_keyboard(word: re.Match) -> str:
    typed = word[0].translate(_TYPED[_cyrillic(word[0]) * 2 < len(word[0])])
    return typed if _cyrillic(typed) in (0, len(typed)) else word[0]


@lru_cache(20000)
def _words(text: str) -> tuple[frozenset[str], ...]:
    """Of every word, how it sounds: mostly in one way."""
    text = unicodedata.normalize("NFKC", text.replace("´", "'")).lower()
    text = re.sub(r"[^\W\d_]+", _one_keyboard, text)
    ways = []
    for vowel, first in (("e", "e"), ("o", "io")):
        way = _SOFT.sub("io", _FIRST.sub(first, text))
        way = "".join(c for c in unicodedata.normalize("NFD", way) if not unicodedata.combining(c))
        for pair, one in _PAIRS:
            way = pair.sub(one, way)
        way = _SOFT_O.sub(vowel, way.translate(_LETTERS).replace("_", " "))
        for what, to in _SOUNDS:
            way = what.sub(to, way)
        ways.append(re.findall(r"\w+", way))
    return tuple(map(frozenset, zip(*ways, strict=True)))


def _begins(word: str, name: str) -> bool:
    whole, name = word.replace(_ENDING, "i"), name.replace(_ENDING, "i")
    return whole == name or len(word) > 3 and whole == word and name.startswith(word)


def alike(query: str, name: str) -> bool:
    """Whether every word of the query begins a word of the name, in any order and spelling; a short one has to be the whole word."""
    there = _words(name)
    return bool(asked := _words(query)) and all(any(_begins(w, x) for ways in there for x in ways for w in word) for word in asked)
