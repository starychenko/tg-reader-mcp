"""The marks an agent may write in a message: python tests/markup.py"""
from reader.markup import broken, of, parse, ranges, words


def seen(source: str, links: bool = True) -> tuple[str, list]:
    """The text, and of each piece of formatting the words it covers in place of the numbers."""
    text, found = parse(source, links)
    return text, [(kind, words(text, start, n)) + ((extra,) if extra else ()) for kind, start, n, extra in found]


A = "https://shop.example/a"
SAME = [   # nothing in it makes a pair: it is sent as it is written
    "snake_case_name and __init__.py", "2 * 3 * 4", "2**3**4", "f(**kwargs, **more)", "f(*args)", "a*b*c", "* one\n* two", "- one\n- two", "****", "**", "_", "~a~ ~~~b~~~",
    "**two\n\nparagraphs**", "** a **", "``a`` ` `", "```\nno end", "``` two words\na\n```", ">", "a > b", f"{A}/_next_/x_y_?_a_=1", f"[ ]({A})", "[a](b)", "[a] (https://shop.example)",
    "[a](tg://resolve?domain=a)", "[a](javascript:alert)", "[a](ftp://shop.example)", f"[a\nb]({A})", "C:\\temp\\new"]
MARKED = {
    "**a** *b* _c_ ~~d~~ `e`": ("a b c d e", [("bold", "a"), ("italic", "b"), ("italic", "c"), ("strike", "d"), ("code", "e")]),
    "(**a**), \"*b*\".": ("(a), \"b\".", [("bold", "a"), ("italic", "b")]),
    "**one\ntwo**": ("one\ntwo", [("bold", "one\ntwo")]),
    # one inside another: the innermost is closed first, and one without a pair is only a character
    "***a***": ("a", [("bold", "a"), ("italic", "a")]),
    "**a *b***": ("a b", [("bold", "a b"), ("italic", "b")]),
    "*a **b***": ("a b", [("italic", "a b"), ("bold", "b")]),
    "**a _b: 5**": ("a _b: 5", [("bold", "a _b: 5")]),
    "**a *b** c*": ("a *b c*", [("bold", "a *b")]),
    "_a *b* c_": ("a b c", [("italic", "a b c")]),
    # no marks inside code, and no code that is bold
    "`a *b* [c](d) \\*`": ("a *b* [c](d) \\*", [("code", "a *b* [c](d) \\*")]),
    "**a `b` c**": ("a b c", [("bold", "a "), ("code", "b"), ("bold", " c")]),
    "a\n```python\n  x = *1*\n\n> y\n```\nb": ("a\n  x = *1*\n\n> y\nb", [("pre", "  x = *1*\n\n> y", "python")]),
    "```\na\n```": ("a", [("pre", "a")]),
    # a quote: every line of it, with marks, and a block of code is no block there
    "> a\n>*b*\n>\n> c\n\nd": ("a\nb\n\nc\n\nd", [("quote", "a\nb\n\nc"), ("italic", "b")]),
    "a\n> ```\n> b\n> ```": ("a\n```\nb\n```", [("quote", "```\nb\n```")]),
    f"[a]({A}) and [b]({A}_(b)?c=1#d)": ("a and b", [("link", "a", A), ("link", "b", f"{A}_(b)?c=1#d")]),
    f"**[a *b* `c`]({A})**": ("a b c", [("bold", "a b c"), ("link", "a b c", A), ("italic", "b")]),
    f"![a]({A}/x\\_y)": ("!a", [("link", "a", f"{A}/x_y")]),
    f"*{A}/x_y_z*": (f"{A}/x_y_z", [("italic", f"{A}/x_y_z")]),
    "\\*a\\* \\_ \\~ \\` \\[a\\](b) \\\\": ("*a* _ ~ ` [a](b) \\", []),
    "\\> a": ("> a", []),
    # counted as Telegram counts: an emoji is two
    "\U0001f389 **ціна** \U0001f389\U0001f389 *є*": ("\U0001f389 ціна \U0001f389\U0001f389 є", [("bold", "ціна"), ("italic", "є")])}
for source in SAME:
    assert parse(source) == (source, []), (source, parse(source))
for source, want in MARKED.items():
    assert seen(source) == want, (source, seen(source))
assert parse("\U0001f389 **a**")[1] == [("bold", 3, 1, None)]

# an address the owner could take for another one is refused, not sent as text
for url in ("https://b\u0430nk.example", "https://bank.example@shop.example", "https://a:b@shop.example", "https://shop.example\\.bank.example", "https://", "https:///a",
            "https://shop.example/\u0446\u0456\u043d\u0430", "https://bank.example%2F.shop.example", "http://[::1]/"):
    try:
        raise AssertionError((url, parse(f"[a]({url})")))
    except ValueError as e:
        assert "ASCII" in str(e), (url, e)
assert seen("[a](http://xn--80ak6aa92e.example:8080/%D1%86)")[1] == [("link", "a", "http://xn--80ak6aa92e.example:8080/%D1%86")]

# a draft hides no address
assert seen(f"**see [the *price*]({A})**", links=False) == (f"see the price ({A})", [("bold", f"see the price ({A})"), ("italic", "price")])

# marks are marks only when it is asked for
assert of({"text": " **a** "}) == ("**a**", []) and of({"text": " **a** ", "markdown": True}) == ("a", [("bold", 0, 1, None)])

# an address with marks inside it is another one without them
for source, want in {"https://bank.example.**shop.example**/a": ["https://bank.example.shop.example/a"], "bank.example._shop.example_, `bank`.example": ["bank.example.shop.example", "bank.example"],
                     "https:**//shop.example**": ["https://shop.example"], f"bank.example.[shop.example]({A})": ["bank.example.shop.example"],
                     "mybank.example чи **bank**.example": ["bank.example"], f"**{A}**, (*{A}*). `{A}`! \u00ab_{A}/x\\_y_\u00bb": [],
                     "**1.** Ціни\n2**.**5, a**b**c": [], "**2 * 3.**": [],
                     "http 203.0.113.**7**/login, 1.2.**3**, 1.2.3.4.**5**": ["203.0.113.7/login"],
                     # the words of a link lead where it does, the same words beside it do not
                     f"\U0001f600 [bank.**example**]({A}), [**bank**.example, x]({A})": [], f"\U0001f600 [bank.example]({A}) bank.**example**": ["bank.example"]}.items():
    assert broken({"text": source, "markdown": True}) == want and not broken({"text": source}), (source, broken({"text": source, "markdown": True}))

# to be compared: in other pieces, in another order, an address written otherwise
assert ranges([("link", 4, 1, "https://Shop.example"), ("bold", 2, 2, None), ("bold", 0, 2, None)]) == [["bold", 0, 4, None], ["link", 4, 1, "https://shop.example/"]]
assert ranges([("bold", 0, 2, None)]) != ranges([("bold", 0, 3, None)]) and ranges([("pre", 0, 1, "")]) == ranges([("pre", 0, 1, None)])
assert ranges([("link", 0, 1, "http://[a")]) == [["link", 0, 1, "http://[a"]]
print("markup: ok")
