"""Signing in to Telegram through the connector, with a stand-in for Telethon, against a real, EMPTY Postgres "reader".

    DATABASE_URL=postgresql://reader:pw@localhost:5432/reader python tests/connector.py
"""
import asyncio
import contextlib
import dataclasses
import io
import logging
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit, urlunsplit

OWNER = os.environ["DATABASE_URL"]
PW = "itCon1234567890ab"
os.environ["CONNECTOR_DB_PASSWORD"] = PW

import asyncpg  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402
from telethon import errors  # noqa: E402
from telethon.crypto import AuthKey  # noqa: E402
from telethon.sessions import StringSession  # noqa: E402
from telethon.tl.types import User, auth  # noqa: E402

from reader import common, connector, crypto, logins  # noqa: E402

PHONE, CODE, PASSWORD, HINT = "+380501112233", "73915", "Secret-2fa pass", "дівоче прізвище"
TOKEN = "itConnectorToken123"
KEYS = Path(tempfile.mkdtemp())
FAST = connector.Limits(total=30, poll=0.02, silent=30, step=5, leave=2, qr_min=0.02, answer=0.2)
sessions_made: list[str] = []
LOGS = io.StringIO()


def new_session() -> StringSession:
    s = StringSession()
    s.set_dc(2, "149.154.167.51", 443)
    s.auth_key = AuthKey(os.urandom(256))
    sessions_made.append(s.save())
    return s


class FakeQR:
    def __init__(self, client):
        self.client, self.n = client, 0

    async def recreate(self):
        self.n += 1
        self.client.exports += 1
        if self.client.export_error:
            raise self.client.export_error
        # accepted by the phone just before recreate(): the answer is no longer a token to show
        self._resp = self.client.gap if self.client.gap and self.n >= self.client.gap_from else auth.LoginToken(None, b"")

    @property
    def url(self):
        return f"tg://login?token=qrSecret{self.n}"

    @property
    def expires(self):
        self._resp.expires   # only a token has it, as in Telethon
        return datetime.now(timezone.utc) + timedelta(seconds=self.client.qr_ttl)

    async def wait(self, timeout=None):
        try:
            await asyncio.wait_for(self.client.scanned.wait(), timeout)
        except asyncio.CancelledError:
            if not self.client.swallows_cancel:
                raise
            if self.client.slow_scan:
                await self.client.slow_scan.wait()
        return self.client.signed(self.client.scan_error)


class FakeClient:
    """What the connector uses of Telethon. Counts what matters: log_out(), disconnect(), requests."""

    def __init__(self, tg_id=501, qr_ttl=30.0):
        self.session, self.tg_id, self.qr_ttl = new_session(), tg_id, qr_ttl
        self.scanned, self.scan_error, self.export_error, self.gap = asyncio.Event(), None, None, None
        self.connected, self.connect_error = False, None
        self.authorized = False           # what Telegram knows
        self.cached = None                # what Telethon remembers of it: is_user_authorized() asks once
        self.swallows_cancel, self.out_hang, self.dc = False, None, 2
        self.slow_scan = None             # an Event: the scan is under way until it is set
        self.gap_from = 2                 # which answer to an export is self.gap
        self.events: list[str] = []
        self.exports = self.codes = self.sign_ins = 0
        self.code_errors: list = []       # raised by the next sign_in() calls, one each
        self.phone_errors: list = []
        self.hang = None                  # an Event: sign_in() waits for it
        self.late = 0.0                   # Telegram takes this long to sign in, also when nobody waits for it any more
        self.deaf = None                  # an Event: send_code_request() waits for it, through the first cancellation
        self.sent_to = auth.SentCodeTypeApp(5)
        self.seen: list = []

    def signed(self, error=None):
        if error:
            raise error
        self.authorized = self.cached = True
        return self.user()

    def user(self):
        return User(id=self.tg_id, first_name="Оля", last_name="К")

    async def __call__(self, request):
        if type(request).__name__ == "ImportLoginTokenRequest":
            assert (self.dc, request.token) == (4, b"moved")
            if self.scan_error:
                raise self.scan_error
            self.authorized = True
            return auth.LoginTokenSuccess(auth.Authorization(self.user()))
        assert type(request).__name__ == "GetPasswordRequest"
        return SimpleNamespace(hint=HINT)

    async def connect(self):
        if self.connect_error:
            raise self.connect_error
        self.connected = True
        self.events.append("connect")

    async def disconnect(self):
        self.connected = False
        self.events.append("disconnect")

    def is_connected(self):
        return self.connected

    async def is_user_authorized(self):
        if self.cached is None:
            self.cached = self.authorized
        return self.cached

    async def _switch_dc(self, dc):
        self.dc = dc

    async def get_me(self):
        assert self.connected, "a request needs a connection"
        return self.user() if self.authorized else None

    async def log_out(self):
        assert self.connected, "log_out needs a connection"
        if self.out_hang:
            await self.out_hang.wait()
        self.events.append("log_out")
        return True

    async def qr_login(self):
        qr = FakeQR(self)
        await qr.recreate()
        return qr

    async def send_code_request(self, phone):
        self.codes += 1
        self.seen.append(phone)
        await self.is_user_authorized()   # as Telethon does when the number lives in another data centre
        if self.deaf:
            with contextlib.suppress(asyncio.CancelledError):   # as helpers._cancel() of Telethon does
                await self.deaf.wait()
            await self.deaf.wait()
        if self.phone_errors:
            raise self.phone_errors.pop(0)
        return auth.SentCode(self.sent_to, "hash")

    async def sign_in(self, phone=None, code=None, *, password=None):
        self.sign_ins += 1
        self.seen.append(code or password)
        if self.hang:
            await self.hang.wait()
        if self.late:
            asyncio.get_running_loop().call_later(self.late, setattr, self, "authorized", True)
            await asyncio.sleep(self.late)
        return self.signed(self.code_errors.pop(0) if self.code_errors else None)

    @property
    def outs(self):
        return self.events.count("log_out")


class Bench:
    """The service with one stand-in client per login."""

    def __init__(self, pool, limits=FAST, token=TOKEN, pub=None):
        self.clients: list[FakeClient] = []
        self.next: list[FakeClient] = []
        self.app = connector.build_app(self._factory, pool, pub or KEYS / "master.pub", token=token, limits=limits)

    def _factory(self):
        c = self.next.pop(0) if self.next else FakeClient()
        self.clients.append(c)
        return c

    async def __aenter__(self):
        self.http = TestClient(TestServer(self.app))
        await self.http.start_server()
        return self

    async def __aexit__(self, *_):
        await self.http.close()

    async def ask(self, path, token=TOKEN, **body):
        r = await self.http.post(path, json=body, headers={"X-Connector-Token": token} if token is not None else {})
        return r.status, await r.json()

    async def start(self, client=None, account=None):
        self.next = [client or FakeClient()]
        status, body = await self.ask("/start", user_id=1, account_id=account)
        assert status == 200, (status, body)
        return self.clients[-1] if self.clients else None, body

    async def until(self, login_id, state, error=None):
        for _ in range(250):
            _, s = await self.ask("/state", id=login_id)
            if s["state"] == state and (error is None or s["error"] == error):
                return s
            await asyncio.sleep(0.02)
        raise AssertionError(f"still {s}, expected {state} {error}")


async def eventually(check) -> None:
    for _ in range(250):
        if check():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("did not happen")


def wrong(cls):
    return cls(request=None)


async def last(pool):
    return await pool.fetchrow("SELECT * FROM core.logins ORDER BY id DESC LIMIT 1")


async def count(pool) -> int:
    return await pool.fetchval("SELECT count(*) FROM core.logins")


async def by_qr(b: Bench, pool) -> None:
    c, s = await b.start(FakeClient(tg_id=601, qr_ttl=0.05))
    assert set(s) == {"id", "state", "qr", "hint", "error"} and len(s["id"]) == 32
    assert s["state"] == "qr" and s["qr"].startswith("data:image/svg+xml") and not s["error"]
    assert "tg://" not in str(s)
    await eventually(lambda: c.exports > 1)
    _, again = await b.ask("/state", id=s["id"])
    assert again["state"] == "qr" and again["qr"].startswith("data:image/svg+xml") and again["qr"] != s["qr"]
    assert "id" not in again
    c.scanned.set()
    saving = await b.until(s["id"], "saving")
    assert not saving["qr"]
    await eventually(lambda: "disconnect" in c.events)
    for _ in range(100):
        row = await last(pool)
        if row and row["tg_id"] == 601:
            break
        await asyncio.sleep(0.02)
    assert (row["user_id"], row["account_id"], row["name"], row["status"]) == (1, None, "Оля К", "new")
    assert crypto.unseal(row["sealed"], KEYS / "master.key").decode() == c.session.save()
    assert not c.connected, "one auth key, one connection: the collector is next"
    # what the collector makes of it: it must take the text exactly as it is
    assert await logins.accept(pool, KEYS) == [1]   # nobody has signed in here yet
    await b.until(s["id"], "done")
    assert c.outs == 0 and not c.connected
    assert (await b.ask("/cancel", id=s["id"])) == (200, {"ok": True})
    assert (await b.ask("/state", id=s["id"]))[1]["state"] == "done"

    # the code was accepted between two QR codes
    for tg_id, gap in ((602, auth.LoginTokenSuccess(auth.Authorization(User(id=602, first_name="Оля")))),
                       (609, auth.LoginTokenMigrateTo(4, b"moved"))):
        c = FakeClient(tg_id=tg_id, qr_ttl=0.05)
        c.gap = gap
        _, s = await b.start(c, account=1)
        await b.until(s["id"], "saving")
        await eventually(lambda: not c.connected)
        await reject(pool, b, s["id"], c, "увійшли іншим акаунтом Telegram")
    # accepted before any code was shown here: that session is ours to end as well
    c = FakeClient(tg_id=613)
    c.gap, c.gap_from = auth.LoginTokenSuccess(auth.Authorization(User(id=613, first_name="Оля"))), 1
    _, s = await b.start(c)
    await reject(pool, b, s["id"], c, "ні")
    c = FakeClient(qr_ttl=0.05)
    c.gap, c.scan_error = auth.LoginTokenMigrateTo(4, b"moved"), wrong(errors.SessionPasswordNeededError)
    _, s = await b.start(c)
    await b.until(s["id"], "password")
    await b.ask("/cancel", id=s["id"])

    # the code was accepted as the person chose the number, and Telethon did not notice the cancellation
    c = FakeClient(tg_id=610)
    c.swallows_cancel = True
    _, s = await b.start(c)
    _, r = await b.ask("/phone", id=s["id"], value=PHONE)
    assert r["state"] == "saving" and c.codes == 0, r
    await reject(pool, b, s["id"], c, "ні")
    # the same, and cancelled while the QR loop is still at it: its session is ended, nothing is stored
    before = await count(pool)
    c = FakeClient(tg_id=614)
    c.swallows_cancel, c.slow_scan = True, asyncio.Event()
    _, s = await b.start(c)
    phone = asyncio.create_task(b.ask("/phone", id=s["id"], value=PHONE))
    await eventually(lambda: b.app["logins"].current.state == "phone")
    cancel = asyncio.create_task(b.ask("/cancel", id=s["id"]))
    await eventually(lambda: b.app["logins"].current.stop_text)
    await asyncio.sleep(0.05)
    c.slow_scan.set()
    assert await cancel == (200, {"ok": True}) and (await phone)[1]["state"] == "failed"
    assert c.outs == 1 and not c.connected and await count(pool) == before, c.events


async def reject(pool, b, login_id, client, why) -> None:
    for _ in range(100):
        if (row := await last(pool)) and row["status"] == "new" and row["tg_id"] == client.tg_id:
            break
        await asyncio.sleep(0.02)
    else:
        raise AssertionError("no row")
    await pool.execute("UPDATE core.logins SET status = 'rejected', error = $2, sealed = NULL WHERE id = $1", row["id"], why)
    await b.until(login_id, "failed", why)
    await eventually(lambda: client.outs and not client.connected)
    await b.ask("/cancel", id=login_id)
    await asyncio.sleep(0.1)
    assert client.outs == 1 and client.events[-3:] == ["connect", "log_out", "disconnect"], client.events


async def two_factor(b: Bench, pool) -> None:
    c = FakeClient(tg_id=603)
    c.scan_error = wrong(errors.SessionPasswordNeededError)
    c.code_errors = [wrong(errors.PasswordHashInvalidError)]
    c, s = await b.start(c)
    c.scanned.set()
    s = {**s, **await b.until(s["id"], "password")}
    assert s["hint"] == HINT and not s["qr"]
    _, r = await b.ask("/password", id=s["id"], value=PASSWORD)
    assert (r["state"], r["error"], r["hint"]) == ("password", "пароль не підійшов", HINT)
    _, r = await b.ask("/password", id=s["id"], value=PASSWORD)
    assert (r["state"], r["error"], r["hint"]) == ("saving", "", "")
    assert c.seen == [PASSWORD, PASSWORD]   # as typed, spaces included
    await reject(pool, b, s["id"], c, "цей акаунт уже підключений іншим користувачем")

    c = FakeClient()
    c.scan_error = wrong(errors.SessionPasswordNeededError)
    c.code_errors = [wrong(errors.PasswordHashInvalidError) for _ in range(9)]
    c, s = await b.start(c)
    c.scanned.set()
    await b.until(s["id"], "password")
    states = [(await b.ask("/password", id=s["id"], value=PASSWORD))[1]["state"] for _ in range(6)]
    assert states == ["password"] * 4 + ["failed"] * 2
    assert c.sign_ins == 5 and c.outs == 0 and not c.connected


async def pasted(b: Bench) -> None:
    """A number copied from elsewhere brings marks nobody sees: of the direction of the text, a dash that does not break."""
    for value in ("\u202d+380 50 111 22 33\u202c", "\u2068+380 50 111 22 33\u2069", "+380 50 111\u201122\u201133", "+380.50.111.22.33"):
        c, s = await b.start(FakeClient())
        _, r = await b.ask("/phone", id=s["id"], value=value)
        assert (r["state"], r["error"], c.seen) == ("code", "", [PHONE[1:]]), ascii(value)
        await b.ask("/cancel", id=s["id"])
    # an extension or a second number is not more digits of the first one: refused before Telegram is asked for a code
    c, s = await b.start(FakeClient())
    for rest in (",5", " #5", "; 5", " / 5", ": 5", " | 5", "*5", ", +380671112233", "\u202c, 5"):
        _, r = await b.ask("/phone", id=s["id"], value=PHONE + rest)
        assert r["state"] == "phone" and r["error"] and not c.seen, ascii(rest)
    await b.ask("/cancel", id=s["id"])


async def by_phone(b: Bench, pool) -> None:
    before = await count(pool)
    c = FakeClient(tg_id=604, qr_ttl=0.05)
    c.phone_errors = [wrong(errors.PhoneNumberInvalidError)]
    c.code_errors = [wrong(errors.PhoneCodeInvalidError)]
    c, s = await b.start(c)
    # steps of another state: the state as it is, with an error, and the flow goes on
    for path in ("/code", "/password"):
        status, r = await b.ask(path, id=s["id"], value=CODE)
        assert status == 200 and r["state"] == "qr" and r["error"] and r["qr"]
    assert not (await b.ask("/state", id=s["id"]))[1]["error"] and c.sign_ins == 0
    _, r = await b.ask("/phone", id=s["id"], value="не номер")
    assert r["state"] == "phone" and r["error"] and not r["qr"] and c.codes == 0
    _, r = await b.ask("/phone", id=s["id"], value=f"{PHONE} дод. 5")   # not a number with a digit more
    assert r["state"] == "phone" and r["error"] and not c.seen
    exports = c.exports
    _, r = await b.ask("/phone", id=s["id"], value=PHONE)
    assert r["state"] == "phone" and r["error"]
    _, r = await b.ask("/phone", id=s["id"], value=PHONE)
    assert (r["state"], r["error"]) == ("code", "")
    await asyncio.sleep(0.15)
    assert c.exports == exports, "the QR loop must stop"
    _, r = await b.ask("/phone", id=s["id"], value=PHONE)
    assert r["state"] == "code" and r["error"] and c.codes == 2
    _, r = await b.ask("/code", id=s["id"], value=CODE)
    assert (r["state"], r["error"]) == ("code", "код не підійшов")
    _, r = await b.ask("/code", id=s["id"], value=f" {CODE[:2]} {CODE[2:]} ")
    assert (r["state"], r["error"]) == ("saving", "") and c.seen[-1] == CODE
    assert await count(pool) == before + 1
    login = b.app["logins"].current
    kept = str({k: v for k, v in vars(login).items() if k != "client"})
    assert CODE not in kept and PHONE[1:] not in kept
    await reject(pool, b, s["id"], c, "сесія пошкоджена, спробуй ще раз")

    c = FakeClient()
    c.code_errors = [wrong(errors.PhoneCodeExpiredError)]
    c, s = await b.start(c)
    await b.ask("/phone", id=s["id"], value=PHONE)
    _, r = await b.ask("/code", id=s["id"], value=CODE)
    assert r["state"] == "failed" and "почни вхід знову" in r["error"] and not c.connected

    # a password after the code
    c = FakeClient(tg_id=605)
    c.code_errors = [wrong(errors.SessionPasswordNeededError)]
    c, s = await b.start(c)
    await b.ask("/phone", id=s["id"], value=PHONE)
    _, r = await b.ask("/code", id=s["id"], value=CODE)
    assert (r["state"], r["hint"]) == ("password", HINT)
    _, r = await b.ask("/password", id=s["id"], value=PASSWORD)
    assert r["state"] == "saving"
    await reject(pool, b, s["id"], c, "відмова")


async def refusals(b: Bench, pool) -> None:
    before = await count(pool)
    c = FakeClient()
    c.phone_errors = [errors.FloodWaitError(request=None, capture=3600)]
    c, s = await b.start(c)
    _, r = await b.ask("/phone", id=s["id"], value=PHONE)
    assert (r["state"], r["error"]) == ("failed", "Telegram просить зачекати 60 хв")
    _, r = await b.ask("/phone", id=s["id"], value=PHONE)
    await asyncio.sleep(0.1)
    assert r["state"] == "failed" and c.codes == 1 and c.exports == 1 and c.outs == 0 and not c.connected
    # while the QR code is being renewed, and at the very start
    c, s = await b.start(FakeClient(qr_ttl=0.05))
    c.export_error = errors.FloodWaitError(request=None, capture=61)
    await b.until(s["id"], "failed", "Telegram просить зачекати 2 хв")
    exports = c.exports
    await asyncio.sleep(0.15)
    assert c.exports == exports
    c = FakeClient()
    c.connect_error = ConnectionError(f"proxy {PHONE}")
    _, s = await b.start(c)
    assert s["state"] == "failed" and PHONE not in s["error"]
    # an unknown error, with secrets in its text
    c = FakeClient()
    c.code_errors = [ValueError(f"{PHONE} {CODE} {PASSWORD} {c.session.save()} tg://login?token=x")]
    c, s = await b.start(c)
    await b.ask("/phone", id=s["id"], value=PHONE)
    _, r = await b.ask("/code", id=s["id"], value=CODE)
    assert (r["state"], r["error"]) == ("failed", "вхід не вдався, спробуй ще раз")
    # Telegram accepted the sign-in, and only then something broke: the session must not stay behind
    c = FakeClient()
    c.code_errors = [ConnectionError("lost")]
    c, s = await b.start(c)
    await b.ask("/phone", id=s["id"], value=PHONE)
    c.authorized = True
    _, r = await b.ask("/code", id=s["id"], value=CODE)
    assert r["state"] == "failed" and c.outs == 1 and not c.connected
    assert await count(pool) == before


async def stopping(b: Bench, pool) -> None:
    before = await count(pool)
    c, s = await b.start()
    status, r = await b.ask("/start", user_id=1, account_id=None)
    assert status == 409 and r["error"] and len(b.clients) == b.clients.index(c) + 1
    assert await b.ask("/cancel", id=s["id"]) == (200, {"ok": True})
    assert (await b.ask("/state", id=s["id"]))[1]["state"] == "failed"
    assert c.outs == 0 and c.events[-1] == "disconnect" and not c.connected
    # cancelled while a step waits for Telegram; it may have signed in already
    for authorized in (False, True):
        c, s = await b.start()
        c.hang = asyncio.Event()
        await b.ask("/phone", id=s["id"], value=PHONE)
        step = asyncio.create_task(b.ask("/code", id=s["id"], value=CODE))
        await eventually(lambda: c.sign_ins == 1)
        _, r = await b.ask("/code", id=s["id"], value=CODE)
        assert r["state"] == "code" and r["error"] and c.sign_ins == 1, "one step at a time"
        c.authorized = authorized
        await asyncio.gather(*(b.ask("/cancel", id=s["id"]) for _ in range(3)))
        assert (await step)[1]["state"] == "failed"
        assert c.outs == authorized and not c.connected
    # the connection is lost while the code is on its way: only Telegram knows, so one more connection to ask
    for error in (None, ConnectionError(PHONE)):
        c, s = await b.start()
        c.hang = asyncio.Event()
        await b.ask("/phone", id=s["id"], value=PHONE)
        step = asyncio.create_task(b.ask("/code", id=s["id"], value=CODE))
        await eventually(lambda: c.sign_ins == 1)
        c.authorized, c.connected, c.connect_error = True, False, error
        await b.ask("/cancel", id=s["id"])
        await step
        assert c.outs == (error is None) and not c.connected
        assert ("unknown whether Telegram signed in" in LOGS.getvalue()) == (error is not None)
    assert await count(pool) == before

    # signed in, but the row is not stored yet: the database keeps the connection waiting
    c, s = await b.start()
    logins_ = b.app["logins"]
    held = [await logins_.pool.acquire() for _ in range(2)]
    c.scanned.set()
    await b.until(s["id"], "saving")
    await eventually(lambda: not c.connected)
    cancel = asyncio.create_task(b.ask("/cancel", id=s["id"]))
    await eventually(lambda: logins_.current.stop_text)
    for con in held:
        await logins_.pool.release(con)
    assert await cancel == (200, {"ok": True})
    assert c.outs == 1 and not c.connected and await count(pool) == before
    assert (await b.ask("/state", id=s["id"]))[1]["state"] == "failed"

    # stored: its fate is the collector's. Cancel frees the service and leaves the session alone
    c, s = await b.start(FakeClient(tg_id=606))
    c.scanned.set()
    await b.until(s["id"], "saving")
    await b.ask("/cancel", id=s["id"])
    assert await count(pool) == before + 1 and c.outs == 0
    other, s2 = await b.start()
    assert (await b.ask("/state", id=s["id"]))[0] == 404
    # and a refusal still ends that session, though nobody looks at that login any more
    await pool.execute("UPDATE core.logins SET status = 'rejected', error = 'ні' WHERE tg_id = 606")
    await eventually(lambda: c.outs)
    assert (await b.ask("/state", id=s2["id"]))[1]["state"] == "qr"
    await b.ask("/cancel", id=s2["id"])


async def unanswered(con_pool, pool) -> None:
    """Given up while Telegram still works on the code or the password: what it signs in must not stay behind."""
    before = await count(pool)

    async def at_work(b, c, step):
        if step == "password":
            c.code_errors = [wrong(errors.SessionPasswordNeededError)]
        _, s = await b.start(c)
        await b.ask("/phone", id=s["id"], value=PHONE)
        if step == "password":
            await b.ask("/code", id=s["id"], value=CODE)
        c.late, sign_ins = 0.3, c.sign_ins
        task = asyncio.create_task(b.ask(f"/{step}", id=s["id"], value=CODE))
        await eventually(lambda: c.sign_ins > sign_ins)
        return s, task

    limits = dataclasses.replace(FAST, answer=1)
    for step in ("code", "password"):
        async with Bench(con_pool, limits) as b:
            c = FakeClient()
            s, task = await at_work(b, c, step)
            await b.ask("/cancel", id=s["id"])
            assert (await task)[1]["error"] == "вхід скасовано"
            assert c.outs == 1 and not c.connected, (step, c.events)
    async with Bench(con_pool, limits) as b:   # the service stops
        c = FakeClient()
        _, task = await at_work(b, c, "code")
        await b.app["logins"].close()
        await task
        assert c.outs == 1 and not c.connected, c.events
    # Telegram does not answer at all: the sign-in is over soon all the same, and what is not known is said
    said = "a session may be left: given up before Telegram answered"
    async with Bench(con_pool) as b:
        c = FakeClient()
        s, task = await at_work(b, c, "code")
        times = LOGS.getvalue().count(said)
        await asyncio.wait_for(b.ask("/cancel", id=s["id"]), 1)
        await task
        assert c.outs == 0 and not c.connected and LOGS.getvalue().count(said) == times + 1
    assert await count(pool) == before


async def deaf(con_pool) -> None:
    """Telethon swallowed the cancellation and goes on waiting for a silent data centre: the next login must not wait."""
    async with Bench(con_pool, dataclasses.replace(FAST, leave=0.2)) as b:
        for in_qr in (False, True):
            c = FakeClient()
            if in_qr:
                c.swallows_cancel, c.slow_scan = True, asyncio.Event()
            else:
                c.deaf = asyncio.Event()
            _, s = await b.start(c)
            step = asyncio.create_task(b.ask("/phone", id=s["id"], value=PHONE))
            await eventually(lambda: b.app["logins"].current.state == "phone" and (in_qr or c.codes))
            await asyncio.wait_for(b.ask("/cancel", id=s["id"]), 3)
            assert (await step)[1]["state"] == "failed" and not c.connected
            await b.start()
            await b.ask("/cancel", id=b.app["logins"].current.id)


async def not_cut_short(con_pool, pool) -> None:
    """The cancellation is repeated only while Telegram is silent, never while a session is being saved or ended."""
    async with Bench(con_pool, dataclasses.replace(FAST, leave=0.2)) as b:
        before = await count(pool)
        async with pool.acquire() as con, con.transaction():
            await con.execute("LOCK TABLE core.logins IN EXCLUSIVE MODE")   # the row waits to be stored
            c, s = await b.start(FakeClient(tg_id=617))
            c.scanned.set()
            await eventually(lambda: b.app["logins"].current.handed_over)
            cancel = asyncio.create_task(b.ask("/cancel", id=s["id"]))
            await asyncio.sleep(0.6)
            assert not cancel.done()
        await cancel
        assert await count(pool) == before + 1 and c.outs == 0
        await pool.execute("UPDATE core.logins SET status = 'done', sealed = NULL WHERE tg_id = 617")
        await b.until(s["id"], "done")
    async with Bench(con_pool, dataclasses.replace(FAST, leave=1)) as b:
        c = FakeClient()
        c.deaf, c.out_hang, c.phone_errors = asyncio.Event(), asyncio.Event(), [ConnectionError("lost")]
        _, s = await b.start(c)
        step = asyncio.create_task(b.ask("/phone", id=s["id"], value=PHONE))
        await eventually(lambda: c.codes)
        c.authorized, loop = True, asyncio.get_running_loop()
        loop.call_later(0.6, c.deaf.set)       # the step ends by itself after all and logs out,
        loop.call_later(1.3, c.out_hang.set)   # which is still under way when the wait for it runs out
        await b.ask("/cancel", id=s["id"])
        await step
        assert c.outs == 1 and not c.connected, c.events


async def slow_step(con_pool) -> None:
    """Telegram has not answered in time: the empty field must not look as if nothing had been typed."""
    async with Bench(con_pool, dataclasses.replace(FAST, step=0.1)) as b:
        c, s = await b.start(FakeClient(tg_id=616))
        await b.ask("/phone", id=s["id"], value=PHONE)
        c.hang = asyncio.Event()
        _, r = await b.ask("/code", id=s["id"], value=CODE)
        assert r["state"] == "code" and "Telegram ще не відповів" in r["error"], r
        assert not (await b.ask("/state", id=s["id"]))[1]["error"]
        c.code_errors = [wrong(errors.PhoneCodeInvalidError)]
        c.hang.set()
        await b.until(s["id"], "code", "код не підійшов")
        # signed in, only the disconnection is slow: Telegram did answer
        leave, c.disconnect = c.disconnect, asyncio.Event().wait
        _, r = await b.ask("/code", id=s["id"], value=CODE)
        assert (r["state"], r["error"]) == ("saving", ""), r
        c.disconnect = leave
        await b.until(s["id"], "failed")
        # over, only the way out is slow: the page asks no more after this answer, so it has to say why
        c, s = await b.start()
        await b.ask("/phone", id=s["id"], value=PHONE)
        c.code_errors, out = [wrong(errors.PhoneCodeExpiredError)], asyncio.Event()
        c.disconnect = out.wait
        for _ in range(2):   # the second one comes when no step is possible any more
            _, r = await b.ask("/code", id=s["id"], value=CODE)
            assert (r["state"], r["error"]) == ("failed", "код застарів, почни вхід знову"), r
        out.set()


async def code_elsewhere(b: Bench) -> None:
    """A code that this page cannot take: by e-mail, or in words. Any other is digits, wherever it comes."""
    for sent_to in (auth.SentCodeTypeEmailCode("a***@example.com", 6), auth.SentCodeTypeSetUpEmailRequired(),
                    auth.SentCodeTypeSmsPhrase(), auth.SentCodeTypeSmsWord()):
        c = FakeClient()
        c.sent_to = sent_to
        _, s = await b.start(c)
        _, r = await b.ask("/phone", id=s["id"], value=PHONE)
        assert r["state"] == "failed" and "QR" in r["error"], (sent_to, r)
        await eventually(lambda: not c.connected)
        assert c.outs == 0
    for sent_to in (auth.SentCodeTypeSms(5), auth.SentCodeTypeMissedCall("+380", 4), auth.SentCodeTypeFragmentSms("https://x", 5)):
        c = FakeClient()
        c.sent_to = sent_to
        _, s = await b.start(c)
        _, r = await b.ask("/phone", id=s["id"], value=PHONE)
        assert (r["state"], r["error"]) == ("code", ""), (sent_to, r)
        await b.ask("/cancel", id=s["id"])


async def how_long(con_pool) -> None:
    """Told to wait: how long."""
    for total, said in ((600, "за 10 хв"), (400, "за 7 хв"), (30, "за 1 хв")):
        async with Bench(con_pool, dataclasses.replace(FAST, total=total)) as b:
            await b.start()
            status, r = await b.ask("/start", user_id=1)
            assert status == 409 and r["error"].endswith(said), r
    for seconds, said in ((61, "2 хв"), (3600, "60 хв"), (7200, "120 хв"), (7201, "3 год"), (84000, "24 год")):
        error = errors.FloodWaitError(request=None, capture=seconds)
        assert connector.reason(error) == f"Telegram просить зачекати {said}", seconds


async def out_of_time(con_pool, pool) -> None:
    before = await count(pool)
    async with Bench(con_pool, connector.Limits(total=0.3, poll=0.02, silent=0.1, step=5, leave=2, qr_min=0.02)) as b:
        c, s = await b.start()
        r = await b.until(s["id"], "failed")
        assert "час" in r["error"] and c.outs == 0
        await eventually(lambda: not c.connected)
        assert await count(pool) == before
        # no collector: the session stays, the person is told, and the next login is not held up for ever
        c, s = await b.start(FakeClient(tg_id=607))
        c.scanned.set()
        await b.until(s["id"], "saving", "збирач не відповідає, акаунт з'явиться, коли він запуститься")
        await asyncio.sleep(0.4)
        assert (await b.ask("/state", id=s["id"]))[1]["state"] == "saving" and c.outs == 0
        await pool.execute("UPDATE core.logins SET status = 'done', sealed = NULL WHERE tg_id = 607")
        r = await b.until(s["id"], "done")
        assert not r["error"]
        c, s = await b.start(FakeClient(tg_id=608))
        c.scanned.set()
        await b.until(s["id"], "saving")
        await asyncio.sleep(0.4)
        _, s = await b.start()


async def abandoned(con_pool, pool) -> None:
    """The answer to /start never reached the panel: nobody knows the id, so the login goes by itself."""
    limits = dict(total=30, poll=0.02, silent=30, step=5, leave=2, qr_min=0.02)
    async with Bench(con_pool, connector.Limits(first=0.3, **limits)) as b:
        for authorized in (False, True):
            c, s = await b.start()
            c.authorized = authorized
            assert (await b.ask("/start", user_id=1))[0] == 409
            assert (await b.ask("/state", id="чужий"))[0] == 404   # not a sign of life
            await eventually(lambda: b.app["logins"].current.finished and not c.connected)
            assert c.outs == authorized
        # one request is enough: later the page may be asleep for long
        for path, body in (("/state", {}), ("/phone", {"value": PHONE})):
            c, s = await b.start()
            assert (await b.ask(path, id=s["id"], **body))[0] == 200
            await asyncio.sleep(0.5)
            assert not b.app["logins"].current.finished
            await b.ask("/cancel", id=s["id"])
        # scanned and stored, though the page is gone: the session is the collector's, the next login may start
        c, s = await b.start(FakeClient(tg_id=615))
        c.scanned.set()
        await eventually(lambda: b.app["logins"].current.released)
        assert c.outs == 0
        await b.start()
    # the panel hung up before the answer. The test server cancels the handler then, the real one lets it finish
    for dropped in (True, False):
        async with Bench(con_pool, connector.Limits(first=0.1, **limits | {"step": 0.3})) as b:
            c, logins_ = FakeClient(), b.app["logins"]
            c.connect, b.next = asyncio.Event().wait, [c]   # Telegram is slow
            request = asyncio.create_task(b.ask("/start", user_id=1) if dropped else logins_.start(1, None))
            await eventually(lambda: b.clients)
            if dropped:
                request.cancel()
            else:
                await asyncio.sleep(0.2)
                assert not logins_.current.finished   # counted from the end of /start
            await eventually(lambda: logins_.current.finished)
            await b.start()


class BrokenInsert:
    """The pool, but the INSERT ends with the given error; sent=True: after the server has stored the row."""

    def __init__(self, pool, error, sent=False):
        self.pool, self.error, self.sent = pool, error, sent

    def __getattr__(self, name):
        return getattr(self.pool, name)

    async def acquire(self, **kw):
        con = await self.pool.acquire(**kw)
        outer = self

        class Con:
            async def fetchval(self, q, *a, **k):
                if outer.sent:
                    await con.fetchval(q, *a, **k)
                raise outer.error
        self.real = con
        return Con()

    async def release(self, _con):
        await self.pool.release(self.real)


async def storing(con_pool, pool) -> None:
    before = await count(pool)
    for error, sent, outs in ((asyncpg.ForeignKeyViolationError(PHONE), False, 1), (asyncpg.QueryCanceledError("x"), False, 1),
                              (asyncpg.ConnectionDoesNotExistError("x"), True, 0), (TimeoutError(), True, 0),
                              (asyncpg.AdminShutdownError("x"), True, 0)):
        async with Bench(BrokenInsert(con_pool, error, sent)) as b:
            c, s = await b.start(FakeClient(tg_id=700))
            c.scanned.set()
            await b.until(s["id"], "failed")
            await asyncio.sleep(0.05)
            assert c.outs == outs and not c.connected, (error, c.events)
    assert await count(pool) == before + 3
    async with Bench(con_pool, pub=KEYS / "nothing.pub") as b:   # found before anything is asked of the person
        _, s = await b.start()
        assert s["state"] == "failed" and "ключа" in s["error"] and not b.clients
    down = await asyncpg.create_pool(as_connector().replace(PW, "wrong"), min_size=0, max_size=1)
    async with Bench(down) as b:
        _, s = await b.start()
        assert s["state"] == "failed" and "база" in s["error"] and not b.clients
    await down.close()


async def door(b: Bench, con_pool) -> None:
    for path in ("/start", "/state", "/phone", "/code", "/password", "/cancel", "/nothing"):
        for token in (None, "", "wrong", "ключ", TOKEN + "x"):
            r = await b.http.post(path, json={"user_id": 1}, headers={} if token is None else {"X-Connector-Token": token})
            assert r.status == 401, (path, token, r.status)
        if path not in ("/start", "/nothing"):
            for login_id in ("чужий", None, 5, ["x"]):
                assert (await b.ask(path, id=login_id, value="1"))[0] == 404, path
    c, s = await b.start()
    assert (await b.ask("/state", id=s["id"] + "x"))[0] == 404
    for value in (None, 5, "", "x" * 300, ["1"], {"a": 1}):
        assert (await b.ask("/phone", id=s["id"], value=value))[0] == 400, value
    for body in ({}, {"user_id": "1"}, {"user_id": True}, {"user_id": 0}, {"user_id": 2 ** 40}, {"user_id": 1, "account_id": "1"}):
        assert (await b.ask("/start", **body))[0] == 400, body
    headers = {"X-Connector-Token": TOKEN}
    for raw in (b"", b"[]", b"{", b"\xff", b"1", b"[" * 4000, f'{{"value": "{PASSWORD}'.encode()):
        r = await b.http.post("/password", data=raw, headers=headers)
        assert r.status == 400 and PASSWORD not in await r.text(), raw
    assert (await b.http.post("/password", data=b"x" * 10000, headers=headers)).status == 413
    assert (await b.http.get("/state", headers=headers)).status == 405
    assert (await b.ask("/state", id=s["id"]))[1]["state"] == "qr"
    await b.ask("/cancel", id=s["id"])
    async with Bench(con_pool, token="") as closed:   # not configured: nobody, not everybody
        for token in ("", "x", None):
            assert (await closed.ask("/start", token, user_id=1))[0] == 401


async def shutdown(con_pool, pool) -> None:
    async with Bench(con_pool) as b:
        c, _ = await b.start()
        c.authorized = True   # accepted by the phone at this very moment
    assert c.outs == 1 and not c.connected
    # sessions being ended when the service stops: of a login already failed, and of an earlier one just refused
    async with Bench(con_pool) as b:
        old, s = await b.start(FakeClient(tg_id=611))
        old.scanned.set()
        await b.until(s["id"], "saving")
        await b.ask("/cancel", id=s["id"])
        c, s = await b.start()
        c.scan_error, c.authorized = ValueError("x"), True
        c.out_hang = old.out_hang = asyncio.Event()
        c.scanned.set()
        await b.until(s["id"], "failed")
        await pool.execute("UPDATE core.logins SET status = 'rejected' WHERE tg_id = 611")
        await eventually(lambda: old.events[-1] == "connect")
        asyncio.get_running_loop().call_later(0.2, c.out_hang.set)
        await b.app["logins"].close()
        assert (c.outs, old.outs) == (1, 1)
    # the time to stop runs out: what is left behind is said
    async with Bench(con_pool) as b:
        c, s = await b.start()
        c.authorized, c.out_hang = True, asyncio.Event()
        cancel = asyncio.create_task(b.ask("/cancel", id=s["id"]))
        await eventually(lambda: b.app["logins"]._leaving)
        task, = b.app["logins"]._leaving
        assert "unknown whether a session is left" not in LOGS.getvalue()
        task.cancel()
        await cancel
        assert task.cancelled() and "unknown whether a session is left" in LOGS.getvalue() and not c.connected
        assert not b.app["logins"]._leaving
    # one that only waits for the collector does not hold the service
    async with Bench(con_pool) as b:
        c, s = await b.start(FakeClient(tg_id=612))
        c.scanned.set()
        await b.until(s["id"], "saving")
        await asyncio.wait_for(b.app["logins"].close(), 2)
        assert c.outs == 0


def as_connector() -> str:
    u = urlsplit(OWNER)
    return urlunsplit((u.scheme, f"connector_app:{PW}@{u.hostname}" + (f":{u.port}" if u.port else ""), u.path, u.query, ""))


async def main() -> None:
    crypto.generate_keypair(KEYS)
    handler = logging.StreamHandler(LOGS)
    handler.setFormatter(logging.Formatter("%(name)s %(levelname)s %(message)s"))
    logging.getLogger().addHandler(handler)
    for name in ("", "telethon", "reader", "aiohttp", "asyncpg", "asyncio"):
        logging.getLogger(name).setLevel(logging.DEBUG)
    pool = await common.connect_db()
    con_pool = await asyncpg.create_pool(as_connector(), min_size=0, max_size=2)
    async with Bench(con_pool) as b:
        await door(b, con_pool)
        await by_qr(b, pool)
        await two_factor(b, pool)
        await by_phone(b, pool)
        await pasted(b)
        await refusals(b, pool)
        await stopping(b, pool)
        await code_elsewhere(b)
    await unanswered(con_pool, pool)
    await deaf(con_pool)
    await not_cut_short(con_pool, pool)
    await slow_step(con_pool)
    await how_long(con_pool)
    await out_of_time(con_pool, pool)
    await abandoned(con_pool, pool)
    await storing(con_pool, pool)
    await shutdown(con_pool, pool)
    text = LOGS.getvalue()
    assert "reader.connector" in text, "nothing was captured"
    for secret in (PHONE[1:], CODE, PASSWORD, HINT, "tg://login", "qrSecret", "data:image", TOKEN, *sessions_made):
        assert secret not in text, f"in the logs: {secret[:12]}"
    # nor in the database, sealed session aside
    rows = str([tuple(r) for r in await pool.fetch("SELECT id, name, error, status FROM core.logins")])
    assert not any(x in rows for x in (PHONE[1:], CODE, PASSWORD))
    connector.quiet_libraries()
    assert not logging.getLogger("telethon.network.mtprotosender").isEnabledFor(logging.ERROR)
    await con_pool.close()
    await pool.close()
    print("connector checks passed")


if __name__ == "__main__":
    # a wait without an end fails here and shows its place: leaving a Bench waits for the same task that hangs
    sys.exit(asyncio.run(asyncio.wait_for(main(), 120)))
