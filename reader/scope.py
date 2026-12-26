# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Which Telegram account an MCP tool works with. One call reads one account, or every account of the user side by side,
each in its own section. The account sits in a ContextVar set for the length of one run: db(), the caches and the live
API take it from there, and with none chosen they fail instead of reading somebody's chats by default.

With one account nothing here shows: no headings, no mention of accounts in the answers."""
import asyncio
import json
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar

import asyncpg
import httpx

from . import schema
from .accounts import Account, Pools, Tables
from .config import SERVICE_CHATS, cfg
from .lang import CHOOSING, OPENING, tr

BROKEN_OFF = tr("the connection broke in the middle, and whether it was done is not known: look first, then repeat it",
                "звʼязок обірвався посередині, і чи зроблено, невідомо: спершу подивись, потім повторюй")

log = logging.getLogger("mcp.scope")
BUDGET = 40000            # characters of one tool answer (agents cut answers of ~25k tokens)
RESERVE = 3000            # of a section: what stands around its list (state of the collector, roles, hints)
SECTION_SEC = 45.0        # an account that answers no sooner must not hold back the others
FIRST_ACCOUNT = 1         # chat_id and msg_id of decisions made before there were accounts (account_id NULL) are its
# from the tools and from the live API (reader/internal.py) alike
SERVICE_CLOSED = tr("Telegram's own chats (sign-in codes, tokens of bots) are not available",
                    "службові чати Telegram (коди входу, токени ботів) недоступні")
OWNER_CLOSED = tr(f"the owner has closed this chat to the agent; only the owner can open it, {OPENING}",
                  f"власник закрив цей чат для агента; відкрити може лише він, {OPENING}")
# said of any other chat while the mode is on, there is one or not: which of them there are is not told
NOT_CHOSEN = tr(f"the owner lets agents see only chosen chats, and this is not one of them; only the owner adds a chat, {CHOOSING}",
                f"власник дає агентам бачити лише вибрані чати, і цей не з них; додати чат може лише він, {CHOOSING}")
NO_SEARCH = tr("the owner lets agents see only chosen chats, so all of Telegram is not searched", "власник дає агентам бачити лише вибрані чати, тож пошуку по всьому Telegram немає")
PAGING = ("older_than", "offset", "before_msg_id")

current: ContextVar[Account | None] = ContextVar("account", default=None)
several: ContextVar[bool] = ContextVar("several", default=False)      # the user has more than one: answers name it
room: ContextVar[int] = ContextVar("room", default=BUDGET)            # characters the list of this answer may take
# 10 for all accounts together. tries=1: a tool answers with an error at once, it does not wait for the collector
pools = Pools(cfg.mcp_db_url, 10, tries=1)


class Unknown(ValueError):
    """No account has this chat in the database; Telegram may still know it."""


class Refused(ValueError):
    """The live API of an account answered with an error."""

    def __init__(self, text: str, status: int) -> None:
        super().__init__(text)
        self.status = status


def user_id() -> int:
    """Whose data the tools read. The only user so far; later the one the token belongs to."""
    return 1


async def mine() -> list[Account]:
    return [a for a in await pools.all() if a.user_id == user_id()]


def chosen() -> Account:
    a = current.get()
    if a is None:
        raise RuntimeError("no account chosen")
    return a


async def db() -> Tables:
    """Tables of the current account."""
    return await pools.get(chosen())


async def user_db() -> Tables:
    """Tables of the user (directory, decisions, audit, tool_calls), whatever the account."""
    return await pools.user(user_id())


async def only_chosen() -> bool:
    """Whether agents see only the chats the owner has chosen."""
    return bool(await (await user_db()).fetchval("SELECT 1 FROM chosen_only"))


async def some_only() -> str:
    """After an answer that may be taken for the whole: that it is not."""
    return tr(" The owner lets agents see only the chats they have chosen.", " Власник дає агентам бачити лише вибрані чати.") if await only_chosen() else ""


async def refuse_closed(chat_id: int) -> None:
    """Whatever the tool, a chat hidden from the agent is refused before anything of it is read or asked for. While no account is
    chosen yet, one chosen in any of them passes: resolve_chat() asks again in its own."""
    if chat_id in SERVICE_CHATS:
        raise ValueError(SERVICE_CLOSED)
    r = await (await (db() if current.get() else user_db())).fetchrow(
        f"SELECT EXISTS (SELECT 1 FROM closed_chats WHERE chat_id = $1::bigint) AS closed, {schema.visible('$1::bigint')} AS seen", chat_id)
    if r["closed"]:
        raise ValueError(OWNER_CLOSED)
    if not r["seen"]:
        raise ValueError(NOT_CHOSEN)


@contextmanager
def using(a: Account, many: bool = False, space: int = BUDGET):
    tokens = [(v, v.set(x)) for v, x in ((current, a), (several, many), (room, space))]
    try:
        yield
    finally:
        for v, t in tokens:
            v.reset(t)


def quoted(a: Account) -> str:
    return json.dumps(_plain(a.title), ensure_ascii=False)


def account_arg() -> str:
    """For hints with the arguments of the next call: ', account="..."', nothing with one account."""
    return f", account={quoted(chosen())}" if several.get() else ""


def account_note(before: str = "", after: str = "") -> str:
    """The account in an answer: 'акаунт "..."', nothing with one account."""
    return tr(f"{before}account {quoted(chosen())}{after}",
              f"{before}акаунт {quoted(chosen())}{after}") if several.get() else ""


def account_tip() -> str:
    """For the hints of a section cut short: the account alone has the whole answer to itself."""
    return tr(f" or add account={quoted(chosen())}", f" або додай account={quoted(chosen())}") if room.get() < BUDGET else ""


def explain(e: Exception) -> str:
    if isinstance(e, asyncpg.PostgresError):
        return "\n".join(filter(None, (f"{type(e).__name__}: {e}", *getattr(e, "__notes__", ()))))
    if isinstance(e, httpx.HTTPError):
        return tr(f"Telegram is not available now ({type(e).__name__}), try later",
                  f"Telegram зараз недоступний ({type(e).__name__}), спробуй пізніше")
    return str(e) if isinstance(e, ValueError) else tr(f"failure: {type(e).__name__}", f"збій: {type(e).__name__}")


# ---------- which account ----------
def _plain(title: str) -> str:
    return " ".join(title.split())


def given(v) -> str | None:
    """An argument as text; None for one left out or blank."""
    return (str(v).strip() or None) if v else None


def titles(accs: list[Account]) -> str:
    return "; ".join(f"{quoted(a)} (id {a.id})" for a in accs)


def named(accs: list[Account], account: str) -> Account:
    """By title, else (a number) by id, else by a part of the title."""
    s = _plain(account).lower()
    hit = [a for a in accs if _plain(a.title).lower() == s]
    if not hit:
        hit = [a for a in accs if str(a.id) == s] if s.isdigit() else [a for a in accs if s in a.title.lower()]
    if len(hit) == 1:
        return hit[0]
    why = tr("matches several", "підходить до кількох") if hit else tr("not found", "не знайдено")
    raise ValueError(tr(f'account "{account}" {why}. Accounts: {titles(hit or accs)}',
                        f'акаунт "{account}" {why}. Акаунти: {titles(hit or accs)}'))


def as_shown(expr: str) -> str:
    """SQL for a name as an answer may show it (titled() and someone() in mcp_server): copied from there, it is found.
    Both sides of a comparison go through it."""
    return f"translate({expr}, E'|\\n', '/ ')"


async def _holds(a: Account, chat: str) -> asyncpg.Record:
    """Whether the account has the chat: exact, saved, both (exact and saved); all NULL when it has not, or when agents do not see it
    there. A closed one counts: it is refused by that name."""
    source, exact, seen = "dialogs", "true", f"({schema.visible('d.id')} OR d.id IN (SELECT chat_id FROM closed_chats))"
    if re.fullmatch(r"-?\d+", chat):
        source, where, args = "(SELECT id FROM dialogs UNION SELECT id FROM chats WHERE enabled)", "id = $1", [int(chat)]
    elif chat.startswith("@"):
        where, args = "lower(username) = lower($1)", [chat[1:]]
    else:   # by name, as resolve_chat finds it
        like = chat.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        source, seen = "v_dialogs", "true"   # without the hidden ones
        exact = f"lower({as_shown('title')}) = lower({as_shown('$1')})"
        where, args = f"{as_shown('title')} ILIKE '%' || {as_shown('$2')} || '%'", [chat, like]
    try:
        r = await (await pools.get(a)).fetchrow(
            f"SELECT bool_or(exact) AS exact, bool_or(saved) AS saved, bool_or(exact AND saved) AS both, min(id) AS id FROM ("
            f"SELECT id, {exact} AS exact, EXISTS (SELECT 1 FROM open_chats c WHERE c.id = d.id) AS saved "
            f"FROM {source} d WHERE {where} AND {seen}) x", *args)
    except (asyncpg.PostgresError, asyncpg.InterfaceError, OSError) as e:   # OSError: TimeoutError too
        if isinstance(e, asyncpg.DataError):   # a number too long for an id: the argument, not the database
            raise
        log.warning("account %s: %s: %s", a.id, type(e).__name__, e)
        raise ValueError(tr(f"the data of account {quoted(a)} cannot be read now, so it is not known whether this chat is there. "
                            "Name the account you need with the parameter account.",
                            f"дані акаунта {quoted(a)} зараз не читаються, тож невідомо, чи є там цей чат. "
                            "Вкажи потрібний акаунт параметром account.")) from e
    if chat.startswith("@") and r["id"] is not None:   # before any word of the accounts that have it
        await refuse_closed(r["id"])
    return r


async def pick(account: str | int | None, chat: str | int | None, strict: bool = False) -> Account:
    """The account named, the only one, or the one that has the chat. When several have it, the one that saves it;
    strict (a tool that changes something): never a preference, an error."""
    accs, account, chat = await mine(), given(account), given(chat)
    if not accs:
        raise ValueError(tr("no Telegram accounts are connected", "немає підключених акаунтів Telegram"))
    if chat and re.fullmatch(r"-?\d{1,18}", chat):
        await refuse_closed(int(chat))
    if account:
        return named(accs, account)
    if len(accs) == 1:
        return accs[0]
    if not chat:
        raise ValueError(tr(f"give chat or account. Accounts: {titles(accs)}",
                            f"вкажи chat або account. Акаунти: {titles(accs)}"))
    found = list(zip(accs, await asyncio.gather(*(_holds(a, chat) for a in accs))))
    exact = any(r["exact"] for _, r in found)   # an exact title wins over a part of one, as inside one account
    hit = [(a, r["both"] if exact else r["saved"]) for a, r in found if (r["exact"] if exact else r["exact"] is not None)]
    if not hit:
        if chat.startswith("@") and await only_chosen():
            raise Unknown(NOT_CHOSEN)
        raise Unknown(tr(f'chat "{chat}" is not in any of the accounts; see list_chats.',
                         f'чат "{chat}" не знайдено в жодному акаунті; дивись list_chats.') + await some_only())
    if len(hit) > 1 and not strict:
        hit = [x for x in hit if x[1]] or hit
    if len(hit) > 1:
        raise ValueError(tr(f'chat "{chat}" is in several accounts: {titles([a for a, _ in hit])}. Add account.',
                            f'чат "{chat}" є в кількох акаунтах: {titles([a for a, _ in hit])}. Додай account.'))
    return hit[0][0]


# ---------- running a tool ----------
async def run(call, scope: str, args: dict, *, live: bool = False, strict: bool = False, chat_optional: bool = False):
    """call() for the account or accounts that the arguments mean. scope: "all" - without a chat every account answers;
    "chat" - one account; "any" - what is the same for all of them; "user" - data shared by the accounts, none is chosen.
    chat_optional: a tool of one account that also works without a chat, and then needs no account."""
    if scope == "user":
        return await call()
    account, chat, accs = given(args.get("account")), given(args.get("chat")), await mine()
    if len(accs) > 1 and not account:
        if scope == "any":
            return await _any(call, accs)
        if not chat and scope == "all":
            if any(args.get(k) for k in PAGING):
                raise ValueError(tr(f"page one account at a time: add account. Accounts: {titles(accs)}",
                                    f"гортай один акаунт: додай account. Акаунти: {titles(accs)}"))
            return await _sections(call, accs)
        if chat_optional and not args.get("chat"):   # a decision without a source: no account to choose
            return await call()
    try:
        a = await pick(account, chat, strict)
    except Unknown:
        if live and re.fullmatch(r"-?\d+|@.+", chat):
            return await _first(call, chat, accs)
        raise
    with using(a, len(accs) > 1):
        return await call()


async def _first(call, chat: str, accs: list[Account]):
    """A chat that is in no table (a public one, or a new one): Telegram is asked account by account until one opens it."""
    errors = []
    for a in accs:
        with using(a, True):
            try:
                return await call()
            except (Refused, httpx.HTTPError) as e:
                if isinstance(e, Refused) and e.status not in (400, 502):   # the chat was opened: the answer is final
                    raise
                errors.append(f"{_plain(a.title)}: {explain(e)}")
    raise ValueError(tr(f'chat "{chat}" did not open in any account. ',
                        f'чат "{chat}" не відкрився в жодному акаунті. ') + "; ".join(errors))


async def _any(call, accs: list[Account]):
    """The first account that can answers: one may be out of free searches, or have no Premium for them."""
    errors = []
    for a in accs:
        with using(a, True):
            try:
                return await call()
            except (ValueError, httpx.HTTPError) as e:
                errors.append((_plain(a.title), explain(e)))
    raise ValueError(errors[0][1] if len({text for _, text in errors}) == 1 else "; ".join(f"{title}: {text}" for title, text in errors))


async def _sections(call, accs: list[Account]) -> str:
    """Every account at once, each task with a context of its own. A failure is the text of its section; when all
    fail, the call fails."""
    share = BUDGET // len(accs)

    async def one(a: Account) -> tuple[str, Exception | None]:
        head, err = tr(f"=== Account: {_plain(a.title)} ===\n", f"=== Акаунт: {_plain(a.title)} ===\n"), None
        with using(a, True, max(share - RESERVE, share // 2)):
            try:
                async with asyncio.timeout(SECTION_SEC):
                    text = head + (await call()).strip("\n")
            except TimeoutError as e:
                err = ValueError(tr(f"the account did not answer in {SECTION_SEC:g} s, its data is not here; try later",
                                    f"акаунт не відповів за {SECTION_SEC:g} с, його даних тут немає; спробуй пізніше"))
                err.__cause__, text = e, f"{head}{err}"
            except Exception as e:  # noqa: BLE001
                text, err = head + explain(e), e
                if not isinstance(e, (ValueError, asyncpg.PostgresError, httpx.HTTPError)):
                    log.exception("account %s", a.id)
            if len(text) > share - 2:   # its paging hint goes too: it would skip the lines cut here
                end = tr(f"\n... [section cut; in full: add account={quoted(a)}]",
                         f"\n... [розділ обрізано; повністю: додай account={quoted(a)}]")
                text = text[:share - 2 - len(end)]
                text = text[:max(text.rfind("\n"), len(head))] + end
            return text, err
    done = await asyncio.gather(*(one(a) for a in accs))
    errors = [e for _, e in done if e is not None]
    if len(errors) == len(accs):
        texts = [explain(e) for e in errors]
        raise ValueError(texts[0] if len(set(texts)) == 1 and not isinstance(errors[0].__cause__, TimeoutError) else
                         "; ".join(f"{_plain(a.title)}: {t}" for a, t in zip(accs, texts))) from errors[0]
    return "\n\n".join(text for text, _ in done)
