# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""tg-reader-mcp: the owner's Telegram for an AI agent, in one program."""
import argparse
import asyncio
import json
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import tomllib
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


def _uv_command() -> Path | None:
    """The command that uv has made of this copy. uvx runs an installed one as well, by another path, and a client must not get two."""
    try:
        made = tomllib.loads((Path(sys.prefix) / "uv-receipt.toml").read_text(encoding="utf-8"))["tool"]["entrypoints"]
        return next(Path(e["install-path"]) for e in made if e["name"] == home.NAME)
    except (OSError, ValueError, LookupError, StopIteration):   # not installed by uv
        return None


def command() -> list[str]:
    """How a client starts it. The full path: an application with windows does not know the PATH of a terminal."""
    if Path(sys.argv[0]).suffix == ".py":   # python -m reader.lite
        return [sys.executable, "-m", __package__]
    if home.UVX:   # not by its path in the cache, which is gone after a cleaning
        return [home.program("uvx") or "uvx", *home.CALL[1:]]
    if made := _uv_command():
        return [str(made)]
    here = home.program(sys.argv[0]) or home.program(home.NAME) or home.NAME
    return [str(Path(here).absolute()) if os.path.exists(here) else here]


def snippets(cmd: str, *args: str, name: str = "") -> str:
    from ..lang import tr
    from . import clients
    usually, server = clients.entry(cmd, *args)
    name = name or usually
    line, toml = clients.claude_line(name, server), clients.toml(name, server | clients.WAITS)
    usual, copilot = (json.dumps({"mcpServers": {name: x}}, indent=2, ensure_ascii=False) for x in (server, {"type": "stdio", **server, "tools": ["*"]}))
    return tr(f"""Claude Code:

{line}

Claude Desktop (Settings - Developer - Edit Config), Cursor (~/.cursor/mcp.json); restart the application after that:

{usual}

Codex (~/.codex/config.toml):

{toml}

A recent VS Code, Copilot CLI (~/.copilot/mcp-config.json):

{copilot}
""", f"""Claude Code:

{line}

Claude Desktop (Налаштування - Developer - Edit Config), Cursor (~/.cursor/mcp.json); після цього перезапусти програму:

{usual}

Codex (~/.codex/config.toml):

{toml}

Нещодавній VS Code, Copilot CLI (~/.copilot/mcp-config.json):

{copilot}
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


async def _me(pool) -> str | None:
    """Who is signed in; None: nobody, or the session is over."""
    st = {r["key"]: r["value"] for r in await pool.fetch("SELECT key, value FROM state WHERE key IN ('me', 'session')")}
    return json.loads(st["me"])["name"] if "me" in st and home.session_made() and st.get("session", "") in ("", "ok") else None


def _apart() -> bool:
    """In a terminal that an application from the Microsoft Store has started: what is written into AppData goes to a copy of its own there.
    Windows does not say so (only the application itself has the name of a package), so a folder is made in it, to see where it is in fact."""
    if not (at := os.environ.get("APPDATA")):   # not Windows
        return False
    try:
        made = tempfile.mkdtemp(prefix=home.NAME, dir=at)
    except OSError:
        return False
    try:
        return os.path.normcase(os.path.dirname(os.path.realpath(made))) != os.path.normcase(os.path.realpath(at))
    finally:
        os.rmdir(made)


async def cmd_setup(args) -> None:
    from ..lang import tr
    from . import login
    _person("setup")
    if _apart():
        raise login.Stop(tr("This terminal belongs to an application that keeps its files apart, and the others would not see what is set up here: open an ordinary terminal window. "
                            "If it is the same there, Python is from the Microsoft Store: run uv python install first.",
                            "Цей термінал належить застосунку, який тримає свої файли окремо, і решта не побачить налаштованого тут: відкрий звичайне вікно терміналу. "
                            "Якщо й там те саме, Python узято з Microsoft Store: спершу запусти uv python install."))
    if args.remove:
        await _disconnect()
        return
    if home.UVX:
        raise SystemExit(await _install())
    if me := await _with_db(_me):
        print(tr(f"Signed in to Telegram as {me}.", f"Вхід у Telegram уже виконано: {me}."))
    else:
        try:
            await login.login(args.phone)
        except EOFError:
            raise
        except Exception as e:
            raise login.Stop(login.reason(e)) from None
    await _with_db(_first_sight)   # before any client can start the server
    await _connect()


async def _install() -> int:
    """uvx runs the program out of a cache, and it has to stay: the clients start it, and the owner has commands for it. So the very same
    one is installed and goes on from here. Returns what it has ended with."""
    from ..lang import tr
    from .login import Stop, yes
    uv, install = os.environ.get("UV") or home.program("uv") or "uv", ["tool", "install", home.source()]
    line = " ".join(["uv", *install])
    print(tr(f"The program has to be installed, so that the AI clients can start it: {line}", f"Програму треба встановити, щоб AI-клієнти могли її запускати: {line}"))
    if not await yes(tr("Install it? y - yes, n - no: ", "Встановити? y - так, n - ні: ")):
        raise Stop(tr("Nothing is changed.", "Нічого не змінено."))
    if subprocess.run([uv, *install]).returncode:
        raise Stop(tr(f"It is not installed. Close the AI clients, if any is open, then run: {line}\nAnd after that: {home.NAME} setup",
                      f"Не встановлено. Закрий AI-клієнти, якщо якийсь відкрито, потім запусти: {line}\nА після цього: {home.NAME} setup"))
    folder = subprocess.run([uv, "tool", "dir", "--bin"], stdout=subprocess.PIPE, check=True).stdout.decode().strip()
    return subprocess.call([str(Path(folder) / (home.NAME + ".exe" * (os.name == "nt"))), *sys.argv[1:]])


async def _connect() -> None:
    from ..lang import tr
    from . import clients
    from .login import yes
    name, server = clients.entry(*command())
    there, by_hand, done, other = clients.found(), False, False, ""
    for c in there:
        print()
        try:
            text = clients.read(c.path)
            mine = clients.names(text, c.kind)
            entry = server if mine else server | c.extra
            if clients.edited(text, c.kind, name, entry) == text:
                print(tr(f"{c.title}: connected already.", f"{c.title}: уже підключено."))
                done = True
                continue
            print(f"{c.title}, {c.path}:\n{clients.shown(c, mine[0] if mine else name, entry)}")
            if c.title == "Claude Desktop":
                print(tr("If it is open, quit it first, not only close its window (its icon near the clock, Quit; on a Mac Cmd+Q): it writes this file itself while it runs.",
                         "Якщо його відкрито, спершу вийди з нього, а не лише закрий вікно (значок біля годинника, Quit; на Mac Cmd+Q): поки він працює, він сам пише цей файл."))
            if not await yes(tr("Connect it? y - yes, n - no: ", "Підключити? y - так, n - ні: ")):
                print(tr("It is left as it was.", "Залишено як було."))
                continue
            clients.put(c, name, entry)
            print(tr(f"{c.title}: connected.", f"{c.title}: підключено."))
            done = True
        except (clients.Unfit, OSError, subprocess.SubprocessError) as e:
            _not_changed(c, e)
            by_hand = True
            if isinstance(e, clients.Taken):   # pasted under the same name, ours would take the place of that server
                other = f"{name}-reader"
    if not there:
        print(tr("No AI client that can be connected by itself is found here.", "Тут не знайдено AI-клієнтів, які можна підключити автоматично."))
    if by_hand or not there:
        lines, why = snippets(*command(), name=other), tr(f" (as {other}, because {name} is another server)", f" (під назвою {other}, бо {name} - інший сервер)") if other else ""
        print(tr(f"To connect one by hand{why}:\n\n{lines}", f"Підключити вручну{why}:\n\n{lines}"))
    if done:
        print(tr("\nRestart the clients that are open; in Claude Code begin a new session. Then ask, for example: what in Telegram is waiting for my answer?",
                 "\nПерезапусти відкриті клієнти; у Claude Code почни нову сесію. Потім спитай, наприклад: що в Telegram чекає моєї відповіді?"))
    if (made := _uv_command()) and made.parent not in map(Path, os.environ.get("PATH", "").split(os.pathsep)):
        print(tr(f"\nThe terminal does not find {home.NAME} yet: run uv tool update-shell and open a new one.",
                 f"\nТермінал ще не знаходить {home.NAME}: запусти uv tool update-shell і відкрий новий."))


def _not_changed(c, e: Exception) -> None:
    from ..lang import tr
    from . import clients
    print(f"{c.title}, {c.path}: {e}.")
    if (old := clients.backup(c.path)).exists():
        print(tr(f"As it was before: {old}", f"Яким він був до цього: {old}"))


async def _disconnect() -> None:
    from ..lang import tr
    from . import clients
    from .login import yes
    was = False
    for c in clients.found():
        try:
            if not (mine := clients.names(clients.read(c.path), c.kind)):
                continue
            was = True
            print(f"{c.title}, {c.path}: {', '.join(mine)}")
            if await yes(tr("Take it out? y - yes, n - no: ", "Прибрати? y - так, n - ні: ")):
                clients.put(c, mine[0], None)
                print(tr("It is taken out.", "Прибрано."))
        except (clients.Unfit, OSError, subprocess.SubprocessError) as e:
            _not_changed(c, e)
    if not was:
        print(tr("It is in none of the AI clients found here.", "Його немає в жодному зі знайдених тут AI-клієнтів."))
    print(tr(f"What stays: the folder {home.HOME} with the archive and the sign-in; the session \"Reader\" in Telegram, Settings - Devices; the program itself, "
             f"uv tool uninstall {home.NAME} removes it.",
             f"Що лишається: тека {home.HOME} з архівом і входом; сесія \"Reader\" у Telegram, Налаштування - Пристрої; сама програма, "
             f"її видаляє uv tool uninstall {home.NAME}."))


def _not_yet() -> str:
    from ..lang import tr
    return tr(f"The chats and folders are not known yet: they are read when the program connects. Run {home.RUN} setup, then "
              f"{home.RUN} serve for a minute, or open an AI client.",
              f"Чати й папки ще невідомі: вони читаються, коли програма підключиться. Запусти {home.RUN} setup, потім "
              f"{home.RUN} serve на хвилину або відкрий AI-клієнт.")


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
            f" No copy of the program is connected to Telegram: open the AI client or run {home.RUN} serve before their time, or Telegram will send them.",
            f" Жодна копія програми зараз не підключена до Telegram: відкрий AI-клієнт або запусти {home.RUN} serve, поки не настав їхній час, інакше Telegram їх надішле.") if nobody() else ""))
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
        raise Stop(tr(f"Run {home.RUN} {what} yourself, in a terminal window.", f"Запусти {home.RUN} {what} сам, у вікні терміналу."))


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
            print(tr(f"To let agents write in a chat at once: {home.RUN} allow <chat>. To answer what an agent asks: {home.RUN} approve, if the client itself does not ask you.",
                     f"Щоб агенти писали в чат одразу: {home.RUN} allow <чат>. Відповісти на запит агента: {home.RUN} approve, якщо клієнт не питає сам."))
    await _with_db(writes)


async def cmd_allow(args) -> None:
    from .. import ahead, journal, permits, sight
    from ..lang import tr
    from .login import Stop

    async def allow(pool) -> None:
        if not args.chat:
            rows = await pool.fetch("SELECT chat_id, coalesce(d.title, w.title) AS title FROM direct_chats w LEFT JOIN dialogs d ON d.id = w.chat_id ORDER BY 2, 1")
            print("\n".join(f"{r['chat_id']:>16}  {line(r['title'])}" for r in rows)
                  or tr(f"There is no chat where agents write at once. To allow one: {home.RUN} allow <chat>.", f"Немає чатів, куди агенти пишуть одразу. Дозволити: {home.RUN} allow <чат>."))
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
        if not (await sight.now(pool)).sees(chat_id):
            raise Stop(tr(f'Agents do not see "{shown}": {home.RUN} choose shows it to them.', f'Агенти не бачать "{shown}": показати його їм - {home.RUN} choose.'))
        await _agreed(tr(f'When you ask an agent, it will send, edit and forward messages and react in "{shown}" in your name at once, without another question. Deletions you still confirm, but for what the agent itself has written there at once.',
                         f'Коли ти попросиш, агент одразу, без окремого питання, надсилатиме, правитиме й пересилатиме повідомлення та ставитиме реакції у "{shown}" від твого імені. Видалення й далі підтверджуєш ти, крім того, що агент сам там написав одразу.'))
        async with pool.acquire() as con, con.transaction():
            if await permits.allow(con, chat_id, title, True):
                await journal.told(con, tr(f'chat "{title}": agents write there at once', f'чат "{title}": агенти пишуть туди одразу'), owner=True)
        print(tr(f'Agents write in "{shown}" at once.', f'Агенти пишуть у "{shown}" одразу.') if await permits.level(pool) == "send" else
              tr(f'"{shown}" is allowed, but agents do not write to others at all so far. To let them: {home.RUN} writes send',
                 f'"{shown}" дозволено, але агенти поки взагалі не пишуть іншим. Дозволити: {home.RUN} writes send'))
    await _with_db(allow)


async def _seen(pool) -> str:
    """What agents see, in words."""
    from .. import sight
    from ..lang import tr
    if (await sight.now(pool)).chosen is None:
        return tr("Agents see all the chats but the closed ones.", "Агенти бачать усі чати, крім закритих.")
    if not await pool.fetchval("SELECT count(*) FROM dialogs"):   # right after the sign-in how many they are is not known
        if there := ", ".join(line(r["name"]) for r in await pool.fetch("SELECT name FROM chosen_folders ORDER BY lower(name)")):
            return tr(f"Agents see only the chats of: {there}.", f"Агенти бачать лише чати папок: {there}.")
        return tr("Agents see only what you have chosen.", "Агенти бачать лише вибране тобою.")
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
    if there["by_agent"]:
        print(tr(f"Moved by an agent: {there['by_agent']}, the first in the list. Look whether they should be there.",
                 f"Переміщено агентом: {there['by_agent']}, перші в списку. Глянь, чи мають вони там бути."))


def _direct_off(n: int | None) -> None:
    """n: what sight.only(), choose() and folder() return."""
    from ..lang import tr
    if n:
        print(tr(f"Chats where agents do not write at once any more: {n}. Showing such a chat does not give that back, {home.RUN} allow <chat> does.",
                 f"Чатів, куди агенти більше не пишуть одразу: {n}. Показ чату цього не повертає, повертає {home.RUN} allow <чат>."))


def _nothing_chosen() -> str:
    from ..lang import tr
    return tr(f"Nothing is chosen. To choose: {home.RUN} choose <chat> or {home.RUN} choose --folder <name>",
              f"Нічого не вибрано. Вибрати: {home.RUN} choose <чат> або {home.RUN} choose --folder <назва>")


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
        print(tr(f"To show agents only what is chosen: {home.RUN} sees chosen", f"Показувати агентам лише вибране: {home.RUN} sees chosen"))


async def _only_chosen(pool) -> None:
    """Said only once it is so: a copy of an older version shows its agent every chat."""
    from .. import ahead, journal, sight
    from ..lang import tr
    from . import owner
    from .login import Stop

    async def take(con) -> tuple:
        before = await ahead.found(con)
        if (off := await sight.only(con, True)) is not None:
            await journal.told(con, tr("agents see only the chosen chats", "агенти бачать лише вибрані чати"), owner=True)
        return off, await ahead.hidden(con, before)
    _direct_off(await _taken(pool, take))
    if (at := await owner.older(pool)) is not None:
        why = tr(f"but not so yet: a copy of an older version of the program is running, process {at.get('pid')}, and its agent sees all the chats.",
                 f"але ще не діє: працює копія старішої версії програми, процес {at.get('pid')}, і її агент бачить усі чати.") if at else \
            tr("but it may be not so everywhere yet: a copy of the program is running whose version is not known, it is only starting or not signed in "
               "to Telegram. The agent of an older version sees all the chats.",
               "але чи вже діє всюди, невідомо: працює копія програми, версія якої невідома, вона щойно стартує або не ввійшла в Telegram. "
               "Агент старішої версії бачить усі чати.")
        raise Stop(tr(f"It is noted, {why} Close all AI clients and {home.RUN} serve, then run {home.RUN} sees chosen again.",
                      f"Записано, {why} Закрий усі AI-клієнти і {home.RUN} serve, потім запусти {home.RUN} sees chosen ще раз."))


async def _first_sight(pool) -> None:
    """Asked once: setup is run again to update the program too."""
    from ..common import set_state
    from .login import ask_sight
    if not await pool.fetchval("SELECT 1 FROM chosen_only UNION ALL SELECT 1 FROM state WHERE key = 'sight:asked'"):
        if names := await ask_sight(pool):
            # nothing is known of the chats right after the sign-in, and no agent has moved any: he has just named the folders himself
            await _choose_folders(pool, names, look=bool(await pool.fetchval("SELECT count(*) FROM dialogs")))
            await _only_chosen(pool)
        await set_state(pool, "sight:asked", "")
    if await pool.fetchval("SELECT 1 FROM chosen_only"):
        print(await _seen(pool))


async def _choose_folders(pool, names: list[str], look: bool = True) -> None:
    from .. import journal, sight
    from ..lang import tr
    for name in names if look else ():
        print(tr(f"Folder {line(name)}:", f"Папка {line(name)}:"))
        await _named(pool, name)
    if look:
        await _agreed(tr("Agents will see these chats, and any that comes to be in the folder later.", "Агенти бачитимуть ці чати й усі, що потраплять у папку пізніше."))
    done = []
    async with pool.acquire() as con, con.transaction():
        for name in names:
            if (off := await sight.folder(con, name, True)) is not None:
                done.append(off)
                await journal.told(con, tr(f'folder "{name}": chosen for agents to see', f'папка "{name}": вибрано, щоб агенти бачили'), owner=True)
    _direct_off(sum(done))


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
                    if (off := await sight.only(con, False)) is not None:
                        await journal.told(con, tr("agents see all the chats but the closed ones", "агенти бачать усі чати, крім закритих"), owner=True)
                _direct_off(off)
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
            if (off := await sight.folder(con, name, False)) is not None:
                await journal.told(con, tr(f'folder "{name}": not chosen any more', f'папка "{name}": більше не вибрана'), owner=True)
            return off, await ahead.hidden(con, before)
        off = await _taken(pool, take)
        print(tr(f'The folder "{line(name)}" is not chosen any more.', f'Папку "{line(name)}" більше не вибрано.') if off is not None else
              tr(f'The folder "{line(name)}" was not chosen.', f'Папку "{line(name)}" і так не було вибрано.'), await _seen(pool))
        _direct_off(off)

    async def chat(pool) -> None:
        if not args.no:   # to take it back needs nobody
            _person("choose")
        ids, title = await _find(pool, args.chat, more="chosen_chats")
        shown = line(title)
        if not args.no:
            if await pool.fetchval("SELECT 1 FROM closed_chats WHERE chat_id = ANY($1::bigint[])", ids):
                raise Stop(tr(f'"{shown}" is closed to the agent: {home.RUN} open opens it.', f'"{shown}" закрито для агента: відкриває {home.RUN} open.'))
            await _agreed(tr(f'Agents will see "{shown}", what is saved of it and what is in Telegram.', f'Агенти бачитимуть "{shown}": і збережене, і те, що в Telegram.'))

        async def take(con) -> tuple:
            before = await ahead.found(con)
            if (off := await sight.choose(con, ids, title, not args.no)) is not None:
                await journal.told(con, tr(f'chat "{title}": not chosen any more', f'чат "{title}": більше не вибраний') if args.no else
                                   tr(f'chat "{title}": chosen for agents to see', f'чат "{title}": вибрано, щоб агенти бачили'), owner=True)
            return off, await ahead.hidden(con, before)
        off = await _taken(pool, take)
        print(tr(f'"{shown}" is chosen.', f'"{shown}" вибрано.') if not args.no else
              tr(f'"{shown}" is not chosen any more.', f'"{shown}" більше не вибрано.') if off is not None else tr(f'"{shown}" was not chosen.', f'"{shown}" і так не було вибрано.'), await _seen(pool))
        _direct_off(off)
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
                    print(tr(f"Confirmed. No copy of the program is connected to Telegram: open the AI client or run {home.RUN} serve within 10 minutes, or it will not be done.",
                             f"Підтверджено. Жодна копія програми зараз не підключена до Telegram: відкрий AI-клієнт або запусти {home.RUN} serve протягом 10 хвилин, інакше виконано не буде."))
                    continue
                print(tr("Being done...", "Виконується..."))
            print((await confirm.outcome(pool, r["id"], min(confirm.WAIT_SEC, 10.0)))[1])
    await _with_db(approve)


def _asked(source: str, model: str, days: int, hours: int) -> str:
    """What the owner agrees to: where the sound goes, and what it costs."""
    from .. import settings
    from ..lang import tr
    from ..mcp_server import number
    if source == "telegram":
        return tr("Telegram itself will turn into text the voice messages and round videos of all saved chats: new ones and those of the last "
                  f"{days} days. This program tells it only which message. By its privacy policy Telegram may pass the sound to Google for this. "
                  "With Telegram Premium it costs nothing more, without it Telegram does only a few short ones a week.",
                  "Сам Telegram перетворюватиме на текст голосові й відеокружечки всіх збережених чатів: нові й за останні "
                  f"{days} днів. Програма каже йому лише, яке це повідомлення. За політикою приватності Telegram може передати звук для цього Google. "
                  "З Telegram Premium це без доплати, без нього Telegram розшифровує лише кілька коротких на тиждень.")
    service, price = settings.PROVIDERS[source], settings.STT[model][1]
    return tr("The sound of voice messages and round videos of all saved chats, new ones and those of the last "
              f"{days} days, will leave this computer for {service}. You pay {service}: about {number(price)} $ an hour, up to {hours} h a month, "
              f"about {number(price * hours)} $. The key is kept in {home.DATABASE}: whoever can read that folder can read it.",
              "Звук голосових і відеокружечків усіх збережених чатів, нових і за останні "
              f"{days} днів, ітиме з цього компʼютера до {service}. Платиш {service} ти: близько {number(price)} $ за годину, до {hours} год на місяць, "
              f"близько {number(price * hours)} $. Ключ лежить у {home.DATABASE}: хто може читати цю теку, може прочитати і його.")


async def _key_of(source: str, saved: str | None) -> tuple[str, str]:
    """What the owner types, or the one saved before, and what the service says of it: "ok", "" when it cannot be asked now."""
    from .. import recognizer, settings
    from ..lang import tr
    from . import login
    service = settings.PROVIDERS[source]
    ask = tr(f"The {service} key (not shown; Enter - the saved one): ", f"Ключ {service} (не видно; Enter - збережений): ") if saved else \
        tr(f"The {service} key (not shown): ", f"Ключ {service} (не видно): ")
    key = await login.typed(ask, hidden=True) or saved or ""
    if not settings.KEY_RE.fullmatch(key):
        raise login.Stop(tr("This does not look like a key: copy all of it again. Nothing is changed.",
                            "Це не схоже на ключ: скопіюй його ще раз повністю. Нічого не змінено."))
    logging.getLogger("httpx").setLevel(logging.WARNING)   # the library of the tools turns the log on: a line of it for every request
    async with recognizer.web() as http:
        said = await recognizer.check_key(http, source, key)
    if said not in ("ok", ""):
        raise login.Stop(tr(f"{service}: {said}. Nothing is changed.", f"{service}: {said}. Нічого не змінено."))
    return key, said


async def cmd_voice(args) -> None:
    from .. import journal, settings
    from ..lang import tr
    from ..mcp_server import recognition
    from .login import Stop

    async def voice(pool) -> None:
        c, source = await settings.values(pool), args.source
        if args.hours is not None and source not in settings.PROVIDERS:
            raise Stop(tr("--hours is for elevenlabs, openai and groq: only they are paid for.",
                          "--hours - для elevenlabs, openai і groq: платні лише вони."))
        if source:
            saved = {r["name"]: r["value"] for r in await pool.fetch("SELECT name, value FROM secrets")}
            new, key = {"stt_on": source != "off"}, None
            if source != "off":   # to turn it off needs nobody
                _person("voice")
                new["stt_model"] = model = next(m for m in settings.STT if m.startswith(source + "/"))
                try:
                    hours = settings.check(settings.SETTINGS["stt_month_hours"], c.stt_month_hours if args.hours is None else args.hours)
                except ValueError as e:
                    raise Stop(str(e)) from None
                await _agreed(_asked(source, model, c.retention_days, hours))
                if source != "telegram":
                    key, said = await _key_of(source, saved.get(source))
                    new["stt_month_hours"] = hours
            async with pool.acquire() as con, con.transaction():
                await con.execute("DELETE FROM secrets")
                if key:
                    await con.execute("INSERT INTO secrets (name, value, hint, status) VALUES ($1, $2, $3, $4)", source, key, key[-4:], said)
                for k, v in new.items():
                    await con.execute("INSERT INTO user_settings (key, value) VALUES ($1, $2) "
                                      "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value", k, json.dumps(v))
                # what was said of the last source: the queue will say its own
                await con.execute("DELETE FROM state WHERE key IN ('hear:until', 'recognizer')")
                if new["stt_on"]:
                    await con.execute("DELETE FROM recognition WHERE status = 'error'")   # too long without Premium, for one: tried anew
                    by = settings.STT[model][0] + (tr(f", up to {hours} h a month", f", до {hours} год на місяць") if key else "")
                    await journal.told(con, tr(f"voice messages as text: {by}", f"голосові як текст: {by}"), owner=True)
                elif c.stt_on:
                    await journal.told(con, tr("voice messages as text: off", "голосові як текст: вимкнено"), owner=True)
            # what is deleted is wiped from the file at once, but from the journal of SQLite beside it only by this. 1: somebody reads it
            if set(saved.values()) - {key} and await pool.change(lambda con: con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]):
                print(tr("The old key leaves the disk once the AI clients and serve are closed.",
                         "Старий ключ зникне з диска, коли закриються AI-клієнти й serve."))
            if key and not said:
                print(tr("There was no connection to check the key: it is checked when the program works.",
                         "Ключ не перевірено, бо немає звʼязку: його буде перевірено, коли програма працюватиме."))
        print("\n".join(await recognition(pool, await settings.values(pool))))
        if source == "off":
            print(tr("What is text already stays.", "Те, що вже стало текстом, лишається."))
        elif source:
            print(tr(f"It works while an AI client or {home.RUN} serve is running.",
                     f"Працює, поки відкрито AI-клієнт або {home.RUN} serve."))
    await _with_db(voice)


async def cmd_status(_args) -> None:
    from .. import confirm, permits, settings
    from ..config import cfg
    from ..lang import tr
    from ..mcp_server import local, recognition

    async def status(pool) -> None:
        await settings.load(pool)
        st = {r["key"]: r for r in await pool.fetch("SELECT key, value, updated_at FROM state")}
        beat = local(st["heartbeat"]["updated_at"]) if "heartbeat" in st else "-"
        n = await pool.fetchrow("SELECT (SELECT count(*) FROM chats WHERE enabled) AS chats, (SELECT count(*) FROM messages) AS messages, "
                                "(SELECT count(*) FROM chats WHERE enabled AND NOT backfill_done) AS left, (SELECT count(*) FROM closed_chats) AS closed")
        signed = await _me(pool) or tr(f"not signed in: run {home.RUN} setup", f"вхід не виконано: запусти {home.RUN} setup")
        print(tr(f"Folder: {home.HOME}\nTelegram: {signed}\nLast read: {beat}\nFolders saved: {', '.join(cfg.folders) or '-'}\n"
                 f"Chats saved: {n['chats']}, messages {n['messages']}, history still being read: {n['left']}\nClosed to the agent: {n['closed']}",
                 f"Тека: {home.HOME}\nTelegram: {signed}\nВостаннє читалось: {beat}\nПапки, що зберігаються: {', '.join(cfg.folders) or '-'}\n"
                 f"Чатів зберігається: {n['chats']}, повідомлень {n['messages']}, історія ще дочитується: {n['left']}\nЗакрито для агента: {n['closed']}"))
        print(await _seen(pool))
        print(tr("Writing in Telegram: ", "Запис у Telegram: ") + _level(await permits.level(pool)))
        print("\n".join(await recognition(pool, cfg)))
        if waiting := await pool.fetchval(f"SELECT count(*) FROM requests WHERE {confirm.OPEN}"):
            print(tr(f"Waiting for your answer: {waiting}. To answer: {home.RUN} approve", f"Чекає твоєї відповіді: {waiting}. Відповісти: {home.RUN} approve"))
        for text in json.loads(st["problems"]["value"] or "[]") if "problems" in st else ():
            print("!", line(text))
        if rows := await pool.fetch("SELECT at, text FROM audit WHERE made_by = 'agent' ORDER BY id DESC LIMIT 10"):
            print(tr("What the agents changed last:", "Що останнім змінювали агенти:"))
            for r in rows:
                print(f"  {local(r['at'])}  {line(r['text'])}")
    await _with_db(status)


async def cmd_stdio(_args) -> None:
    from ..lang import tr
    from .login import person
    from .run import main as run
    if person():   # it would wait for the words of a client, and nothing would be seen
        print(tr(f"An AI client starts this by itself, and it waits for one now. To set it up: {home.RUN} setup. All the commands: {home.RUN} --help",
                 f"Це AI-клієнт запускає сам, і зараз воно чекає на нього. Налаштувати: {home.RUN} setup. Усі команди: {home.RUN} --help"), file=sys.stderr)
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
    phone, lang = {"action": "store_true", "help": "by phone number and code instead"}, {"choices": ("en", "uk"), "help": "the language of the program and of its answers"}
    c = sub.add_parser("setup", help="all of it at once: sign in, choose the folders to save, connect Claude Code, Claude Desktop, Cursor and Codex if they are here")
    c.add_argument("--phone", **phone)
    c.add_argument("--lang", **lang)
    c.add_argument("--remove", action="store_true", help="take the program out of these clients")
    c = sub.add_parser("login", help="sign in to Telegram by a QR code and choose the folders to save")
    c.add_argument("--phone", **phone)
    c.add_argument("--new-app", action="store_true", help="ask for api_id and api_hash again")
    c.add_argument("--lang", **lang)
    sub.add_parser("connect", help="show how to connect Claude, Cursor, Codex or VS Code by hand")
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
    c = sub.add_parser("voice", help="turn voice messages into text; without a source: show whether it is on")
    c.add_argument("source", nargs="?", choices=("telegram", "elevenlabs", "openai", "groq", "off"),
                   help="telegram: Telegram itself does it, with Telegram Premium for nothing more; elevenlabs, openai, groq: that service, "
                        "by your own key; off: not any more")
    c.add_argument("--hours", type=int, help="how many hours of sound a month a service may be paid for")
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
    try:
        home.make()
    except OSError as e:   # in English alone: the language is one of the settings, and they are in that folder
        raise SystemExit(f"The folder {home.HOME} cannot be made or used ({e.strerror or type(e).__name__}). Check TG_READER_HOME.") from None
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
