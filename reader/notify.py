# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Urgent alerts to the owner by the bot (Bot API, to OWNER_ID only). What agents ask him to confirm: questions.py, in the same process.

Runs in its own container with the bot token, without the Telegram session and without an API key.
Rules (no model, plain checks on the archive):
  - any message from a person marked "alert" in the directory, in a 1:1 chat with them or mentioning the owner;
  - a message that mentions the owner (or replies to him) with an urgent word;
  - an urgent word in a chat of the owner's team (URGENT_CHATS, chat ids), not by the owner.
Settings of the panel (settings.py) give the delay, the quiet hours and the urgent words.
A message waits first (10 minutes, then the collector's next pass over the chats, which brings the owner's answer): if
he wrote in that chat after it, he has seen it and no alert goes.
Quiet hours (of TZ_NAME): nothing is sent, the still unanswered ones go out together after.
Also delivers the problems of the collector (stale heartbeat, what common.raise_alert left): nobody else does.
Every account is looked at on its own; with several of them an alert names its account. A message of a supergroup that
two accounts of the user read is one alert, and what he wrote from either account counts as his answer.
"""
import asyncio
import html
import logging
import math
import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import asyncpg

from . import accounts, ahead, journal, questions, settings
from .common import alert_key, get_state, sent_key, set_state
from .config import SERVICE_CHATS, Config, cfg
from .digest import DAY_TIME, alert, defang, msg_link, send
from .lang import tr

log = logging.getLogger("notify")
URGENT_CHATS = [int(x) for x in os.environ.get("URGENT_CHATS", "").split(",") if x.strip()]
LOOKBACK_H = 16          # hours, at least: lookback()
TEXT_CAP = 300
SUPERGROUP = -1000000000000   # ids from here down: supergroups and channels, where msg_id is the same for every member
LONG_AGO = datetime.min.replace(tzinfo=timezone.utc)
STEADY = timedelta(minutes=10)   # a collector process that has worked this long is well again (supervisor.STABLE_SEC)

CANDIDATES = """
WITH alerting AS (SELECT person_id, name FROM v_directory WHERE alert AND person_id IS NOT NULL)
SELECT m.chat_id, m.msg_id, m.date, m.topic_id, m.sender_id, m.sender_name, m.text, m.recognized, m.media, c.title, c.kind,
       CASE
         WHEN a.person_id IS NOT NULL AND (m.chat_id = m.sender_id OR m.mentioned) THEN 'boss'
         WHEN m.mentioned AND u.urgent THEN 'you'
         WHEN m.chat_id = ANY($4) AND u.urgent THEN 'team'
       END AS reason
FROM messages m
JOIN chats c ON c.id = m.chat_id AND c.enabled
LEFT JOIN alerting a ON a.person_id = m.sender_id
-- the words of a voice message count, those of a photo do not: a screenshot or the model's description is not a request
CROSS JOIN LATERAL (SELECT lower(m.text || ' ' || CASE WHEN m.media_kind IN ('voice', 'round') THEN m.recognized ELSE '' END)
                           ~ $3 AS urgent) u
WHERE NOT m.out AND NOT m.deleted
  AND m.date > greatest(now() - make_interval(hours => $1), $5::timestamptz)
  -- the owner's answer is here only after a pass over the chats, at the end of which the collector writes "failing";
  -- one that is late (the collector has stopped) is not waited for
  AND m.date < greatest((SELECT updated_at FROM state WHERE key = 'failing'), now() - make_interval(secs => $7 + 60))
               - make_interval(mins => $2)
  AND NOT m.chat_id = ANY($8)
  AND (m.sender_id = ANY($6)) IS NOT TRUE
  AND NOT EXISTS (SELECT 1 FROM alerts_sent s WHERE s.chat_id = m.chat_id AND s.msg_id = m.msg_id)
  AND NOT EXISTS (SELECT 1 FROM messages o WHERE o.chat_id = m.chat_id AND (o.out OR o.sender_id = ANY($6)) AND o.msg_id > m.msg_id
                  AND o.topic_id IS NOT DISTINCT FROM m.topic_id)
  AND (a.person_id IS NOT NULL AND (m.chat_id = m.sender_id OR m.mentioned)
       OR m.mentioned AND u.urgent
       OR m.chat_id = ANY($4) AND u.urgent)
ORDER BY m.date
LIMIT 20
"""


def quiet(now: datetime, c: Config = cfg) -> bool:
    h = now.hour
    a, b = c.quiet_from, c.quiet_to
    return h >= a or h < b if a > b else a <= h < b


def urgent_re(c: Config = cfg) -> str:
    """The owner's urgent words as one regular expression for Postgres. Each is the start of a word: "горит" is not in
    "алгоритм"."""
    return "|".join((r"(?<!\w)" if re.match(r"\w", w) else "") + re.escape(w.lower()) for w in c.urgent_words)


REASONS = {"boss": tr("management", "керівництво"), "you": tr("urgent, to you", "терміново тобі"),
           "team": tr("urgent, in the team", "терміново в команді")}


def lookback(c: Config) -> int:
    """How many hours back messages are looked at: the whole quiet time, however long, the wait and some to spare."""
    return max(LOOKBACK_H, (c.quiet_to - c.quiet_from) % 24 + math.ceil(c.alert_delay_min / 60) + 2)


def render(rows, title: str = "") -> str:
    tz = ZoneInfo(cfg.tz)
    lines = [tr("🔴 <b>Urgent</b>", "🔴 <b>Терміново</b>") + (f" · {html.escape(defang(title))}" if title else "")]
    for r in rows:
        text = " ".join((r["text"] or r["recognized"] or r["media"] or "").split())
        if len(text) > TEXT_CAP:
            text = text[:TEXT_CAP] + "…"
        link = msg_link(r["chat_id"], r["kind"], r["msg_id"], r["topic_id"])
        where = html.escape(defang(r["title"]) if r["chat_id"] != r.get("sender_id") else tr("in private", "особисто"))
        head = (f"{r['date'].astimezone(tz):%H:%M} <b>{html.escape(defang(r['sender_name'] or '?'))}</b>"
                f" · {where} ({REASONS[r['reason']]})")
        if link:
            head += tr(f' · <a href="{link}">open</a>', f' · <a href="{link}">відкрити</a>')
        lines.append(f"{head}\n{html.escape(defang(text))}")
    return "\n\n".join(lines)


async def deliver(pool: asyncpg.Pool, title: str = "", kinds: tuple[str, ...] = ()) -> None:
    """What the collector left (common.raise_alert), of these kinds or of all."""
    for r in await pool.fetch("SELECT key, value FROM state WHERE key LIKE 'alert:collector%' AND value <> '' "
                              "AND (cardinality($1::text[]) = 0 OR key = ANY($1)) ORDER BY updated_at, key",
                              [alert_key(k) for k in kinds]):
        await alert(pool, r["value"], title, r["key"].removeprefix("alert:collector").lstrip(":") or "login")
        # only the text just delivered: the collector may have left another one meanwhile
        await pool.execute("UPDATE state SET value = '', updated_at = now() WHERE key = $1 AND value = $2",
                           r["key"], r["value"])


async def recovered(pool: asyncpg.Pool, texts: tuple[str, str]) -> None:
    """This trouble is over: when it comes back, it is said at once, not 12 hours after the last time. In whichever
    language that was."""
    await pool.execute("DELETE FROM state WHERE key = ANY($1)", [sent_key(t) for t in texts])


async def check_health(pool: asyncpg.Pool, c: Config, account_id: int, since: datetime, joined: datetime,
                       title: str = "") -> None:
    """What is wrong with the reading of one account. since: watched_since(). joined: when it was enabled, if this
    process saw that: until then its services stood still for a good reason."""
    await deliver(pool, title)
    now = datetime.now(timezone.utc)
    hb, session = await get_state(pool, "heartbeat"), await get_state(pool, "session")
    stands = (f"The chat reader has not been working for over {c.stale_min} min: the archive and the alerts stand still.",
              f"Читач чатів не працює понад {c.stale_min} хв: архів і сповіщення стоять.")
    # when the owner gave it the session it has: after a lost one the process needs a moment to get to work
    given = await pool.fetchval("SELECT updated_at FROM core.sessions WHERE account_id = $1", account_id) or LONG_AGO
    # a lost login is an alert of its own. A process without one looks and writes this again every 15 minutes
    # (collect.run_collector): an older state may be over, and the new process fails before it has logged in
    no_login = session and session["value"] in ("none", "revoked") and now - session["updated_at"] < timedelta(minutes=30)
    # no heartbeat at all: the process has never got to work, and the time goes from when the account appeared
    if now - max(hb["updated_at"] if hb else since, joined, given) > timedelta(minutes=c.stale_min):
        if not no_login:
            await alert(pool, tr(*stands), title)
    # session is set at the start of the process: one that only starts, fails and waits is not well yet
    elif hb and session and hb["updated_at"] - session["updated_at"] > STEADY:
        await recovered(pool, stands)
    ix = await get_state(pool, "indexer:heartbeat")   # only once the indexer has run at least once
    stands = ("The parsing of files (container indexer) has not been working for over 30 min: the search in files gets out of date.",
              "Розбір файлів (контейнер indexer) не працює понад 30 хв: пошук у файлах застаріває.")
    if ix and now - max(ix["updated_at"], joined) > timedelta(minutes=30):
        await alert(pool, tr(*stands), title)
    elif ix:
        await recovered(pool, stands)


async def check_backup(pool: asyncpg.Pool) -> None:
    """One for the whole database: the backup container writes its state where the role "reader" looks, in account 1."""
    now = datetime.now(timezone.utc)
    bk = await get_state(pool, "backup:last")
    up = await get_state(pool, "notify:since")   # a backup that never once succeeded is a failure too
    if (bk and (now - bk["updated_at"]) > timedelta(hours=36)) or \
            (not bk and up and (now - up["updated_at"]) > timedelta(hours=36)):
        await alert(pool, tr("No backup of the database for over 36 h (container backup, docker compose logs backup).",
                             "Резервна копія бази не робилась понад 36 год (контейнер backup, docker compose logs backup)."))


_audit_retry = {"at": 0.0, "wait": 60.0}


LINES = 15   # one short message, however many changes: a looping agent cannot flood the owner
_ENTRY = "id, at, text, account_id, chat_id, kind, ref, was, became, sent_at, undone_at"


async def _undone(pool: asyncpg.Pool, rows: list) -> tuple[dict, dict]:
    """Of the entries of one notice, which undo what (id: the change), and which of these changes stand in it too (its id: the undoing's), to be one line."""
    here, claims = {r["id"]: r for r in rows}, {r["id"]: n for r in rows if (n := journal.undoes(r["text"]))}
    changes = {r["id"]: r for r in await pool.fetch(f"SELECT {_ENTRY} FROM audit WHERE id = ANY($1::bigint[])", list(claims.values()))}
    changes |= {i: here[i] for i in changes if i in here}   # as they were when the rest was read: one may be undone at this moment
    back = {i: changes[n] for i, n in claims.items() if n in changes and journal.is_undoing(here[i], changes[n])}
    pairs = {}
    for i, change in back.items():
        if change["id"] in here and not here[i]["undone_at"]:   # which itself holds
            pairs.setdefault(change["id"], i)
    return back, pairs


async def _only_counted(pool: asyncpg.Pool, changes: list) -> set[int]:
    """The changes that stood below the last line of the notice he got them in."""
    notices, counted = {}, set()
    for r in await pool.fetch(f"SELECT {_ENTRY} FROM audit WHERE sent_at IN (SELECT sent_at FROM audit WHERE id = ANY($1::bigint[])) ORDER BY id", changes):
        notices.setdefault(r["sent_at"], []).append(r)
    for rows in notices.values():
        if len(rows) > LINES:
            _, pairs = await _undone(pool, rows)
            counted |= {r["id"] for r in [r for r in rows if r["id"] not in pairs.values()][LINES:]}
    return counted


async def told_as(pool: asyncpg.Pool, rows: list) -> list[tuple[asyncpg.Record, str, int]]:
    """How the entries are told, with how many of them each line stands for. A change that was undone before he heard of it is one line, with all
    that its own would say; an undoing of what he knows of is its number and what it was. The entries themselves stay as they are."""
    here = {r["id"] for r in rows}
    back, pairs = await _undone(pool, rows)
    counted = await _only_counted(pool, [x["id"] for x in back.values() if x["sent_at"] and x["id"] not in here])

    def words(r) -> str:
        change = back.get(r["id"])
        if change is None or not change["sent_at"] and change["id"] not in here:
            return _short(r["text"], 200)
        if change["id"] in counted:
            what = _short(change["text"], 200)
            return tr(f"undone #{change['id']}: {what}", f"скасовано #{change['id']}: {what}")
        # the words of a message are told with the change itself; of a long one the end says more than the middle: what was done, after the title
        what = " ".join((change["text"].split("\n")[0] if change["text"].startswith("Telegram, ") else change["text"]).split())
        what = what if len(what) <= 100 else f"{what[:60]}…{what[-39:]}"
        return tr(f"undone #{change['id']}: {what}", f"скасовано #{change['id']}: {what}")
    return [(r, tr("done and undone: ", "зроблено і скасовано: ") + words(r), 2) if r["id"] in pairs else (r, words(r), 1)
            for r in rows if r["id"] not in pairs.values()]


def _short(text: str, most: int) -> str:
    text = " ".join(text.split())   # one line each: no look-alike lines inside a change
    return text[:most] + "…" * (len(text) > most)


async def send_audit(pool: asyncpg.Pool) -> None:
    """Changes to trusted data (people, saved chats, decisions) the owner did not make himself, sent to him once: an
    agent's, and a rule the collector carried to a group's new id (its text says so).
    Marked sent only after Telegram took the message; a failed send is retried later with a growing pause."""
    loop = asyncio.get_running_loop()
    if loop.time() < _audit_retry["at"]:
        return
    # what tells of a message still to be sent is kept until it is: a year ahead at most
    await pool.execute("DELETE FROM audit WHERE sent_at < now() - interval '90 days' AND NOT coalesce(ref, '') = ANY($1::text[])", [r["ref"] for r in await ahead.found(pool)])
    rows = await pool.fetch(f"SELECT {_ENTRY} FROM audit WHERE sent_at IS NULL ORDER BY id LIMIT 500")
    if not rows:
        return
    tz = ZoneInfo(cfg.tz)
    lines = [tr("<b>Data has been changed</b> (if you did not ask for it, check)",
                "<b>Змінено дані</b> (якщо ти цього не просив - перевір)")]
    told = await told_as(pool, rows)
    for r, text, _ in told[:LINES]:
        lines.append(f"{r['at'].astimezone(tz).strftime(DAY_TIME)} {html.escape(defang(text))}")
    if more := sum(n for *_, n in told[LINES:]):
        lines.append(tr(f"... and {more} more changes (table audit)",
                        f"... і ще {more} змін (таблиця audit)"))
    try:
        await send("\n".join(lines))
    except Exception:
        _audit_retry["at"] = loop.time() + _audit_retry["wait"]
        _audit_retry["wait"] = min(_audit_retry["wait"] * 2, 3600.0)
        raise
    _audit_retry["wait"] = 60.0
    await pool.execute("UPDATE audit SET sent_at = now() WHERE id = ANY($1)", [r["id"] for r in rows])


async def watched_since(pool: asyncpg.Pool) -> datetime:
    """When alerts of this account began: nothing from before, no flood of old messages."""
    start = await get_state(pool, "notify:since")
    if not start:
        await set_state(pool, "notify:since", datetime.now(timezone.utc).isoformat())
        start = await get_state(pool, "notify:since")
    return datetime.fromisoformat(start["value"])


async def mark_sent(pool: asyncpg.Pool, rows) -> None:
    await pool.executemany("INSERT INTO alerts_sent (chat_id, msg_id, reason) VALUES ($1, $2, $3) ON CONFLICT DO NOTHING",
                           [(r["chat_id"], r["msg_id"], r["reason"]) for r in rows])


async def sent_by_others(rows, pools: accounts.Pools, others: list[accounts.Account]) -> set[tuple[int, int]]:
    """Which of these messages the owner was already alerted about through his other accounts. Read from the database,
    so a restart forgets nothing. Private chats and basic groups never count: msg_id there is each account's own."""
    refs = [(r["chat_id"], r["msg_id"]) for r in rows if r["chat_id"] <= SUPERGROUP]
    found: set[tuple[int, int]] = set()
    for a in others if refs else ():
        try:
            found |= {tuple(r) for r in await (await pools.get(a)).fetch(
                "SELECT chat_id, msg_id FROM alerts_sent WHERE (chat_id, msg_id) IN "
                "(SELECT * FROM unnest($1::bigint[], $2::bigint[]))", *map(list, zip(*refs)))}
        except Exception:  # noqa: BLE001 - better an alert twice than none
            log.exception("account %s: alerts sent", a.id)
    return found


async def send_urgent(pool: asyncpg.Pool, c: Config, since: datetime, pools: accounts.Pools,
                      others: list[accounts.Account], title: str = "") -> None:
    me_too = [a.tg_id for a in others if a.tg_id]   # the owner under his other accounts
    # a group that became a supergroup goes on under another id, which the collector wrote down (carry_rules)
    grown = await pool.fetch("SELECT value FROM state WHERE key = ANY($1)", [f"migrated:{chat}" for chat in URGENT_CHATS])
    team = URGENT_CHATS + [int(r["value"]) for r in grown]
    rows = [dict(r) for r in await pool.fetch(CANDIDATES, lookback(c), c.alert_delay_min, urgent_re(c), team, since,
                                              me_too, c.poll_sec, list(SERVICE_CHATS))]
    known = await sent_by_others(rows, pools, others)
    # recorded here too: left among the candidates, they would take the places of new ones
    await mark_sent(pool, [r for r in rows if (r["chat_id"], r["msg_id"]) in known])
    rows = [r for r in rows if (r["chat_id"], r["msg_id"]) not in known]
    # five per Telegram message (fits 4096 chars), each batch recorded as soon as it is sent:
    # a failure in the middle never sends the earlier ones again
    for i in range(0, len(rows), 5):
        batch = rows[i:i + 5]
        await send(render(batch, title))
        await mark_sent(pool, batch)
        log.info("alert sent: %d messages", len(batch))


async def one_pass(base: asyncpg.Pool, pools: accounts.Pools, joined: dict[int, datetime]) -> None:
    """Every enabled account in turn; one that fails is logged and does not hold back the others. joined is kept
    between passes: since when each account is watched."""
    now = datetime.now(ZoneInfo(cfg.tz))
    try:
        if not quiet(now, await settings.values(base)):
            # of the whole collector: also when account 1, whose schema keeps them, is disabled
            await deliver(base, kinds=("key", "file"))
            await check_backup(base)
    except Exception:  # noqa: BLE001
        log.exception("collector and backup")
    accs = await pools.all()
    for gone in joined.keys() - {a.id for a in accs}:
        del joined[gone]
    audited: set[int] = set()
    for a in accs:
        joined.setdefault(a.id, now)
        try:
            pool = await pools.get(a)
            c = await settings.values(pool)
            since = await watched_since(pool)   # also at night: it is the moment the account appeared
            if quiet(now, c):
                continue
            title = a.title if len(accs) > 1 else ""
            await check_health(pool, c, a.id, since, joined[a.id], title)
            if a.user_id not in audited:   # the user's, not the account's
                audited.add(a.user_id)
                try:   # its own failure never holds back urgent alerts
                    await send_audit(pool)
                except Exception:  # noqa: BLE001
                    log.exception("audit")
            if c.alerts_on:
                await send_urgent(pool, c, since, pools, [b for b in accs if b.user_id == a.user_id and b != a], title)
        except Exception:  # noqa: BLE001
            log.exception("account %s: alerts", a.id)


async def run_notifier(base: asyncpg.Pool, pools: accounts.Pools) -> None:
    """base: the pool of common.connect_db, for what the whole database has one of."""
    if not cfg.bot_token or not cfg.owner_id:
        raise SystemExit("BOT_TOKEN and OWNER_ID are required")
    # those already enabled: what stands still since before this start is said at once
    joined = {a.id: LONG_AGO for a in await pools.all()}
    log.info("notifier up: accounts %s, team chats %s", sorted(joined), URGENT_CHATS)
    asking = asyncio.create_task(questions.run(pools))
    try:
        while True:
            try:
                await one_pass(base, pools, joined)
            except Exception:  # noqa: BLE001 - the loop never dies
                log.exception("notifier loop")
            await asyncio.sleep(60)
    finally:
        asking.cancel()
