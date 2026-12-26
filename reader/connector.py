# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Signing in to Telegram from the panel: by QR code, or by phone number and code, then the 2FA password if there is one.

The panel calls this service on the internal network, with its own token. Telethon signs in here, the session is sealed
with the public key and left in core.logins, where the collector, the only one able to open it, takes it over. This
service can read back what became of a login, never a session.

What a person types is passed to Telethon and dropped: it is not kept in Login, not logged and not in any error. An
exception is logged by its type only: its text may quote the request.
"""
import asyncio
import contextlib
import hmac
import json
import logging
import math
import re
import secrets
import signal
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import asyncpg
import segno
from aiohttp import web
from telethon import errors, utils
from telethon.tl.functions.account import GetPasswordRequest
from telethon.tl.functions.auth import ImportLoginTokenRequest
from telethon.tl.types import auth

from .collect import LOGIN_REQUESTS, ReadOnlyClient, make_client, person_name
from .config import cfg
from .crypto import CryptoError, seal
from .lang import tr

log = logging.getLogger("reader.connector")

FAILED = tr("the sign-in failed, try again", "вхід не вдався, спробуй ще раз")
AGAIN = tr("start the sign-in again", "почни вхід знову")
CANCELLED = tr("the sign-in is cancelled", "вхід скасовано")
TIMED_OUT = tr(f"the time to sign in is up, {AGAIN}", f"час на вхід вийшов, {AGAIN}")
ABANDONED = tr(f"the sign-in page did not answer, {AGAIN}", f"сторінка входу не відповіла, {AGAIN}")
RESTARTING = tr(f"the sign-in service is restarting, {AGAIN}", f"сервіс входу перезапускається, {AGAIN}")
SILENT = tr("the collector does not answer, the account will appear once it starts", "збирач не відповідає, акаунт з'явиться, коли він запуститься")
PHONE_WRONG = tr("this number did not work, enter it with the country code", "номер не підійшов, введи його з кодом країни")
CODE_WRONG = tr("this code did not work", "код не підійшов")
PASSWORD_WRONG = tr("this password did not work", "пароль не підійшов")
NOT_NOW = tr("this step is not available now", "зараз цей крок недоступний")
BUSY = tr("the previous step is still under way, wait", "попередній крок ще виконується, зачекай")
SLOW = tr("Telegram has not answered yet, wait: there is no need to enter it again", "Telegram ще не відповів, зачекай: вводити ще раз не треба")
NOT_DIGITS = tr("the code for this number comes by e-mail or in words and cannot be entered here: sign in by the QR code",
                "код для цього номера приходить на пошту або словами, тут його не ввести: увійди за QR-кодом")
NO_LINK = tr("there is no connection to Telegram, try again", "немає зв'язку з Telegram, спробуй ще раз")
NO_API = tr("TG_API_ID and TG_API_HASH are not set on the server", "на сервері не задано TG_API_ID і TG_API_HASH")
NO_KEY = tr("there is no public key on the server, nobody can sign in", "на сервері немає відкритого ключа, вхід неможливий")
NO_DB = tr("the database is not available, try again in a minute", "база недоступна, спробуй за хвилину")
NOT_SAVED = tr("the sign-in could not be saved, try again", "не вдалося зберегти вхід, спробуй ще раз")
UNSURE = tr("it is not known whether the sign-in was saved: check in a minute whether the account has appeared",
            "невідомо, чи збережено вхід: перевір за хвилину, чи з'явився акаунт")
REASONS = (
    (errors.PhoneCodeExpiredError, tr(f"the code has expired, {AGAIN}", f"код застарів, {AGAIN}")),
    ((errors.PhoneNumberBannedError, errors.UserDeactivatedError, errors.UserDeactivatedBanError),
     tr("Telegram has blocked this account", "Telegram заблокував цей акаунт")),
    (errors.PhoneNumberUnoccupiedError, tr("there is no Telegram account with this number", "з цим номером немає акаунта Telegram")),
    ((errors.PhoneNumberFloodError, errors.PhonePasswordFloodError), tr("too many attempts to sign in, try later", "забагато спроб входу, спробуй пізніше")),
    ((errors.ApiIdInvalidError, errors.ApiIdPublishedFloodError),
     tr("Telegram does not accept TG_API_ID and TG_API_HASH", "Telegram не приймає TG_API_ID і TG_API_HASH")),
    (OSError, NO_LINK),   # ConnectionError and TimeoutError too
)
# a code by e-mail goes in another field of SignInRequest, which Telethon does not fill; the rest are not digits
CODE_ELSEWHERE = (auth.SentCodeTypeEmailCode, auth.SentCodeTypeSetUpEmailRequired, auth.SentCodeTypeSmsPhrase,
                  auth.SentCodeTypeSmsWord)


class LoginClient(ReadOnlyClient):
    """Signs in and out, and what Telethon itself asks right after a sign-in. No chat can be read with it."""
    writes = False
    allowed = LOGIN_REQUESTS | {
        "auth.ExportLoginTokenRequest", "auth.ImportLoginTokenRequest", "auth.LogOutRequest",
        "updates.GetStateRequest", "updates.GetDifferenceRequest", "users.GetUsersRequest", "help.GetConfigRequest"}


@dataclass
class Limits:   # seconds, except password_tries
    total: float = 600        # for the whole sign-in
    password_tries: int = 5
    first: float = 30         # for the first request after /start: its answer may be lost, and with it the only id
    step: float = 20          # how long a request of the panel waits for Telegram; the step itself goes on
    qr_min: float = 5         # the server's clock may be ahead: never ask for new QR codes without a pause
    poll: float = 1           # core.logins
    silent: float = 60        # no answer from the collector for this long: say so
    db: float = 15
    leave: float = 15         # to log out or disconnect
    answer: float = 3         # for the code or the password Telegram is checking, once given up; the service has 8 to stop


class Failed(Exception):
    """str() is one of the texts above, shown to the person."""


def reason(e: Exception) -> str:
    if isinstance(e, Failed):
        return str(e)
    if isinstance(e, errors.FloodError) and getattr(e, "seconds", 0):
        minutes = math.ceil(e.seconds / 60)
        wait = tr(f"{minutes} min", f"{minutes} хв") if minutes <= 120 else tr(f"{math.ceil(minutes / 60)} h", f"{math.ceil(minutes / 60)} год")
        return tr(f"Telegram asks to wait {wait}", f"Telegram просить зачекати {wait}")
    return next((text for types, text in REASONS if isinstance(e, types)), FAILED)


class Login:
    """One sign-in: qr -> (phone -> code) -> password -> saving -> done | failed. "phone": waiting for a number, the
    QR code is gone."""

    def __init__(self, user_id: int, account_id: int | None):
        self.id = secrets.token_urlsafe(24)
        self.user_id, self.account_id = user_id, account_id
        self.state, self.qr, self.hint, self.error = "qr", "", "", ""
        self.client: LoginClient | None = None
        self.task: asyncio.Task | None = None      # the step under way: one at a time
        self.stopper: asyncio.Task | None = None
        self.qr_loop: asyncio.Task | None = None   # after /phone: it may still be ending
        self.timer: asyncio.TimerHandle | None = None
        self.unseen: asyncio.TimerHandle | None = None   # until the panel shows that it knows the id
        self.shown = asyncio.Event()     # there is something to answer to /start
        self.tries = 0                   # wrong passwords
        self.stop_text = ""              # cancelled or out of time
        self.unanswered = False          # given up before Telegram answered to the code or the password
        self.offered = False             # a QR code was shown: from here on Telegram may have signed us in unseen
        self.signed_in = False
        self.handed_over = False         # the row is, or may be, in core.logins: the session is not ours to end
        self.released = False            # still saving, but the next login may start

    @property
    def finished(self) -> bool:
        return self.state in ("done", "failed")

    def view(self, error: str = "") -> dict:
        if self.finished:   # the page asks no more: whatever became of this request, it has to learn why it is over
            error = ""
        return {"state": self.state, "qr": self.qr, "hint": self.hint, "error": error or self.error}


class Logins:
    """The sign-in under way, one for the whole service."""
    STEPS = {"phone": ("qr", "phone"), "code": ("code",), "password": ("password",)}

    def __init__(self, client_factory, pool: asyncpg.Pool, public_key: Path, limits: Limits):
        self.client_factory, self.pool, self.public_key, self.limits = client_factory, pool, public_key, limits
        self.current: Login | None = None
        self._tasks: set[asyncio.Task] = set()   # asyncio itself keeps only weak references
        self._leaving: set[asyncio.Task] = set()   # those ending a session right now

    # ---------- what the panel asks ----------
    def find(self, login_id) -> Login | None:
        login = self.current
        if login is None or login.id != login_id:
            return None
        if login.unseen:
            login.unseen.cancel()
        return login

    async def start(self, user_id: int, account_id: int | None) -> Login | None:
        """None: another sign-in is under way."""
        if self.current and not (self.current.finished or self.current.released):
            return None
        login = self.current = Login(user_id, account_id)
        loop = asyncio.get_running_loop()
        login.timer = loop.call_later(self.limits.total, lambda: self._spawn(self.stop(login, TIMED_OUT)))
        login.task = self._spawn(self._guard(login, self._by_qr))
        try:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(login.shown.wait(), self.limits.step)
        finally:   # also when the request is dropped. Only the first one: later a phone may put the page to sleep
            login.unseen = loop.call_later(self.limits.first, lambda: self._spawn(self.stop(login, ABANDONED)))
        return login

    def minutes_left(self) -> int:
        """Until the sign-in under way is given up at the latest: its page may be gone, and then nobody cancels it."""
        return max(1, math.ceil((self.current.timer.when() - asyncio.get_running_loop().time()) / 60))

    async def step(self, login: Login, name: str, value: str) -> dict:
        if login.state not in self.STEPS[name] or login.stop_text:
            return login.view(NOT_NOW)
        if login.state == "qr":
            if not login.qr:
                return login.view(BUSY)
            login.qr_loop = login.task
            login.qr_loop.cancel()   # it changes nothing in login from here on
            login.state, login.qr = "phone", ""
        elif not login.task.done():
            return login.view(BUSY)
        login.error = ""
        if name == "phone":
            login.task = self._spawn(self._guard(login, self._send_code, value))
        else:
            login.task = self._spawn(self._guard(login, self._enter_code if name == "code" else self._enter_password, value))
        await asyncio.wait({login.task}, timeout=self.limits.step)
        if login.stopper:   # cancelled meanwhile: answer with what it came to
            await asyncio.wait({login.stopper})
        return login.view("" if login.task.done() or login.state == "saving" else SLOW)

    async def stop(self, login: Login, text: str) -> None:
        """Give the sign-in up, unless it is already with the collector. Safe to call twice."""
        if login.stopper is None:
            login.stopper = self._spawn(self._stop(login, text))
        await asyncio.wait({login.stopper})

    async def close(self) -> None:
        """The service stops: end what is under way, and let sessions being ended end, of earlier logins too."""
        if self.current:
            await self.stop(self.current, RESTARTING)
        while self._leaving:
            await asyncio.wait(self._leaving)

    # ---------- steps ----------
    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._ended)
        return task

    def _ended(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception():   # taken here, or asyncio would log it with its text
            log.error("a task of a login ended with %s", type(task.exception()).__name__)

    async def _guard(self, login: Login, step, *args) -> None:
        try:
            await step(login, *args)
        except Exception as e:  # noqa: BLE001
            await self._fail(login, reason(e), str(e) if isinstance(e, Failed) else type(e).__name__)

    async def _by_qr(self, login: Login) -> None:
        # what would make the sign-in useless is found before the person does anything
        try:
            seal(b"", self.public_key)
        except CryptoError:
            raise Failed(NO_KEY) from None
        try:
            await self.pool.fetchval("SELECT id FROM core.logins LIMIT 0", timeout=self.limits.db)
        except Exception as e:  # noqa: BLE001
            log.warning("the database: %s", type(e).__name__)
            raise Failed(NO_DB) from None
        login.client = self.client_factory()
        await login.client.connect()
        try:
            user = await self._scanned(login)
        except errors.SessionPasswordNeededError:
            await self._ask_password(login)
        else:
            await self._save(login, user)

    async def _scanned(self, login: Login):
        """Keep a fresh QR code on the screen until it is scanned: Telegram answers only a wait() that is running."""
        client = login.client
        qr = await client.qr_login()
        while login.state == "qr" and not login.stop_text:   # Telethon may swallow a cancellation
            answer = qr._resp
            if not isinstance(answer, auth.LoginToken):   # accepted between wait() and recreate(): do what wait() does
                if isinstance(answer, auth.LoginTokenMigrateTo):
                    await client._switch_dc(answer.dc_id)
                    answer = await client(ImportLoginTokenRequest(answer.token))
                if not isinstance(answer, auth.LoginTokenSuccess):
                    raise Failed(FAILED)
                return answer.authorization.user
            login.offered = True
            login.qr = segno.make(qr.url).svg_data_uri()
            login.shown.set()
            left = (qr.expires - datetime.now(timezone.utc)).total_seconds()
            try:
                return await qr.wait(max(left, self.limits.qr_min))
            except TimeoutError:
                await qr.recreate()
        raise asyncio.CancelledError

    async def _send_code(self, login: Login, value: str) -> None:
        if login.qr_loop:
            await asyncio.wait({login.qr_loop})
            if login.state != "phone":   # the QR code was accepted after all, and the loop went on with it
                return
        # a pasted number brings marks nobody sees, dashes and dots; all the rest stays for parse_phone() to refuse, so that
        # an extension or a second number is not taken for more digits of this one
        phone = utils.parse_phone("".join(c for c in value if c != "." and unicodedata.category(c) not in ("Cf", "Pd")))
        try:
            if not phone:
                raise errors.PhoneNumberInvalidError(None)
            sent = await login.client.send_code_request(phone)   # Telethon remembers the number for sign_in()
        except errors.PhoneNumberInvalidError:
            login.error = PHONE_WRONG
        else:
            if isinstance(sent.type, CODE_ELSEWHERE):
                raise Failed(NOT_DIGITS)
            login.state = "code"

    async def _enter_code(self, login: Login, value: str) -> None:
        code = re.sub(r"[\s-]", "", value)
        try:
            if not code:
                raise errors.PhoneCodeEmptyError(None)
            user = await login.client.sign_in(code=code)
        except (errors.PhoneCodeInvalidError, errors.PhoneCodeEmptyError):
            login.error = CODE_WRONG
        except errors.SessionPasswordNeededError:
            await self._ask_password(login)
        else:
            await self._save(login, user)

    async def _ask_password(self, login: Login) -> None:
        login.hint = (await login.client(GetPasswordRequest())).hint or ""
        login.state, login.qr = "password", ""

    async def _enter_password(self, login: Login, value: str) -> None:
        try:
            user = await login.client.sign_in(password=value)
        except errors.PasswordHashInvalidError:
            login.tries += 1
            if login.tries >= self.limits.password_tries:
                raise Failed(tr(f"the password did not work {login.tries} times, {AGAIN}", f"пароль не підійшов {login.tries} разів, {AGAIN}")) from None
            login.error = PASSWORD_WRONG
        else:
            await self._save(login, user)

    # ---------- after the sign-in ----------
    async def _save(self, login: Login, user) -> None:
        """Seal, disconnect, store. Never interrupted: _stop() waits for it."""
        login.state, login.signed_in = "saving", True
        login.qr = login.hint = ""
        sealed = seal(login.client.session.save().encode("utf-8"), self.public_key)
        # before the row: the collector connects with this key as soon as it sees it, and Telegram ends a session
        # used from two places
        await asyncio.wait_for(login.client.disconnect(), self.limits.leave)
        row_id = await self._store(login, user.id, person_name(user) or "", sealed)
        self._spawn(self._follow(login, row_id))

    async def _store(self, login: Login, tg_id: int, name: str, sealed: str) -> int:
        try:
            con = await self.pool.acquire(timeout=self.limits.db)
        except Exception as e:  # noqa: BLE001
            log.warning("the database: %s", type(e).__name__)
            raise Failed(NO_DB) from None
        try:
            if login.stop_text:
                raise Failed(login.stop_text)
            login.handed_over = True   # from here the row may exist, whatever comes back
            return await con.fetchval(
                "INSERT INTO core.logins (user_id, account_id, tg_id, name, sealed) VALUES ($1, $2, $3, $4, $5) RETURNING id",
                login.user_id, login.account_id, tg_id, name, sealed, timeout=self.limits.db + 5)   # the server gives up first
        except asyncpg.PostgresError as e:
            log.warning("storing a login: %s", type(e).__name__)
            # the server refused the row, so it is not there; a connection that ended says nothing about it
            if isinstance(e, asyncpg.PostgresConnectionError) or (
                    isinstance(e, asyncpg.OperatorInterventionError) and not isinstance(e, asyncpg.QueryCanceledError)):
                raise Failed(UNSURE) from None
            login.handed_over = False
            raise Failed(NOT_SAVED) from None
        except (OSError, asyncpg.InterfaceError) as e:
            log.warning("storing a login: %s", type(e).__name__)
            raise Failed(UNSURE) from None
        finally:
            with contextlib.suppress(Exception):   # the row counts, not the connection
                await self.pool.release(con)

    async def _follow(self, login: Login, row_id: int) -> None:
        """Until the collector has taken the login or refused it, also when the panel is already at the next one."""
        loop = asyncio.get_running_loop()
        silent_from, pause = loop.time() + self.limits.silent, self.limits.poll
        while True:
            try:
                r = await self.pool.fetchrow("SELECT status, error FROM core.logins WHERE id = $1", row_id,
                                             timeout=self.limits.db)
            except Exception as e:  # noqa: BLE001
                log.warning("asking about a login: %s", type(e).__name__)
            else:
                if r is None:
                    return await self._fail(login, FAILED, "the row is gone")
                if r["status"] == "rejected":
                    login.handed_over = False   # nobody took the session: it is ours to end
                    return await self._fail(login, r["error"] or FAILED, "rejected")
                if r["status"] == "done":
                    login.state, login.error, login.client = "done", "", None
                    login.timer.cancel()
                    log.info("a login is taken over by the collector")
                    return
            if loop.time() > silent_from:
                login.error, pause = SILENT, self.limits.poll * 5
            await asyncio.sleep(pause)

    async def _stop(self, login: Login, text: str) -> None:
        if login.finished:
            return
        login.stop_text = text
        if login.state in ("code", "password"):   # a cancellation does not recall the request: it may still sign in
            await asyncio.wait({login.task}, timeout=self.limits.answer)
        if not login.task.done():
            if login.state != "saving":
                login.unanswered = login.state in ("code", "password")
                login.task.cancel()
            await self._over(login, login.task)
        if login.qr_loop:   # the step that waited for it is cancelled, but it may be saving what it signed in
            await self._over(login, login.qr_loop)
        if login.finished:
            return
        if login.handed_over:
            login.released = True
        else:
            await self._fail(login, text, "stopped")

    async def _over(self, login: Login, task: asyncio.Task) -> None:
        """Wait for a cancelled task. Telethon may swallow the cancellation and go on waiting for a silent data centre:
        repeat it then, but never while a session is being saved or ended."""
        while not (await asyncio.wait({task}, timeout=self.limits.leave))[0]:
            if login.state != "saving" and not login.finished:
                task.cancel()

    async def _fail(self, login: Login, text: str, why: str) -> None:
        if login.finished:
            return
        log.warning("login failed in state %s: %s", login.state, why)
        login.state, login.error, login.qr, login.hint = "failed", text, "", ""
        login.timer.cancel()
        login.shown.set()
        client, login.client = login.client, None
        if client is None:
            return
        task = asyncio.current_task()
        self._leaving.add(task)
        ours = (login.offered or login.signed_in) and not login.handed_over
        try:
            if ours:
                await asyncio.wait_for(self._log_out(login, client), self.limits.leave)
        except asyncio.CancelledError:   # the service has no more time
            log.warning("cut short: unknown whether a session is left")
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("%s: %s", "an unused session is not ended" if login.signed_in else
                        "unknown whether Telegram signed in, a session may be left", type(e).__name__)
        finally:
            try:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(client.disconnect(), self.limits.leave)
            finally:
                self._leaving.discard(task)

    async def _log_out(self, login: Login, client: LoginClient) -> None:
        """Leave no session behind that nobody holds."""
        if not client.is_connected():
            try:
                await client.connect()
            except Exception:  # noqa: BLE001 - Telethon asks for updates at the end of connect(); not needed here
                if not client.is_connected():
                    raise
        # an interrupted step may have signed in unseen. Not is_user_authorized(): Telethon remembers its first answer,
        # and asks it itself, before the sign-in, when the number lives in another data centre
        if not login.signed_in and await client.get_me() is None:
            if login.unanswered:
                log.warning("a session may be left: given up before Telegram answered")
            return
        if not await client.log_out():
            log.warning("Telegram did not end an unused session")


def _id(value) -> bool:
    return type(value) is int and 0 < value < 2 ** 31


def build_app(client_factory, pool: asyncpg.Pool, public_key: Path, *, token: str,
              limits: Limits | None = None) -> web.Application:
    logins = Logins(client_factory, pool, public_key, limits or Limits())

    def error(status: int, text: str) -> web.Response:
        return web.json_response({"error": text}, status=status)

    @web.middleware
    async def guard(request, handler):
        given = request.headers.get("X-Connector-Token", "").encode("utf-8", "surrogateescape")
        if not token or not hmac.compare_digest(given, token.encode()):
            return error(401, "unauthorized")
        try:
            return await handler(request)
        except web.HTTPException:
            raise
        except Exception as e:  # noqa: BLE001
            log.error("%s: %s", request.path, type(e).__name__)
            return error(500, tr("the sign-in service has failed", "помилка сервісу входу"))

    def with_body(handler):
        async def read(request):
            try:
                body = json.loads(await request.read())
            except (ValueError, RecursionError):
                body = None
            return await handler(body) if isinstance(body, dict) else error(400, tr("JSON is expected", "очікую JSON"))
        return read

    def with_login(handler):
        async def find(body):
            login = logins.find(body.get("id"))
            return await handler(login, body) if login else error(404, tr("there is no such sign-in", "такого входу немає"))
        return with_body(find)

    async def start(body):
        user_id, account_id = body.get("user_id"), body.get("account_id")
        if not _id(user_id) or not (account_id is None or _id(account_id)):
            return error(400, tr("user_id or account_id is wrong", "user_id або account_id неправильний"))
        login = await logins.start(user_id, account_id)
        if login is None:
            return error(409, tr(f"another sign-in is under way, a new one can be started in {logins.minutes_left()} min at the latest",
                                 f"уже триває інший вхід, почати новий можна буде не пізніше ніж за {logins.minutes_left()} хв"))
        return web.json_response({"id": login.id, **login.view()})

    async def state(login, _body):
        return web.json_response(login.view())

    def step(name: str):
        async def enter(login, body):
            value = body.get("value")
            if not isinstance(value, str) or not 0 < len(value) <= 256:
                return error(400, tr("value: a string of up to 256 characters", "value: рядок до 256 символів"))
            return web.json_response(await logins.step(login, name, value))
        return with_login(enter)

    async def cancel(login, _body):
        await logins.stop(login, CANCELLED)
        return web.json_response({"ok": True})

    async def on_shutdown(_app):
        await logins.close()

    app = web.Application(middlewares=[guard], client_max_size=4096)
    app["logins"] = logins
    app.on_shutdown.append(on_shutdown)
    app.add_routes([web.post("/start", with_body(start)), web.post("/state", with_login(state)),
                    web.post("/cancel", with_login(cancel)), *(web.post(f"/{name}", step(name)) for name in Logins.STEPS)])
    return app


def quiet_libraries() -> None:
    """Telethon logs a request it could not pack whole, at ERROR: the number, the code. aiohttp quotes a malformed
    request. What matters is logged here, by the type of the exception."""
    for name in ("telethon", "aiohttp.server"):
        logging.getLogger(name).setLevel(logging.CRITICAL)


def new_client() -> LoginClient:
    if not (cfg.tg_api_id and cfg.tg_api_hash):
        raise Failed(NO_API)
    return make_client(cls=LoginClient, flood_sleep=0)


async def run_connector() -> None:
    quiet_libraries()
    if not cfg.connector_token:
        log.warning("CONNECTOR_TOKEN is empty or still the one of .env.example: every request is refused")
    # min_size=0: the collector creates the role and sets its password, maybe later than this starts
    pool = await asyncpg.create_pool(cfg.connector_db_url, min_size=0, max_size=2)
    runner = web.AppRunner(build_app(new_client, pool, Path(cfg.key_dir) / "master.pub", token=cfg.connector_token),
                           access_log=None)
    await runner.setup()
    await web.TCPSite(runner, cfg.connector_bind, 8080).start()   # internal network only
    log.info("connector on %s:8080", cfg.connector_bind)
    stop = asyncio.Event()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
    await stop.wait()
    with contextlib.suppress(TimeoutError):   # a sign-in cut short must not leave a session behind; docker waits 10 s
        await asyncio.wait_for(runner.cleanup(), 8)
