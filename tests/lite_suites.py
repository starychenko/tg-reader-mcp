"""The suites of the server on the SQLite of the light edition: its collector and its tools are the same code.

    python tests/lite_suites.py collector|tools [part/of] [check ...]

What a check says to Postgres to prepare its data is said here to SQLite; the checks of what the light edition has not
(several accounts, roles of the database, processes of their own) are left out, each named below."""
import asyncio
import logging
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(tempfile.mkdtemp(prefix="tgr-lite-"))
os.environ.update({"TGR_LITE": "1", "DATABASE_URL": "postgresql://nobody@localhost/none"})   # the suites read it, nobody connects
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]

if sys.argv[1] == "collector":   # first: what they put into the environment is read when reader.config is imported
    import collector as T  # noqa: E402
else:
    import mcp_tools as T  # noqa: E402

from reader import common, scope  # noqa: E402
from reader.lite import db, store  # noqa: E402
from reader.lite.db import Connection, Pool  # noqa: E402
from reader.lite.translate import translate  # noqa: E402

LEFT_OUT = {
    "collector": {
        "replaced_photo", "replaced_meanwhile",                    # recognition
        "deletions_in_the_digest", "grown_team",                   # the digest and the urgent alerts of the bot
        "downloaded_and_changed_at_once", "busy_start",            # locks of Postgres
        "account_process", "foreign_session", "login_gone", "without_login", "whose_log",    # the process of one of several accounts
        "login_folder"},                                           # the sealed session
    "tools": {
        "sql_answers", "chats_counted",                            # the words and the planner of Postgres; tests/lite_sql.py
        "web", "lost_session"}}                                    # main() and the live reads of the server; tests/lite_app.py
NO_TABLE = {"recognition", "recognition_usage"}


def said_to_sqlite(query: str) -> list[str]:
    if m := re.match(r"TRUNCATE ([\w, ]+?)(?: RESTART IDENTITY| CASCADE)*$", query):
        return [f"DELETE FROM {t}" for t in sorted(m[1].split(", "), key="chats".__eq__) if t not in NO_TABLE]
    return [query]


def spoken(query: str):
    """translate() of the light edition after the words only the checks use."""
    query = re.sub(r"generate_series\((\d+), (\$?\d+)(?:::int)?\) (\w)\b",
                   r"(WITH RECURSIVE n (\3) AS (SELECT \1 UNION ALL SELECT \3 + 1 FROM n WHERE \3 < \2) SELECT \3 FROM n)", query)
    query = re.sub(r"array_to_string\((\$\d+)::text\[\], ('[^']*')\)", r"(SELECT group_concat(value, \2) FROM json_each(\1))", query)
    query = re.sub(r"\b(?:acc|u)_1\.", "", query)
    for word, ours in (("current_date", "date('now')"), ("cardinality(", "json_array_length("), ("jsonb_build_", "json_"),
                       ("repeat('н', 60)", "replace(hex(zeroblob(30)), '0', 'н')"),
                       ("extract(epoch FROM now() - updated_at)", "((now() - updated_at) / 1e6)")):
        query = query.replace(word, ours)
    return translate(query)


def speaking(call):
    async def run(self, query: str, *args, **kwargs):
        for part in said_to_sqlite(query):
            out = await call(self, part, *args, **kwargs)
        return out
    return run


async def opened(*_args) -> Pool:
    return await store.open_db(ROOT / f"{time.time_ns()}.db")


class OneAccount(Exception):
    """The rest of the check is about several accounts."""


async def second_account(_pool, enabled: bool) -> None:
    if enabled:
        raise OneAccount


async def connected(con: Connection) -> None:
    await con.execute("INSERT INTO state (key, value) VALUES ('me', $1)", '{"id": 111, "name": "Особистий"}')


async def seeded() -> Pool:
    pool = await opened()
    pool.replace("UPDATE core.accounts SET tg_id = 111", connected)
    scope.pools = store.Pools(pool)
    T.M.ROLES.clear()
    T.M.DOC_CACHE.clear()
    # an archive that has caught up: what health() says of the light edition otherwise is in tests/lite_app.py
    await pool.execute("INSERT INTO state (key, value) VALUES ('caught_up', 'yes')")
    await pool.script("CREATE TRIGGER read_through AFTER INSERT ON chats BEGIN UPDATE chats SET backfill_done = 1 WHERE id = NEW.id; END")
    await T.seed(pool)
    return pool


async def main(suite: str, part: int, of: int, only: list[str]) -> int:
    failed = 0
    if suite == "collector":
        logging.disable(logging.CRITICAL)
        args = ()
    else:
        args = (None,)
    with patch.object(Pool, "execute", speaking(Pool.execute)), patch.object(Connection, "execute", speaking(Connection.execute)), \
            patch.object(db, "translate", spoken), patch.object(common, "connect_db", opened):
        if suite == "tools":
            T.second_account = second_account
        checks = [c for c in T.CHECKS if c.__name__ not in LEFT_OUT[suite] and (not only or c.__name__ in only)]
        for check in checks[part::of]:
            name = check.__name__
            t = time.monotonic()
            if suite == "tools":   # each with data of its own: one that stops at the second account leaves its own behind
                args = (await seeded(),)
            try:
                await asyncio.wait_for(check(*args), 120)
                print(f"{name}: ok ({time.monotonic() - t:.1f}s)", flush=True)
            except OneAccount:
                print(f"{name}: ok, but what it says of several accounts ({time.monotonic() - t:.1f}s)", flush=True)
            except Exception as e:  # noqa: BLE001
                failed += 1
                import traceback
                tb = [f for f in traceback.extract_tb(e.__traceback__) if "tests" in f.filename or "reader" in f.filename]
                print(f"{name}: FAILED {type(e).__name__}: {str(e)[:300]}\n    " + "\n    ".join(
                    f"{Path(f.filename).name}:{f.lineno} {f.line[:120]}" for f in tb[-4:]), flush=True)
    return failed


if __name__ == "__main__":
    share = re.fullmatch(r"(\d+)/(\d+)", sys.argv[2]) if len(sys.argv) > 2 else None
    sys.exit(asyncio.run(main(sys.argv[1], *(map(int, share.groups()) if share else (0, 1)), sys.argv[3 if share else 2:])))
