# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Groups of people in the directory: what a name of one may be, and the changes the tools and the panel make alike.
Whatever takes con works inside the caller's transaction."""
import re
import unicodedata

import asyncpg

NAME = 60         # characters of a name
PER_PERSON = 20   # groups of one person
# letters and symbols that show an empty space: Braille, Hangul (two more become these in NFKC), hieroglyphs;
# then letters that show a sign: clicks, saltillo, two middle dots
_ALIKE = str.maketrans("\u2800\u115f\u1160\U00013441\U00013442\u01c0\u01c1\u01c2\u01c3\ua78b\ua78c\ua78f\u1427", "     ||||''··")
# Latin and Greek letters that look like Ukrainian ones, small or capital: "Iрина" is often typed with a Latin I
_ALIKE |= str.maketrans("abcehiklmoptxy" "\u03b1\u03b2\u03b5\u03b7\u03b9\u03ba\u03bc\u03bf\u03c1\u03c4\u03c5\u03c7", "авсенікімортху" "авенікмортух")
_ALIKE |= str.maketrans("’‘`′", "''''")   # an apostrophe as different keyboards write it


def as_seen(name: str) -> str:
    """A name as the eye tells it from another, to compare and not to show: no case, no accents, nothing invisible, one
    alphabet for the letters that look the same, and every modifier letter (Lm: U+02BC and the like) is an apostrophe."""
    seen = ((c, unicodedata.category(c)) for c in unicodedata.normalize("NFKC", name))
    letters = "".join("'" if kind == "Lm" else c for c, kind in seen if c.isspace() or kind not in ("Cc", "Cf", "Cn", "Mn", "Me"))
    return " ".join(letters.lower().translate(_ALIKE).split())


def clean(name: str) -> str:
    """A name as it is kept: one line, single spaces, nothing invisible but what joins an emoji. Empty when nothing is left."""
    kept = (" " if c.isspace() else c for c in unicodedata.normalize("NFC", name)
            if c.isspace() or c == "\u200d" or unicodedata.category(c) not in ("Cc", "Cf", "Cs"))
    return " ".join("".join(kept).split()).strip("\u200d")


def key(name: str) -> str:
    """What makes two names one group. Kept in a column: lower() of SQLite knows Latin only, and an index on a function of ours
    would close the file to every other program."""
    return clean(name).lower()


def called(name: str, have: dict[str, tuple[int, str]]) -> tuple[int, str] | None:
    """The group of this name in any case, or the only one whose name looks the same. have: see locked()."""
    alike = [g for g in have.values() if as_seen(g[1]) == as_seen(name)]
    return have.get(key(name)) or (alike[0] if len(alike) == 1 else None)


def from_depts(rows) -> tuple[dict[str, str], dict[tuple[str, int], None]]:
    """The one department a person had, of (id of the entry, department), as names by key and members: " / " stood between two."""
    names, members = {}, {}
    for entry, dept in rows:
        for part in re.split(r"\s/(?=\s)", dept):
            if name := clean(part):
                name = name if len(name) <= NAME else name[:NAME - 1].rstrip() + "…"
                names.setdefault(key(name), name)
                members[key(name), entry] = None
    return names, members


async def locked(con) -> dict[str, tuple[int, str]]:
    """Every group there is: key -> (id, name), by name. None of them is renamed or deleted until the transaction ends."""
    rows = await con.fetch("SELECT id, name, key FROM people_groups ORDER BY id FOR UPDATE")
    return {r["key"]: (r["id"], r["name"]) for r in sorted(rows, key=lambda r: r["key"])}


async def make(con, name: str) -> int | None:
    """None: there is one of this name."""
    return await con.fetchval("INSERT INTO people_groups (name, key) VALUES ($1, $2) ON CONFLICT (key) DO NOTHING RETURNING id", clean(name), key(name))


async def found_or_made(con, names: list[str]) -> list[int]:
    """Ids of the groups of these names, those there are not are made."""
    have = await locked(con)
    there = [g for n in names if (g := called(n, have))]
    wanted = {key(n): n for n in reversed(names) if not called(n, have)}   # of two spellings the first
    for k in sorted(wanted):   # in one order: two such calls at once do not wait for each other
        await make(con, wanted[k])
    made = await con.fetch("SELECT id FROM people_groups WHERE key = ANY($1::text[])", list(wanted))
    return list({g[0] for g in there} | {r["id"] for r in made})


async def counted(con) -> list:
    """id, name and n, how many people are in it; by name."""
    return await con.fetch("SELECT g.id, g.name, count(m.group_id) AS n FROM people_groups g LEFT JOIN people_group_members m ON m.group_id = g.id "
                           "GROUP BY g.id, g.name, g.key ORDER BY g.key")


async def of_person(con, entry: int) -> list[str]:
    return [r["name"] for r in await con.fetch("SELECT g.name FROM people_groups g JOIN people_group_members m ON m.group_id = g.id "
                                               "WHERE m.directory_id = $1 ORDER BY g.key", entry)]


async def put(con, entry: int, ids: list[int]) -> None:
    """These groups and no others for a person."""
    await con.execute("DELETE FROM people_group_members WHERE directory_id = $1 AND NOT (group_id = ANY($2::int[]))", entry, ids)
    await con.execute("INSERT INTO people_group_members (group_id, directory_id) SELECT id, $1::int FROM people_groups "
                      "WHERE id = ANY($2::int[]) ON CONFLICT DO NOTHING", entry, ids)


async def rename(con, group: int, name: str) -> bool:
    """False: another group has this name."""
    try:
        async with con.transaction():   # a savepoint: the caller goes on after a refusal
            await con.execute("UPDATE people_groups SET name = $2, key = $3 WHERE id = $1", group, clean(name), key(name))
    except asyncpg.UniqueViolationError:
        return False
    return True


async def merge(con, group: int, into: int) -> None:
    await con.execute("INSERT INTO people_group_members (group_id, directory_id) SELECT $2::int, directory_id FROM people_group_members "
                      "WHERE group_id = $1 ON CONFLICT DO NOTHING", group, into)
    await delete(con, group)


async def delete(con, group: int) -> None:
    """The people stay in the directory."""
    await con.execute("DELETE FROM people_groups WHERE id = $1", group)
