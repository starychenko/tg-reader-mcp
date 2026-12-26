# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""tg-reader-mcp: the owner's Telegram for an AI agent, in one program."""
import argparse
import asyncio
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import sys
import zlib
from pathlib import Path

from . import home


def _terminal() -> None:
    """Any letters and the colours of the QR code, in an old console of Windows too."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if sys.platform == "win32":
        import ctypes
        k32, mode = ctypes.windll.kernel32, ctypes.c_ulong()
        out = k32.GetStdHandle(-11)
        if k32.GetConsoleMode(out, ctypes.byref(mode)):
            k32.SetConsoleMode(out, mode.value | 4)


def command() -> list[str]:
    """How a client starts it. The full path: an application with windows does not know the PATH of a terminal."""
    if Path(sys.argv[0]).suffix == ".py":   # python -m reader.lite
        return [sys.executable, "-m", __package__]
    here = shutil.which(sys.argv[0]) or shutil.which(home.NAME) or home.NAME
    return [str(Path(here).absolute()) if os.path.exists(here) else here]


def snippets(cmd: str, *args: str) -> str:
    from ..lang import tr
    server, name = {"command": cmd, "args": list(args)}, "telegram"
    env = {"TG_READER_HOME": str(home.HOME)} if os.environ.get("TG_READER_HOME") else {}
    if env:
        server["env"] = env
        # another name: a client has one server under one. Of letters that every client takes
        name += "-" + (re.sub(r"[^a-z0-9]+", "-", home.HOME.name.lower()).strip("-") or f"{zlib.crc32(str(home.HOME).encode()):08x}")
    # in quotes always: Git Bash takes the backslashes out of a path without them
    quoted = (lambda x: f'"{x}"') if os.name == "nt" else shlex.quote
    # -e is not the last one: where "--" gets lost (claude.ps1 of npm), it would take what follows for one more variable
    line = " ".join(["claude mcp add", *(f"-e {k}={quoted(v)}" for k, v in env.items()), f"--scope user {name} --", *map(quoted, (cmd, *args))])
    toml = "\n".join([f"[mcp_servers.{name}]", f"command = {json.dumps(cmd)}", *([f"args = {json.dumps(args)}"] if args else []), "startup_timeout_sec = 60", "tool_timeout_sec = 120",
                      *(["env = { " + ", ".join(f"{k} = {json.dumps(v)}" for k, v in env.items()) + " }"] if env else [])])
    return tr(f"""Claude Code:

{line}

Claude Desktop (Settings - Developer - Edit Config), Cursor (~/.cursor/mcp.json); restart the application after that:

{json.dumps({"mcpServers": {name: server}}, indent=2)}

Codex (~/.codex/config.toml):

{toml}
""", f"""Claude Code:

{line}

Claude Desktop (Налаштування - Developer - Edit Config), Cursor (~/.cursor/mcp.json); після цього перезапусти програму:

{json.dumps({"mcpServers": {name: server}}, indent=2)}

Codex (~/.codex/config.toml):

{toml}
""")


async def _with_db(call, *args):
    from . import store
    pool = await store.open_db(home.DATABASE)
    try:
        return await call(pool, *args)
    finally:
        await pool.close()


async def cmd_login(args) -> None:
    from ..lang import tr
    from .login import login
    await login(args.phone, args.new_app)
    print(tr(f"Done. Now connect an agent:\n\n{snippets(*command())}", f"Готово. Тепер підключи агента:\n\n{snippets(*command())}"))


async def cmd_connect(_args) -> None:
    print(snippets(*command()))


def _not_yet() -> str:
    from ..lang import tr
    return tr("The chats and folders are not known yet: they are read when the program connects. Run tg-reader-mcp login, then "
              "tg-reader-mcp serve for a minute, or open an AI client.",
              "Чати й папки ще невідомі: вони читаються, коли програма підключиться. Запусти tg-reader-mcp login, потім "
              "tg-reader-mcp serve на хвилину або відкрий AI-клієнт.")


async def cmd_folders(_args) -> None:
    from .login import Stop, ask_folders, save_folders

    async def folders(pool) -> None:
        names = await pool.fetchval("SELECT value FROM state WHERE key = 'folders'")
        if names is None:
            raise Stop(_not_yet())
        await save_folders(pool, await ask_folders(pool, json.loads(names)))
    await _with_db(folders)


async def _find(pool, chat: str, unknown: bool = False, more: str = "") -> tuple[list[int], str]:
    """The chat by its number, @name or title; with it the group it grew out of, under the same title.
    unknown: a number that is in no list will do, without a title. more: another table where it may be."""
    from ..lang import tr
    from .login import Stop
    where, arg = ("id = $1", int(chat)) if re.fullmatch(r"-?\d{1,18}", chat) else \
        ("lower(username) = lower($1)", chat[1:]) if chat.startswith("@") else ("lower(title) = lower($1)", chat)
    known = "SELECT id, title, username FROM dialogs"
    known += " UNION ALL SELECT chat_id, title, NULL FROM closed_chats WHERE chat_id NOT IN (SELECT id FROM dialogs)"   # one the account is not in any more
    if more:
        known += f" UNION ALL SELECT chat_id, title, NULL FROM {more} WHERE chat_id NOT IN (SELECT id FROM dialogs UNION SELECT chat_id FROM closed_chats)"
    known = f"({known})"
    rows = await pool.fetch(f"SELECT id, title FROM {known} x WHERE {where}", arg)
    if not rows and not isinstance(arg, int) and not chat.startswith("@"):
        rows = await pool.fetch(f"SELECT id, title FROM {known} x WHERE strpos(lower(title), lower($1)) > 0 ORDER BY title LIMIT 20", chat)
    if len(rows) != 1:
        for r in rows:
            print(f"{r['id']:>16}  {line(r['title'])}")
        if not rows and isinstance(arg, int) and unknown:
            return [arg], ""
        raise Stop(tr("There are several, give the number.", "Таких кілька, вкажи номер.") if rows else
                   _not_yet() if not await pool.fetchval("SELECT count(*) FROM dialogs") else
                   tr(f"There is no such chat: {chat}.", f"Такого чату немає: {chat}."))
    kin = {int(r["key"].split(":")[1]): int(r["value"]) for r in await pool.fetch("SELECT key, value FROM state WHERE key LIKE 'migrated:%'")}
    ids, n = {rows[0]["id"]}, 0
    while n != len(ids):
        n = len(ids)
        ids |= {x for pair in kin.items() if ids & set(pair) for x in pair}
    return sorted(ids), rows[0]["title"]


def plain(text: str) -> str:
    """A name or a message is of somebody else, and an agent may have written it: nothing in it may command the terminal."""
    return "".join(c if c == "\n" or c.isprintable() else " " for c in text)


def line(text: str) -> str:
    return plain(" ".join(text.split()))


def nobody() -> bool:
    """No copy of the program is connected, so there is no one to do in Telegram what is asked here."""
    from . import owner
    if (lock := owner.take(home.LOCK)) is None:
        return False
    os.close(lock)
    return True


async def _taken(pool, take):
    """take(con) takes something from agents and returns how that ended with what they have scheduled there and is still to be sent (ahead.py).
    That is cancelled with it; a person is asked first."""
    from .. import ahead
    from ..lang import tr
    from .login import person, yes
    cancel = None if person() else True
    while True:
        try:
            async with pool.acquire() as con, con.transaction():
                done, left = await take(con)
                n = await ahead.settle(con, left, cancel, "terminal")
            break
        except ahead.Ahead as e:
            print(tr(f"Messages there that agents have scheduled and that are still to be sent: {e.n}.", f"Повідомлень, які агенти там відклали і які ще не надіслано: {e.n}."))
            cancel = await yes(tr("Cancel them? Enter or y - yes, n - no, let them go: ", "Скасувати їх? Enter або т - так, н - ні, хай ідуть: ")) is not False
    if n:
        print(tr(f"Scheduled messages being cancelled: {n}.", f"Скасовуються відкладені повідомлення: {n}.") + (tr(
            f" No copy of the program is connected to Telegram: open the AI client or run {home.NAME} serve before their time, or Telegram will send them.",
            f" Жодна копія програми зараз не підключена до Telegram: відкрий AI-клієнт або запусти {home.NAME} serve, поки не настав їхній час, інакше Telegram їх надішле.") if nobody() else ""))
    return done


async def cmd_close(args) -> None:
    from .. import ahead, journal
    from ..lang import tr

    async def close(pool) -> None:
        if not args.chat:
            rows = await pool.fetch("SELECT chat_id, coalesce(d.title, c.title) AS title FROM closed_chats c LEFT JOIN dialogs d ON d.id = c.chat_id "
                                    "ORDER BY 2, 1")
            print("\n".join(f"{r['chat_id']:>16}  {line(r['title'])}" for r in rows)
                  or tr("No chat is closed to the agent.", "Жодного чату не закрито для агента."))
            return
        if args.delete:   # only to close needs nobody
            _person("close --delete")
        ids, title = await _find(pool, args.chat, unknown=True)
        shown = f'"{line(title)}"' if title else str(ids[0])
        if args.delete:
            await _agreed(tr(f"{shown} will be closed to the agent, and what is saved of it deleted for good.",
                             f"{shown} буде закрито для агента, а збережене з нього видалено назавжди."))

        async def take(con) -> tuple:
            for i in ids:
                await con.execute("INSERT INTO closed_chats (chat_id, title) VALUES ($1, $2) ON CONFLICT DO NOTHING", i, title)
                if args.delete:
                    await con.execute("INSERT INTO purge_requests (chat_id) VALUES ($1) ON CONFLICT DO NOTHING", i)
            await con.execute("SELECT request_rules_refresh()")
            await journal.told(con, tr(f"chat {shown}: closed to the agent", f"чат {shown}: закрито для агента")
                               + (tr(", what was saved is deleted", ", збережене видалено") if args.delete else ""), owner=True)
            return None, [r for r in await ahead.found(con) if r["chat_id"] in ids]
        await _taken(pool, take)
        print(tr(f"{shown} is closed: the agent does not see it any more, neither saved nor live.",
                 f"{shown} закрито: агент його більше не бачить, ні збереженого, ні онлайн.") if title else
              tr(f"{ids[0]} is closed to the agent. It is not in the list of chats, so check the number: that of a group begins with -, of a "
                 "channel or a big group with -100.",
                 f"{ids[0]} закрито для агента. У списку чатів його немає, тож перевір номер: у групи він починається з -, у каналу чи "
                 "великої групи з -100."))
        if args.delete:
            print(tr("What was saved of it is deleted within a few minutes, while the program is running.",
                     "Збережене з нього видаляється за кілька хвилин, поки програма працює."))
    await _with_db(close)


async def cmd_open(args) -> None:
    from .. import chats, journal
    from ..lang import tr
    from .login import Stop

    async def reopen(pool) -> None:
        _person("open")
        ids, title = await _find(pool, args.chat)
        shown, closed = f'"{line(title)}"', {r["chat_id"] for r in await pool.fetch("SELECT chat_id FROM closed_chats")}
        if not closed & set(ids):
            print(tr(f"{shown} was not closed.", f"{shown} не було закрито."))
            return
        try:   # while what is stored of it is being deleted it stays closed: said before the question
            async with pool.acquire() as con:
                await chats.may_reopen(con, ids)
        except ValueError as e:
            raise Stop(f"{e}. " + tr("It is deleted while an agent or serve is running.", "Видаляється воно, поки працює агент або serve.")) from None
        await _agreed(tr(f"The agent will see {shown} again, what is saved of it and what is in Telegram.",
                         f"Агент знову бачитиме {shown}: і збережене, і те, що в Telegram."))
        async with pool.acquire() as con, con.transaction():
            await chats.reopen(con, ids)
            await journal.told(con, tr(f"chat {shown}: open to the agent", f"чат {shown}: відкрито для агента"), owner=True)
        print(tr(f"{shown} is open to the agent.", f"{shown} відкрито для агента."))
    await _with_db(reopen)


def _person(what: str) -> None:
    """What only the owner may do is typed by a person: an agent that runs commands has a pipe there, not a terminal."""
    from ..lang import tr
    from .login import Stop, person
    if not person():
        raise Stop(tr(f"Run {home.NAME} {what} yourself, in a terminal window.", f"Запусти {home.NAME} {what} сам, у вікні терміналу."))


def _level(level: str) -> str:
    from ..lang import tr
    return {"off": tr("off - agents only read", "off - агенти лише читають"),
            "self": tr("self - agents also do what nobody else sees: notes to you, drafts, folders, archive, sound",
                       "self - агенти ще й роблять те, чого ніхто інший не бачить: нотатки тобі, чернетки, теки, архів, звук"),
            "send": tr("send - and also messages when you ask for them: at once in the chats you allow, in any other each once you have confirmed it",
                       "send - а також повідомлення, коли ти попросиш: одразу в чатах, які ти дозволив, в інших - кожне після твого підтвердження")}[level]


async def _agreed(question: str) -> None:
    """Typed, not only run: a command alone may be somebody else's."""
    from ..lang import tr
    from .login import Stop, yes
    print(question)
    if not await yes(tr("Allow it? y - yes, n - no: ", "Дозволити? y - так, n - ні: ")):
        raise Stop(tr("Nothing is changed.", "Нічого не змінено."))


async def cmd_writes(args) -> None:
    from .. import ahead, journal, permits
    from ..lang import tr

    async def writes(pool) -> None:
        if args.level:
            if args.level != "off":   # to take it back needs nobody
                _person("writes")
                await _agreed(_level(args.level))

            async def take(con) -> tuple:
                was = await permits.set_level(con, args.level)
                if was != args.level:
                    await journal.told(con, tr(f"writing in Telegram: {was} -> {args.level}", f"запис у Telegram: {was} -> {args.level}"), owner=True)
                return None, await ahead.found(con) if args.level != "send" else []
            await _taken(pool, take)
        now = await permits.level(pool)
        print(tr(f"Writing in Telegram: {_level(now)}", f"Запис у Telegram: {_level(now)}"))
        if args.level and args.level != "off":
            print(tr("The AI client sees the new tools after it is started again.", "Нові інструменти AI-клієнт побачить після перезапуску."))
        if args.level == "send":
            print(tr(f"To let agents write in a chat at once: {home.NAME} allow <chat>. To answer what an agent asks: {home.NAME} approve, if the client itself does not ask you.",
                     f"Щоб агенти писали в чат одразу: {home.NAME} allow <чат>. Відповісти на запит агента: {home.NAME} approve, якщо клієнт не питає сам."))
    await _with_db(writes)


async def cmd_allow(args) -> None:
    from .. import ahead, journal, permits
    from ..lang import tr
    from .login import Stop

    async def allow(pool) -> None:
        if not args.chat:
            rows = await pool.fetch("SELECT chat_id, coalesce(d.title, w.title) AS title FROM direct_chats w LEFT JOIN dialogs d ON d.id = w.chat_id ORDER BY 2, 1")
            print("\n".join(f"{r['chat_id']:>16}  {line(r['title'])}" for r in rows)
                  or tr(f"There is no chat where agents write at once. To allow one: {home.NAME} allow <chat>.", f"Немає чатів, куди агенти пишуть одразу. Дозволити: {home.NAME} allow <чат>."))
            return
        if not args.no:   # to take it back needs nobody
            _person("allow")
        ids, title = await _find(pool, args.chat, more="direct_chats")
        shown = line(title)
        if args.no:
            async def take(con) -> tuple:
                was = [i for i in ids if await permits.allow(con, i, title, False)]
                if was:
                    await journal.told(con, tr(f'chat "{title}": agents write there only what you have confirmed', f'чат "{title}": агенти пишуть туди лише те, що ти підтвердив'), owner=True)
                return was, [r for r in await ahead.found(con) if r["chat_id"] in ids] if was else []
            was = await _taken(pool, take)
            print(tr(f'Agents do not write in "{shown}" at once any more: you confirm each message.', f'Агенти більше не пишуть у "{shown}" одразу: кожне повідомлення підтверджуєш ти.') if was else
                  tr(f'"{shown}" was not allowed.', f'У "{shown}" і так не було дозволено писати одразу.'))
            return
        # of a group that has grown into a big one only the big one is there to write in
        chat_id = await pool.fetchval(f"SELECT id FROM dialogs WHERE id IN ({', '.join(str(int(i)) for i in ids)}) ORDER BY id LIMIT 1") or ids[0]
        if await pool.fetchval("SELECT 1 FROM closed_chats WHERE chat_id = $1", chat_id):
            raise Stop(tr(f'"{shown}" is closed to the agent.', f'"{shown}" закрито для агента.'))
        await _agreed(tr(f'When you ask an agent, it will send, edit and forward messages and react in "{shown}" in your name at once, without another question. Deletions you still confirm, but for what the agent itself has written there at once.',
                         f'Коли ти попросиш, агент одразу, без окремого питання, надсилатиме, правитиме й пересилатиме повідомлення та ставитиме реакції у "{shown}" від твого імені. Видалення й далі підтверджуєш ти, крім того, що агент сам там написав одразу.'))
        async with pool.acquire() as con, con.transaction():
            if await permits.allow(con, chat_id, title, True):
                await journal.told(con, tr(f'chat "{title}": agents write there at once', f'чат "{title}": агенти пишуть туди одразу'), owner=True)
        print(tr(f'Agents write in "{shown}" at once.', f'Агенти пишуть у "{shown}" одразу.'))
    await _with_db(allow)


async def _seen(pool) -> str:
    """What agents see, in words."""
    from .. import sight
    from ..lang import tr
    if (await sight.now(pool)).chosen is None:
        return tr("Agents see all the chats but the closed ones.", "Агенти бачать усі чати, крім закритих.")
    n = (await sight.opens(pool, 1))["n"]
    return tr(f"Agents see only what you have chosen, chats: {n}.", f"Агенти бачать лише вибране тобою, чатів: {n}.")


async def _named(pool, folder: str | None = None) -> None:
    """The chats that agents are about to see, for the owner to look at: of the folder, or all that they see while only the chosen ones are seen."""
    from .. import sight
    from ..lang import tr
    there = await sight.opens(pool, 1, folder)
    for c in there["chats"]:
        print(f"{c['id']:>16}  {line(c['title'])}" + (tr(" (an agent has put it there, unmuted or unarchived it)", " (сюди його додав, увімкнув йому звук або повернув з архіву агент)")
                                                      if c["by_agent"] else ""))
    if left := there["n"] - len(there["chats"]):
        print(tr(f"and {left} more", f"і ще {left}"))


def _nothing_chosen() -> str:
    from ..lang import tr
    return tr(f"Nothing is chosen. To choose: {home.NAME} choose <chat> or {home.NAME} choose --folder <name>",
              f"Нічого не вибрано. Вибрати: {home.NAME} choose <чат> або {home.NAME} choose --folder <назва>")


async def _choices(pool) -> None:
    """What is chosen, whether it counts now or not."""
    from ..lang import tr
    print(await _seen(pool))
    there = {f.lower() for f in json.loads(await pool.fetchval("SELECT value FROM state WHERE key = 'folders'") or "[]")}
    folders = [line(r["name"]) + ("" if r["name"].lower() in there else tr(" (not in Telegram)", " (немає в Telegram)"))
               for r in await pool.fetch("SELECT name FROM chosen_folders ORDER BY lower(name)")]
    rows = await pool.fetch("SELECT chat_id, coalesce(d.title, c.title) AS title FROM chosen_chats c LEFT JOIN dialogs d ON d.id = c.chat_id ORDER BY 2, 1")
    if folders:
        print(tr("Chosen folders: ", "Вибрані папки: ") + ", ".join(folders))
    if rows:
        print(tr("Chosen chats:", "Вибрані чати:"))
    for r in rows:
        print(f"{r['chat_id']:>16}  {line(r['title'])}")
    if not folders and not rows:
        print(_nothing_chosen())
    if not await pool.fetchval("SELECT 1 FROM chosen_only"):
        print(tr(f"To show agents only what is chosen: {home.NAME} sees chosen", f"Показувати агентам лише вибране: {home.NAME} sees chosen"))


async def _only_chosen(pool) -> None:
    """Said only once it is so: a copy of an older version shows its agent every chat."""
    from .. import ahead, journal, sight
    from ..lang import tr
    from . import owner
    from .login import Stop

    async def take(con) -> tuple:
        before = await ahead.found(con)
        if await sight.only(con, True):
            await journal.told(con, tr("agents see only the chosen chats", "агенти бачать лише вибрані чати"), owner=True)
        return None, await ahead.hidden(con, before)
    await _taken(pool, take)
    if at := await owner.older(pool):
        raise Stop(tr(f"It is noted, but not so yet: a copy of an older version of the program is running, process {at.get('pid')}, and its agent sees all the chats. "
                      f"Close all AI clients and {home.NAME} serve, then run {home.NAME} sees chosen again.",
                      f"Записано, але ще не діє: працює копія старішої версії програми, процес {at.get('pid')}, і її агент бачить усі чати. "
                      f"Закрий усі AI-клієнти і {home.NAME} serve, потім запусти {home.NAME} sees chosen ще раз."))


async def _choose_folders(pool, names: list[str]) -> None:
    from .. import journal, sight
    from ..lang import tr
    for name in names:
        print(tr(f"Folder {line(name)}:", f"Папка {line(name)}:"))
        await _named(pool, name)
    await _agreed(tr("Agents will see these chats, and any that comes to be in the folder later.", "Агенти бачитимуть ці чати й усі, що потраплять у папку пізніше."))
    async with pool.acquire() as con, con.transaction():
        for name in names:
            if await sight.folder(con, name, True):
                await journal.told(con, tr(f'folder "{name}": chosen for agents to see', f'папка "{name}": вибрано, щоб агенти бачили'), owner=True)


async def cmd_sees(args) -> None:
    from .. import journal, sight
    from ..lang import tr
    from .login import ask_sight, person

    async def sees(pool) -> None:
        if args.what == "all":
            if await pool.fetchval("SELECT 1 FROM chosen_only"):
                _person("sees all")
                await _agreed(tr("Agents will see all your chats but the closed ones, those that come later too.", "Агенти бачитимуть усі твої чати, крім закритих, і ті, що зʼявляться пізніше."))
                async with pool.acquire() as con, con.transaction():
                    if await sight.only(con, False):
                        await journal.told(con, tr("agents see all the chats but the closed ones", "агенти бачать усі чати, крім закритих"), owner=True)
            print(await _seen(pool))
            return
        if not args.what:
            await _choices(pool)
            return
        await _only_chosen(pool)   # to show less needs nobody
        print(await _seen(pool))
        if await pool.fetchval("SELECT 1 FROM chosen_chats UNION ALL SELECT 1 FROM chosen_folders"):
            await _named(pool)
        elif person() and (names := await ask_sight(pool, every=False)):
            await _choose_folders(pool, names)
            print(await _seen(pool))
        else:
            print(_nothing_chosen())
    await _with_db(sees)


async def cmd_choose(args) -> None:
    from .. import ahead, journal, sight
    from ..lang import tr
    from .login import Stop

    async def folder(pool) -> None:
        name = args.folder
        if not args.no:
            _person("choose")
            names = json.loads(await pool.fetchval("SELECT value FROM state WHERE key = 'folders'") or "null")
            if names is None:
                raise Stop(_not_yet())
            if not (there := [f for f in names if f.lower() == name.lower()]):
                raise Stop(tr(f"There is no such folder: {name}. There are: {', '.join(map(line, names)) or '-'}.", f"Такої папки немає: {name}. Є: {', '.join(map(line, names)) or '-'}."))
            await _choose_folders(pool, there)
            print(tr(f'The folder "{line(there[0])}" is chosen.', f'Папку "{line(there[0])}" вибрано.'), await _seen(pool))
            return

        async def take(con) -> tuple:
            before = await ahead.found(con)
            if was := await sight.folder(con, name, False):
                await journal.told(con, tr(f'folder "{name}": not chosen any more', f'папка "{name}": більше не вибрана'), owner=True)
            return was, await ahead.hidden(con, before)
        was = await _taken(pool, take)
        print(tr(f'The folder "{line(name)}" is not chosen any more.', f'Папку "{line(name)}" більше не вибрано.') if was else
              tr(f'The folder "{line(name)}" was not chosen.', f'Папку "{line(name)}" і так не було вибрано.'), await _seen(pool))

    async def chat(pool) -> None:
        if not args.no:   # to take it back needs nobody
            _person("choose")
        ids, title = await _find(pool, args.chat, more="chosen_chats")
        shown = line(title)
        if not args.no:
            if await pool.fetchval("SELECT 1 FROM closed_chats WHERE chat_id = ANY($1::bigint[])", ids):
                raise Stop(tr(f'"{shown}" is closed to the agent: {home.NAME} open opens it.', f'"{shown}" закрито для агента: відкриває {home.NAME} open.'))
            await _agreed(tr(f'Agents will see "{shown}", what is saved of it and what is in Telegram.', f'Агенти бачитимуть "{shown}": і збережене, і те, що в Telegram.'))

        async def take(con) -> tuple:
            before = await ahead.found(con)
            if new := await sight.choose(con, ids, title, not args.no):
                await journal.told(con, tr(f'chat "{title}": not chosen any more', f'чат "{title}": більше не вибраний') if args.no else
                                   tr(f'chat "{title}": chosen for agents to see', f'чат "{title}": вибрано, щоб агенти бачили'), owner=True)
            return new, await ahead.hidden(con, before)
        new = await _taken(pool, take)
        print(tr(f'"{shown}" is chosen.', f'"{shown}" вибрано.') if not args.no else
              tr(f'"{shown}" is not chosen any more.', f'"{shown}" більше не вибрано.') if new else tr(f'"{shown}" was not chosen.', f'"{shown}" і так не було вибрано.'), await _seen(pool))
        if args.no and await pool.fetchval("SELECT 1 FROM chosen_now WHERE id = ANY($1::bigint[])", ids):
            print(tr("It is in a chosen folder too, so agents see it all the same.", "Він є і у вибраній папці, тож агенти бачать його й далі."))
    await _with_db(folder if args.folder else chat if args.chat else _choices)


async def cmd_approve(_args) -> None:
    from .. import confirm
    from ..lang import tr
    from . import login

    async def approve(pool) -> None:
        _person("approve")
        rows = await pool.fetch(f"SELECT id, kind, payload FROM requests WHERE {confirm.OPEN} ORDER BY id")
        if not rows:
            print(tr("Nothing waits for your answer.", "Нічого не чекає твоєї відповіді."))
        for r in rows:
            print(f"\n#{r['id']}\n{plain(confirm.text(r))}\n")
            if (yes := await login.yes(tr("Do it? y - yes, n - no, Enter - later: ", "Робити? y - так, n - ні, Enter - потім: "))) is None:
                continue
            async with pool.acquire() as con, con.transaction():
                now = await confirm.decide(con, r["id"], yes, "terminal")
            if now == "approved":
                if nobody():
                    print(tr("Confirmed. No copy of the program is connected to Telegram: open the AI client or run tg-reader-mcp serve within 10 minutes, or it will not be done.",
                             "Підтверджено. Жодна копія програми зараз не підключена до Telegram: відкрий AI-клієнт або запусти tg-reader-mcp serve протягом 10 хвилин, інакше виконано не буде."))
                    continue
                print(tr("Being done...", "Виконується..."))
            print((await confirm.outcome(pool, r["id"], min(confirm.WAIT_SEC, 10.0)))[1])
    await _with_db(approve)


async def cmd_status(_args) -> None:
    from .. import confirm, permits, settings
    from ..config import cfg
    from ..lang import tr
    from ..mcp_server import local

    async def status(pool) -> None:
        await settings.load(pool)
        st = {r["key"]: r for r in await pool.fetch("SELECT key, value, updated_at FROM state")}
        me = json.loads(st["me"]["value"])["name"] if "me" in st else None
        session = st["session"]["value"] if "session" in st else ""
        beat = local(st["heartbeat"]["updated_at"]) if "heartbeat" in st else "-"
        n = await pool.fetchrow("SELECT (SELECT count(*) FROM chats WHERE enabled) AS chats, (SELECT count(*) FROM messages) AS messages, "
                                "(SELECT count(*) FROM chats WHERE enabled AND NOT backfill_done) AS left, (SELECT count(*) FROM closed_chats) AS closed")
        signed = me if me and home.session_made() and session in ("", "ok") else tr("not signed in: run login", "вхід не виконано: запусти login")
        print(tr(f"Folder: {home.HOME}\nTelegram: {signed}\nLast read: {beat}\nFolders saved: {', '.join(cfg.folders) or '-'}\n"
                 f"Chats saved: {n['chats']}, messages {n['messages']}, history still being read: {n['left']}\nClosed to the agent: {n['closed']}",
                 f"Тека: {home.HOME}\nTelegram: {signed}\nВостаннє читалось: {beat}\nПапки, що зберігаються: {', '.join(cfg.folders) or '-'}\n"
                 f"Чатів зберігається: {n['chats']}, повідомлень {n['messages']}, історія ще дочитується: {n['left']}\nЗакрито для агента: {n['closed']}"))
        print(await _seen(pool))
        print(tr("Writing in Telegram: ", "Запис у Telegram: ") + _level(await permits.level(pool)))
        if waiting := await pool.fetchval(f"SELECT count(*) FROM requests WHERE {confirm.OPEN}"):
            print(tr(f"Waiting for your answer: {waiting}. To answer: {home.NAME} approve", f"Чекає твоєї відповіді: {waiting}. Відповісти: {home.NAME} approve"))
        for text in json.loads(st["problems"]["value"] or "[]") if "problems" in st else ():
            print("!", line(text))
        if rows := await pool.fetch("SELECT at, text FROM audit WHERE made_by = 'agent' ORDER BY id DESC LIMIT 10"):
            print(tr("What the agents changed last:", "Що останнім змінювали агенти:"))
            for r in rows:
                print(f"  {local(r['at'])}  {line(r['text'])}")
    await _with_db(status)


async def cmd_stdio(_args) -> None:
    from .run import main as run
    await run()


async def cmd_serve(args) -> None:
    token = home.settings().get("MCP_TOKEN")
    if not token:
        token = secrets.token_urlsafe(24)
        home.remember(MCP_TOKEN=token)
    from ..config import cfg
    from ..lang import tr
    from .login import Stop
    from .run import main as run
    cfg.mcp_token = token
    try:
        door = socket.create_server(("127.0.0.1", args.port))
    except (OSError, OverflowError):
        raise Stop(tr(f"Port {args.port} is taken or not allowed: give another one, --port {home.PORT + 1}.",
                      f"Порт {args.port} зайнятий або недозволений: вкажи інший, --port {home.PORT + 1}.")) from None
    print(f"Authorization: Bearer <MCP_TOKEN, {home.SETTINGS}>", file=sys.stderr)
    await run(door)


def parser() -> argparse.ArgumentParser:
    from importlib.metadata import PackageNotFoundError, version
    try:
        number = version(home.NAME)
    except PackageNotFoundError:   # from a copy of the repository
        number = "from source"
    p = argparse.ArgumentParser(prog=home.NAME, formatter_class=argparse.RawDescriptionHelpFormatter,   # it keeps the lines of --version
                                description="Your Telegram for an AI agent. Without a command: the MCP server over stdio,\n"
                                "which an AI client starts itself.", epilog=f"Settings, session and archive: {home.HOME} (TG_READER_HOME)")
    p.add_argument("--version", action="version", version=f"{home.NAME} {number}\n{home.AUTHOR}")
    sub = p.add_subparsers(dest="cmd", metavar="command")
    c = sub.add_parser("login", help="sign in to Telegram by a QR code and choose the folders to save")
    c.add_argument("--phone", action="store_true", help="by phone number and code instead")
    c.add_argument("--new-app", action="store_true", help="ask for api_id and api_hash again")
    c.add_argument("--lang", choices=("en", "uk"), help="the language of the program and of its answers")
    sub.add_parser("connect", help="show how to connect Claude, Cursor or Codex")
    sub.add_parser("folders", help="choose again which folders of Telegram are saved")
    c = sub.add_parser("close", help="close a chat to the agent; without a chat: list the closed ones")
    c.add_argument("chat", nargs="?", help="number, @name or title")
    c.add_argument("--delete", action="store_true", help="and delete what is saved of it")
    c = sub.add_parser("open", help="open a closed chat to the agent")
    c.add_argument("chat", help="number, @name or title")
    c = sub.add_parser("sees", help="which chats agents see; without a word: show it")
    c.add_argument("what", nargs="?", choices=("all", "chosen"), help="all: every chat but the closed ones; chosen: only the chats and folders you choose")
    c = sub.add_parser("choose", help="a chat or a folder of Telegram that agents see while they see only the chosen ones; without one: list them")
    c.add_argument("--no", action="store_true", help="not any more")
    c = c.add_mutually_exclusive_group()
    c.add_argument("chat", nargs="?", help="number, @name or title")
    c.add_argument("--folder", metavar="NAME", help="a folder of Telegram with all that is in it, now and later")
    c = sub.add_parser("writes", help="what agents may do in Telegram; without a level: show it")
    c.add_argument("level", nargs="?", choices=("off", "self", "send"), help="off: only read; self: also what nobody else sees (notes, drafts, folders, archive, sound); "
                   "send: also messages when you ask for them, at once in the chats you allow, in any other each once you have confirmed it")
    c = sub.add_parser("allow", help="let agents write in a chat at once, without your confirmation of each message; without a chat: list those allowed")
    c.add_argument("chat", nargs="?", help="number, @name or title")
    c.add_argument("--no", action="store_true", help="not any more")
    sub.add_parser("approve", help="answer what agents ask you to confirm")
    sub.add_parser("status", help="what is saved, and what is wrong")
    c = sub.add_parser("serve", help="the MCP server over HTTP on this computer, for several clients; keeps reading while they are closed")
    c.add_argument("--port", type=int, default=home.PORT)
    return p


def _echo():
    """What puts the terminal back as it is now: a hidden line that was not finished has left it without an echo."""
    try:
        import termios
        was = termios.tcgetattr(0)
        return lambda: termios.tcsetattr(0, termios.TCSANOW, was)
    except Exception:  # noqa: BLE001 - Windows, or no terminal
        return lambda: None


def _leave() -> None:
    """Where a line was being typed a thread still waits for it (login.typed), and Python would wait with it."""
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(130)


def main() -> None:
    args = parser().parse_args()
    _terminal() if args.cmd else None   # over stdio the library has the streams
    home.make()
    if getattr(args, "lang", None):
        home.remember(AGENT_LANG=args.lang)
        os.environ["AGENT_LANG"] = args.lang
    home.load()
    try:
        from .. import config  # noqa: F401
    except ValueError as e:   # it names the setting and the file
        raise SystemExit(str(e)) from None
    terminal = _echo()
    try:
        asyncio.run(globals()[f"cmd_{args.cmd or 'stdio'}"](args))
    except (KeyboardInterrupt, EOFError):   # EOFError: Ctrl+Z where something was asked for, or there is nobody to ask
        terminal()
        _leave()
    except Exception as e:
        from .login import Stop, reason
        from .store import Newer
        if args.cmd != "login" and not isinstance(e, (Stop, Newer)):
            raise
        raise SystemExit(reason(e)) from None


if __name__ == "__main__":
    main()
