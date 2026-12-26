# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""Indexer: attachments of saved chats as rows in the database (doc_files, doc_rows).

Runs in its own container: no Telegram session, no bot token, the media folder read-only, the internal network
only. Every file is parsed in a separate child process with a time and memory limit, so a hostile or broken file
can neither hang nor crash the loop. What it gives the agent: search inside files (search_files) and sql over
table rows (v_doc_rows). Files are parsed newest first; a file that cannot be parsed is recorded with the reason
and not tried again until it changes or the parser does. Accounts are taken in turn, up to 20 files of each in a pass.
"""
import asyncio
import json
import logging
import signal
import threading
from pathlib import Path

import asyncpg

from . import accounts, docs, parse_file
from .config import cfg
from .lang import tr

log = logging.getLogger("indexer")
PARSE_TIMEOUT = 180          # seconds for one file
LINE_MAX = 4000
IDLE_SEC = 30               # pause when no account had a new file
STOP_WAIT = 3               # seconds to connect, as many for the answer and to give the connection back
# Kept at the end of doc_files.source: files read by an older parser, and those it could not read, are taken once more
# while they are on disk. Excel goes without: most of the rows are its, and get_attachment reads the file anew anyway.
PARSER = ":2"
UNFINISHED = tr(*docs.UNFINISHED)

PENDING = f"""
SELECT m.chat_id, m.msg_id, m.media_path, m.media_size, m.media_mime, m.media_name, f.error
FROM messages m JOIN chats c ON c.id = m.chat_id
LEFT JOIN doc_files f ON f.chat_id = m.chat_id AND f.msg_id = m.msg_id
WHERE c.enabled AND NOT m.deleted AND m.media_status = 'stored' AND m.media_kind = 'doc' AND m.media_path IS NOT NULL
  AND (f.chat_id IS NULL OR f.error IN {docs.UNFINISHED} OR f.source <> m.media_path || ':' || coalesce(m.media_size, 0)
       || CASE f.kind WHEN 'excel' THEN '' ELSE '{PARSER}' END)
ORDER BY m.date DESC
LIMIT 20
"""


def parse_isolated(path: str, name: str, mime: str, timeout: float = PARSE_TIMEOUT,
                   stop: threading.Event | None = None) -> tuple[str, object]:
    """Parse in a child process (reader.parse_file): a timeout, a crash or an oversized answer of the child is an
    error for this file, never a hang or a crash of the indexer."""
    try:
        out = parse_file.run(["doc", name, mime or "", path], timeout=timeout, cap=128 * 1024 ** 2, stop=stop)
    except parse_file.ChildError as e:
        return "err", str(e)
    try:
        return "ok", parse_file.to_doc(out)
    except (KeyError, TypeError, ValueError):
        return "err", tr("the parser gave an unclear answer", "розбір повернув незрозумілу відповідь")


def stop_if_told() -> None:
    """For where an error is caught: asyncpg raises one of its own in place of the cancellation when the connection goes
    in the middle of a transaction, and the stop would be taken for a failure of one file or account."""
    if asyncio.current_task().cancelling():
        raise asyncio.CancelledError from None


def sheets_json(doc: docs.Doc) -> list[dict]:
    return [{"name": s.name, "hidden": s.hidden, "rows": len(s.rows), "cut": s.cut, "header_row": s.header_row,
             "header": s.header(), "formulas": s.formulas} for s in doc.sheets]


async def store(pool: asyncpg.Pool, r, source: str, result: tuple[str, object]) -> int:
    """Replace what is stored for this file with the new parse. Returns rows written."""
    status, value = result
    name = docs.cell_text(r["media_name"] or Path(r["media_path"]).name)
    async with pool.acquire() as con, con.transaction():
        await con.execute("DELETE FROM doc_files WHERE chat_id = $1 AND msg_id = $2", r["chat_id"], r["msg_id"])
        if status != "ok":
            await con.execute(
                "INSERT INTO doc_files (chat_id, msg_id, source, name, error) VALUES ($1, $2, $3, $4, $5)",
                r["chat_id"], r["msg_id"], source + PARSER, name, str(value)[:500])
            return 0
        doc: docs.Doc = value
        await con.execute(
            "INSERT INTO doc_files (chat_id, msg_id, source, name, kind, sheets, rows, cut, notes) "
            "VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7, $8, $9)",
            r["chat_id"], r["msg_id"], source + ("" if doc.kind == "excel" else PARSER), name, doc.kind,
            json.dumps(sheets_json(doc), ensure_ascii=False), doc.rows, doc.cut, "; ".join(doc.notes))
        records = []
        for si, sheet in enumerate(doc.sheets[:32000]):
            for num, cells in sheet.rows:
                line = " | ".join(c.replace("\n", " ") for c in cells)
                records.append((r["chat_id"], r["msg_id"], si, num, [c[:docs.CELL_MAX] for c in cells],
                                line[:LINE_MAX]))
        if records:
            await con.copy_records_to_table(
                "doc_rows", records=records, columns=["chat_id", "msg_id", "sheet", "row_num", "cells", "line"])
        return len(records)


async def index_once(pool: asyncpg.Pool, media_dir: Path, beat=None) -> int:
    """One pass of one account: forget files that are gone from their messages, parse up to 20 new ones. Returns files handled.
    beat: what to call after each file instead of this account's own heartbeat."""
    # a message deleted in Telegram takes its file's text with it, and so does another file in its place: the collector clears
    # what was read of the old one, but not what is stored after that by a parsing that had begun. Told by the size in source,
    # not by the path: a file removed to keep the limits has none, and its text stays
    await pool.execute("DELETE FROM doc_files f USING messages m WHERE m.chat_id = f.chat_id AND m.msg_id = f.msg_id "
                       "AND (m.deleted OR m.media_kind IS DISTINCT FROM 'doc' "
                       "OR strpos(f.source || ':', ':' || coalesce(m.media_size, 0) || ':') = 0)")
    rows = await pool.fetch(PENDING)
    root = media_dir.resolve()
    for r in rows:
        stop = threading.Event()
        try:
            await index_file(pool, root, r, stop)
        except asyncio.CancelledError:   # told to stop, the child too: that was not one of the tries of the file
            stop.set()
            try:
                # docker waits 10 seconds, a database that stops too may never answer
                async with pool.acquire(timeout=STOP_WAIT) as con:
                    await con.execute("DELETE FROM doc_files WHERE chat_id = $1 AND msg_id = $2 AND starts_with(error, $3)",
                                      r["chat_id"], r["msg_id"], UNFINISHED, timeout=STOP_WAIT)
            except Exception as e:  # noqa: BLE001 - the database may be stopping too: a try is lost, the stop must not be
                log.warning("file %s/%s: not taken off the tries: %r", r["chat_id"], r["msg_id"], e)
            raise
        await (beat() if beat else pool.execute("SELECT indexer_heartbeat()"))
    return len(rows)


async def index_file(pool: asyncpg.Pool, root: Path, r, stop: threading.Event) -> None:
    """Parse one file and store what came of it. stop: set when nobody waits for the parsing any more."""
    source = f"{r['media_path']}:{r['media_size'] or 0}"
    name = r["media_name"] or Path(r["media_path"]).name
    path = (root / r["media_path"]).resolve()
    if docs.kind_of(name, r["media_mime"] or "") is None:
        result = ("err", tr(*docs.NO_FORMAT))
    elif root not in path.parents or not path.exists():
        result = ("err", tr("the file is not on the disk", "файлу немає на диску"))
    else:
        # recorded before the child starts: a crash or a lost database costs the file one try, and a file this
        # process dies on is not taken a third time
        await store(pool, r, source, ("err", UNFINISHED + (tr(" in two tries", " двічі") if r["error"] in docs.UNFINISHED else "")))
        try:
            result = await asyncio.to_thread(parse_isolated, str(path), name, r["media_mime"] or "", PARSE_TIMEOUT, stop)
        except Exception:  # noqa: BLE001 - no process slot, no memory for the child: try again next pass
            log.exception("file %s/%s: parse not started", r["chat_id"], r["msg_id"])
            await pool.execute("DELETE FROM doc_files WHERE chat_id = $1 AND msg_id = $2", r["chat_id"], r["msg_id"])
            return
    try:
        n = await store(pool, r, source, result)
        log.info("file %s/%s %s: %s", r["chat_id"], r["msg_id"], "rows %d" % n if result[0] == "ok" else "error",
                 "" if result[0] == "ok" else result[1])
    except asyncpg.ForeignKeyViolationError:
        pass  # the message went away while the file was parsed
    except Exception as e:  # noqa: BLE001 - one file never blocks the queue: record why and go on
        stop_if_told()
        log.exception("file %s/%s", r["chat_id"], r["msg_id"])
        try:
            await store(pool, r, source, ("err", tr(f"what was parsed could not be stored ({type(e).__name__})",
                                                    f"не вдалося зберегти розбір ({type(e).__name__})")))
        except asyncpg.ForeignKeyViolationError:
            pass


async def index_all(pools: accounts.Pools, bad: set[int]) -> int:
    """One pass over the accounts in turn; one that fails is logged and left for the next pass. Returns files handled.
    bad (kept between passes): accounts whose last pass failed or whose folder is missing. Their heartbeat stops, and
    the notifier says so; the others get theirs after every file, however long the files of one account take."""
    accs = await pools.all()
    # not made or not moved yet: without the folder every file would be recorded as missing, for good
    waiting = {a.id for a in accs if not accounts.media_dir(a).is_dir()}
    for i in sorted(waiting - bad):
        log.warning("account %s: waiting for its media folder in %s", i, cfg.media_root)
    bad |= waiting

    async def beat() -> None:
        for a in accs:
            if a.id not in bad:
                try:
                    await (await pools.get(a)).execute("SELECT indexer_heartbeat()")
                except Exception:  # noqa: BLE001
                    log.exception("account %s: heartbeat", a.id)

    n = 0
    for a in accs:
        if a.id in waiting:
            continue
        try:
            n += await index_once(await pools.get(a), accounts.media_dir(a), beat)
            bad.discard(a.id)
        except Exception:  # noqa: BLE001 - the other accounts go on
            stop_if_told()
            log.exception("account %s: indexer pass", a.id)
            bad.add(a.id)
    await beat()
    return n


async def run_indexer(pools: accounts.Pools | None = None) -> None:
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)   # docker stop
    try:
        await index_forever(pools or accounts.Pools(cfg.indexer_db_url, 1))   # its own limited role (indexer_app)
    except asyncio.CancelledError:
        log.info("indexer stopped")


async def index_forever(pools: accounts.Pools) -> None:
    try:
        await pools.all()
    except accounts.NOT_READY:
        raise SystemExit("indexer_app cannot log in: is INDEXER_DB_PASSWORD set for the collector and the indexer?")
    log.info("indexer up: media %s", cfg.media_root)
    bad: set[int] = set()
    while True:
        n = 0
        try:
            n = await index_all(pools, bad)
        except Exception:  # noqa: BLE001 - the loop never dies; the next pass retries
            log.exception("indexer pass")
        await asyncio.sleep(1 if n else IDLE_SEC)
