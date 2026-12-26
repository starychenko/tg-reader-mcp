# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Signing in to Telegram in a terminal: by a QR code, or by phone number and code; then the 2FA password if there is one.

What is typed goes to Telethon and is dropped. A new sign-in makes a session of its own, so it may go on beside a copy of
the program that is connected: that one sees the new file and takes it over."""
import asyncio
import contextlib
import getpass
import json
import math
import os
import re
import sys
import threading
import unicodedata
from datetime import datetime, timezone

import segno
from telethon import errors, utils
from telethon.tl.functions.account import GetPasswordRequest
from telethon.tl.functions.auth import ImportLoginTokenRequest
from telethon.tl.functions.messages import GetDialogFiltersRequest
from telethon.tl.types import auth

from ..collect import FLOOD, make_client, person_name
from ..common import set_state
from ..connector import CODE_ELSEWHERE, LoginClient
from ..lang import tr
from . import home, store

TRIES = 5


class Stop(Exception):
    """The text is for the person."""


class SignIn(LoginClient):
    """And the names of the folders, to ask which of them to save. No chat can be read with it."""
    allowed = LoginClient.allowed | {"messages.GetDialogFiltersRequest"}


REASONS = (
    ((errors.PhoneNumberBannedError, errors.UserDeactivatedError, errors.UserDeactivatedBanError),
     tr("Telegram has blocked this account.", "Telegram заблокував цей акаунт.")),
    (errors.PhoneNumberUnoccupiedError, tr("There is no Telegram account with this number.", "З цим номером немає акаунта Telegram.")),
    (errors.PhoneCodeExpiredError, tr("The code has expired: start again.", "Код застарів: почни спочатку.")),
    ((errors.PhoneNumberFloodError, errors.PhonePasswordFloodError),
     tr("Too many attempts to sign in: try later.", "Забагато спроб входу: спробуй пізніше.")),
    ((errors.ApiIdInvalidError, errors.ApiIdPublishedFloodError),
     tr(f"Telegram does not accept this api_id and api_hash: check them at https://my.telegram.org/apps and run {home.RUN} login --new-app.",
        f"Telegram не приймає ці api_id і api_hash: перевір їх на https://my.telegram.org/apps і запусти {home.RUN} login --new-app.")),
    (OSError, tr("No connection to Telegram: try again.", "Немає звʼязку з Telegram: спробуй ще раз.")),
)


def reason(e: Exception) -> str:
    """Never the text of the error: it may quote what was typed."""
    if isinstance(e, Stop):
        return str(e)
    if isinstance(e, store.Newer):
        return tr("The archive was made by a newer version of the program: update it.", "Архів зробила новіша версія програми: онови її.")
    if isinstance(e, FLOOD) or isinstance(e, errors.FloodError) and getattr(e, "seconds", 0):
        return tr(f"Telegram asks to wait {math.ceil(e.seconds / 60)} min.", f"Telegram просить зачекати {math.ceil(e.seconds / 60)} хв.")
    return next((text for types, text in REASONS if isinstance(e, types)),
                tr(f"The sign-in failed ({type(e).__name__}).", f"Вхід не вдався ({type(e).__name__})."))


def drawn(url: str) -> str:
    """Black on white whatever the colours of the terminal, two rows of the code in a line: a phone reads no inverted one."""
    rows = [list(r) for r in segno.make(url, micro=False).matrix_iter(border=2)]
    if len(rows) % 2:
        rows.append([0] * len(rows[0]))
    ch = {(0, 0): " ", (1, 0): "\u2580", (0, 1): "\u2584", (1, 1): "\u2588"}
    return "\n".join("\x1b[38;5;16;48;5;231m" + "".join(ch[bool(a), bool(b)] for a, b in zip(top, low)) + "\x1b[0m"
                     for top, low in zip(rows[::2], rows[1::2]))


def person() -> bool:
    """Whether somebody types here. On Windows NUL, what an agent's command has for its input, says it is a terminal too."""
    if not sys.stdin or not sys.stdin.isatty():
        return False
    if os.name != "nt":
        return True
    import ctypes
    import msvcrt
    return bool(ctypes.windll.kernel32.GetConsoleMode(ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno())), ctypes.byref(ctypes.c_ulong())))


def drop_typed() -> None:
    """What was typed before a question is no answer to it."""
    with contextlib.suppress(Exception):
        if os.name == "nt":
            import msvcrt
            while msvcrt.kbhit():
                msvcrt.getwch()
        else:
            import termios
            termios.tcflush(sys.stdin, termios.TCIFLUSH)


async def yes(prompt: str) -> bool | None:
    """None: neither yes nor no."""
    drop_typed()
    word = (await typed(prompt)).strip().lower()
    return True if word in {"y", "yes", *tr("y yes", "т так").split()} else False if word in {"n", "no", *tr("n no", "н ні").split()} else None


async def typed(prompt: str, hidden: bool = False) -> str:
    """In a thread that nobody waits for: at Ctrl+C asyncio.to_thread() would, until a line is typed (cli.main())."""
    loop = asyncio.get_running_loop()
    line = loop.create_future()

    def ready(call, value) -> None:
        if not line.done():
            call(value)

    def ask() -> None:
        try:
            told = line.set_result, (getpass.getpass if hidden else input)(prompt)
        except BaseException as e:  # noqa: BLE001 - EOFError, for one: nobody is there to ask
            told = line.set_exception, e
        with contextlib.suppress(RuntimeError):   # the program has ended meanwhile
            loop.call_soon_threadsafe(ready, *told)
    threading.Thread(target=ask, daemon=True).start()
    return (await line).strip()


async def by_qr(client, taken):
    print(tr("In Telegram on the phone: Settings - Devices - Link Desktop Device. Scan this code (or stop with Ctrl+C and run the same command with --phone):",
             "У Telegram на телефоні: Налаштування - Пристрої - Підключити пристрій. Скануй код (або зупини Ctrl+C і запусти ту саму команду з --phone):"))
    qr = await client.qr_login()
    taken()
    while True:   # a code lives half a minute; Telegram answers only a wait() that is running
        answer = qr._resp
        if not isinstance(answer, auth.LoginToken):   # accepted between wait() and recreate()
            if isinstance(answer, auth.LoginTokenMigrateTo):
                await client._switch_dc(answer.dc_id)
                answer = await client(ImportLoginTokenRequest(answer.token))
            if not isinstance(answer, auth.LoginTokenSuccess):
                raise Stop(tr("The sign-in failed.", "Вхід не вдався."))
            return answer.authorization.user
        print(drawn(qr.url))
        try:
            return await qr.wait(max((qr.expires - datetime.now(timezone.utc)).total_seconds(), 5))
        except TimeoutError:
            print(tr("That code has expired, here is a new one:", "Той код застарів, ось новий:"))
            await qr.recreate()


async def by_phone(client, taken):
    for left in range(TRIES, 0, -1):
        value = await typed(tr("Phone with the country code (+...): ", "Телефон з кодом країни (+...): "))
        phone = utils.parse_phone("".join(c for c in value if c != "." and unicodedata.category(c) not in ("Cf", "Pd")))
        try:
            if not phone:
                raise errors.PhoneNumberInvalidError(None)
            sent = await client.send_code_request(phone)
            taken()
            break
        except errors.PhoneNumberInvalidError:
            print(tr("Telegram does not take this number.", "Telegram не приймає цей номер."))
    else:
        raise Stop(tr("The number did not fit.", "Номер не підійшов."))
    if isinstance(sent.type, CODE_ELSEWHERE):
        raise Stop(tr("The code for this number comes by e-mail or in words, which cannot be typed here: sign in by the QR code.",
                      "Код для цього номера приходить на пошту або словами, тут його не ввести: увійди за QR-кодом."))
    for left in range(TRIES, 0, -1):
        code = re.sub(r"[\s-]", "", await typed(tr("The code from Telegram: ", "Код з Telegram: "), hidden=True))
        try:
            if not code:
                raise errors.PhoneCodeEmptyError(None)
            return await client.sign_in(code=code)
        except (errors.PhoneCodeInvalidError, errors.PhoneCodeEmptyError):
            print(tr("The code did not fit.", "Код не підійшов."))
    raise Stop(tr("The code did not fit, start again.", "Код не підійшов, почни спочатку."))


async def by_password(client):
    hint = " ".join(((await client(GetPasswordRequest())).hint or "").split())
    if hint:
        print(tr(f"The hint: {hint}", f"Підказка: {hint}"))
    for left in range(TRIES, 0, -1):
        try:
            return await client.sign_in(password=await typed(tr("The 2FA password (not shown): ", "Пароль 2FA (не видно): "), hidden=True))
        except errors.PasswordHashInvalidError:
            print(tr("The password did not fit.", "Пароль не підійшов."))
    raise Stop(tr("The password did not fit, start again.", "Пароль не підійшов, почни спочатку."))


def chosen(line: str, names: list[str]) -> list[str] | None:
    """"1, 3" -> the folders under these numbers; None: something else was typed."""
    parts = [p for p in re.split(r"[\s,;]+", line.strip()) if p]
    if all(p.isascii() and p.isdigit() and 1 <= int(p) <= len(names) for p in parts):
        return [names[i] for i in sorted({int(p) - 1 for p in parts})]
    return None


async def ask_folders(pool, names: list[str]) -> list[str]:
    row = await pool.fetchval("SELECT value FROM settings WHERE key = 'folders'")
    now = json.loads(row) if row else []
    if not names:
        print(tr("There are no folders in this Telegram. Ask the agent to save the chats you need, or make a folder and run: "
                 f"{home.RUN} folders", "У цьому Telegram немає папок. Попроси агента зберігати потрібні чати або створи папку і запусти: "
                 f"{home.RUN} folders"))
        return []
    print(tr("Chats of which folders to save, so that they can be searched? The others can be read live only.",
             "Чати яких папок зберігати, щоб по них шукати? Решту можна читати лише онлайн."))
    for i, name in enumerate(names, 1):
        print(f"  {i}. {name}" + (tr(" (saved now)", " (зараз зберігається)") if name.lower() in {f.lower() for f in now} else ""))
    while (picked := chosen(await typed(tr("Numbers separated by commas, or Enter for none: ", "Номери через кому або Enter, якщо жодної: ")),
                            names)) is None:
        print(tr(f"Numbers from 1 to {len(names)}.", f"Номери від 1 до {len(names)}."))
    if not picked and (by_hand := await pool.fetchval("SELECT count(*) FROM chat_rules WHERE mode = 'include'")):
        print(tr(f"No folder is saved then. Chats added one by one still are: {by_hand}. The agent takes one off when asked to.",
                 f"Тоді жодна папка не зберігається. Чати, додані по одному, зберігаються й далі: {by_hand}. Прибрати такий чат можна, попросивши агента."))
    elif not picked:
        print(tr(f"Nothing is saved then: the agent reads the chats live only. To choose later: {home.RUN} folders",
                 f"Тоді нічого не зберігається: агент читає чати лише онлайн. Вибрати пізніше: {home.RUN} folders"))
    return picked


async def ask_sight(pool, every: bool = True) -> list[str] | None:
    """The folders whose chats agents will see, and no others. every: or all the chats, if he presses Enter; None then."""
    names = json.loads(await pool.fetchval("SELECT value FROM state WHERE key = 'folders'") or "[]")
    if not names:
        return None if every else []
    print(tr("Which chats do agents see? All but those you close, or only the chats of the folders you name here.",
             "Які чати бачать агенти? Усі, крім закритих, або лише чати папок, які ти тут назвеш.") if every else
          tr("The chats of which folders do agents see?", "Чати яких папок бачать агенти?"))
    for i, name in enumerate(names, 1):
        print(f"  {i}. {name}")
    while (picked := chosen(await typed(tr("Numbers separated by commas, or Enter for all the chats: ", "Номери через кому або Enter, якщо всі чати: ") if every else
                                        tr("Numbers separated by commas, or Enter for none: ", "Номери через кому або Enter, якщо жодної: ")), names)) is None:
        print(tr(f"Numbers from 1 to {len(names)}.", f"Номери від 1 до {len(names)}."))
    return picked or (None if every else [])


async def titles(client) -> list[str]:
    res = await client(GetDialogFiltersRequest())
    out = [str(getattr(f.title, "text", f.title) or "").strip() for f in getattr(res, "filters", res) if hasattr(f, "title")]
    return [t for t in dict.fromkeys(out) if t]


async def application(new: bool) -> tuple[int, str]:
    """The api_id of the person: Telegram gives one to every developer, and one for all users would be blocked for all."""
    given = home.settings()
    if not new and given.get("TG_API_ID", "").isdecimal() and given.get("TG_API_HASH"):
        return int(given["TG_API_ID"]), given["TG_API_HASH"]
    print(tr("Telegram asks every program for an api_id. Get yours, once: https://my.telegram.org/apps (any name and platform).",
             "Telegram вимагає від кожної програми api_id. Отримай свій, один раз: https://my.telegram.org/apps (назва й платформа будь-які)."))
    for left in range(TRIES, 0, -1):
        api_id = await typed("api_id: ")
        api_hash = await typed(tr("api_hash (not shown): ", "api_hash (не видно): "), hidden=True)
        if api_id.isdecimal() and re.fullmatch(r"[0-9a-fA-F]{32}", api_hash):
            return int(api_id), api_hash
        print(tr("api_id is a number and api_hash is 32 letters and digits: check that they are not swapped.",
                 "api_id - число, api_hash - 32 літери й цифри: перевір, чи не переплутано."))
    raise Stop(tr("Without them there is no sign-in.", "Без них увійти не можна."))


async def login(phone: bool = False, new_app: bool = False) -> None:
    if not person():   # an agent that runs it would see the code
        raise Stop(tr(f"Run {home.RUN} login yourself, in a terminal window.", f"Запусти {home.RUN} login сам, у вікні терміналу."))
    api_id, api_hash = await application(new_app)

    def taken() -> None:
        """Telegram knows them: whoever stops at the code, to go on with --phone, does not look for them again. Those of the last sign-in stay."""
        if not home.settings().get("TG_API_ID"):
            home.remember(TG_API_ID=str(api_id), TG_API_HASH=api_hash)
    client = make_client("", api_id, api_hash, SignIn)
    pool = await store.open_db(home.DATABASE)
    try:
        await client.connect()
        try:
            user = await (by_phone if phone else by_qr)(client, taken)
        except errors.SessionPasswordNeededError:
            user = await by_password(client)
        try:
            name, before = person_name(user), json.loads(await pool.fetchval("SELECT value FROM state WHERE key = 'me'") or "{}")
            if before.get("id") not in (None, user.id):   # the chats of two people would be mixed
                raise Stop(tr(f"{home.HOME} holds the archive of another Telegram, {before.get('name')}. Sign in as before, or give the other one "
                              "a folder of its own: TG_READER_HOME.",
                              f"У {home.HOME} архів іншого Telegram, {before.get('name')}. Увійди в той самий або задай для іншого "
                              "окрему теку: TG_READER_HOME."))
            print(tr(f"Signed in as {name}.", f"Увійшли як {name}."))
            names = sorted(await titles(client))   # as they are kept: the next question gives them the same numbers
            folders = await ask_folders(pool, names)
        except BaseException:   # no session is left behind that nobody holds
            await asyncio.wait_for(client.log_out(), 15)
            raise
        await save_folders(pool, folders)
        # what the program would write once it has connected: the commands and the agent are told the same until then
        await set_state(pool, "me", json.dumps({"id": user.id, "name": name, "username": user.username}, ensure_ascii=False))
        await set_state(pool, "folders", json.dumps(names, ensure_ascii=False))
        await pool.execute("DELETE FROM state WHERE key IN ('session', 'alert:collector', 'peers')")
        home.remember(TG_API_ID=str(api_id), TG_API_HASH=api_hash)
        session = client.session.save()
        await asyncio.wait_for(client.disconnect(), 15)   # before the file: whoever sees it connects at once
        if home.session_made():   # a copy that is running may be connected with it: it is not for this one to end
            print(tr('The last sign-in is not used any more. If it is still in Telegram, Settings - Devices, end it there: the older one of those called "Reader".',
                     'Попередній вхід більше не потрібен. Якщо він ще є в Telegram, Налаштування - Пристрої, заверши його там: "Reader", старіший.'))
        home.write(home.SESSION, session)
    finally:
        try:
            await asyncio.wait_for(client.disconnect(), 15)
        finally:
            await pool.close()


async def save_folders(pool, folders: list[str]) -> None:
    await pool.execute("INSERT INTO settings (key, value) VALUES ('folders', $1) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                       json.dumps(folders, ensure_ascii=False))
    await pool.execute("SELECT request_rules_refresh()")
