"""Rehearsal of the stage-1 migration on a generated single-owner database (not a test suite: run by hand).

The v1 schema (tests/fixtures/schema_v1.sql) is filled with a production-like volume, `python -m reader migrate`
moves it into u_1/acc_1, and the row counts (plus checksums of messages and doc_rows) must be equal before and after;
`migrate --check` must then exit 0. Needs an EMPTY database "reader":

    docker exec tgr-test-pg psql -U reader -d postgres -qc "DROP DATABASE IF EXISTS reader WITH (FORCE)" \
        -c "CREATE DATABASE reader"
    DATABASE_URL=postgresql://reader:ci-only@tgr-test-pg:5432/reader python tests/rehearse_migration.py
"""
import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

import asyncpg

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from reader import migrate  # noqa: E402
from reader.settings import SETTINGS, USER_KEYS  # noqa: E402

URL = os.environ["DATABASE_URL"]
CHATS, MESSAGES, DOC_FILES, DOC_ROWS = 50, 100_000, 250, 5_000
TABLES = migrate.USER_TABLES + migrate.ACCOUNT_TABLES

SEED = f"""
INSERT INTO chats (id, title, kind, enabled, synced_msg_id)
    SELECT -1001000000000 - g, 'Чат ' || g, 'supergroup', g % 10 <> 0, {MESSAGES // CHATS} FROM generate_series(1, {CHATS}) g;
INSERT INTO people (id, name, username) SELECT 1000 + g, 'Людина ' || g, 'user' || g FROM generate_series(1, 300) g;
INSERT INTO messages (chat_id, msg_id, date, sender_id, sender_name, text, media, media_status, media_path, media_kind,
                      out, topic_id, recognized)
    SELECT -1001000000000 - (g % {CHATS} + 1), g / {CHATS} + 1, now() - (g || ' minutes')::interval, 1000 + g % 300,
           'Людина ' || (g % 300 + 1), 'Повідомлення ' || g || ' про замовлення і поставку ' || md5(g::text),
           CASE WHEN g % 20 = 0 THEN 'файл: f' || g || '.xlsx' END,
           CASE WHEN g % 20 = 0 THEN 'stored' END,
           CASE WHEN g % 20 = 0 THEN (g % {CHATS} + 1) || '/f' || g || '.xlsx' END,
           CASE WHEN g % 20 = 0 THEN 'document' END,
           g % 7 = 0, CASE WHEN g % 11 = 0 THEN g % 5 END, CASE WHEN g % 50 = 0 THEN 'розпізнано ' || g ELSE '' END
    FROM generate_series(0, {MESSAGES - 1}) g;
INSERT INTO topics (chat_id, topic_id, title)
    SELECT DISTINCT chat_id, topic_id, 'Тема ' || topic_id FROM messages WHERE topic_id IS NOT NULL;
INSERT INTO doc_files (chat_id, msg_id, source, name, kind, sheets, rows)
    SELECT chat_id, msg_id, media_path, 'f' || msg_id || '.xlsx', 'excel',
           '[{{"name": "Аркуш1", "hidden": false, "rows": 20, "cut": false, "header": ["a", "b"]}}]', 20
    FROM messages WHERE media_status = 'stored' ORDER BY chat_id, msg_id LIMIT {DOC_FILES};
INSERT INTO doc_rows (chat_id, msg_id, sheet, row_num, cells, line)
    SELECT f.chat_id, f.msg_id, 0, r, ARRAY['SKU' || r, (r * 10)::text], 'SKU' || r || ' | ' || r * 10
    FROM doc_files f, generate_series(1, {DOC_ROWS // DOC_FILES}) r;
INSERT INTO items (chat_id, msg_id, kind, text)
    SELECT chat_id, msg_id, 'task', 'зробити ' || msg_id FROM messages WHERE msg_id % 97 = 0 LIMIT 200;
INSERT INTO digests (period_from, period_to, messages, text, sent)
    SELECT now() - interval '1 day', now(), 100, 'дайджест ' || g, true FROM generate_series(1, 30) g;
INSERT INTO state (key, value) VALUES ('heartbeat', now()::text), ('me', '{{"id": 1}}'), ('backup:last', 'x.dump');
INSERT INTO chat_rules (chat_id, mode) SELECT -1001000000000 - g, 'include' FROM generate_series(1, 5) g;
INSERT INTO dialogs (id, title, kind) SELECT -1001000000000 - g, 'Чат ' || g, 'supergroup' FROM generate_series(1, 400) g;
INSERT INTO alerts_sent (chat_id, msg_id, reason) SELECT chat_id, msg_id, 'згадка' FROM messages WHERE msg_id % 89 = 0 LIMIT 300;
INSERT INTO activity (chat_id, days30) SELECT id, 10 FROM chats;
INSERT INTO purge_requests (chat_id) VALUES (-1001000000050);
INSERT INTO recognition (chat_id, msg_id, status, model)
    SELECT chat_id, msg_id, 'done', 'whisper' FROM messages WHERE recognized <> '';
INSERT INTO directory (person_id, username, name, role)
    SELECT 1000 + g, 'user' || g, 'Людина ' || g, 'роль' FROM generate_series(1, 300) g;
INSERT INTO decisions (decided_on, topic, text) SELECT current_date - g, 'тема ' || g, 'рішення ' || g
    FROM generate_series(1, 200) g;
INSERT INTO audit (text) SELECT 'дія ' || g FROM generate_series(1, 400) g;
INSERT INTO tool_calls (tool, args, ms) SELECT 'search_saved', '{{"q": "x"}}', g FROM generate_series(1, 500) g;
INSERT INTO recognition_usage (month, kind, model, n) VALUES (date_trunc('month', now()), 'voice', 'whisper', 40);
INSERT INTO secrets (name, value, hint) VALUES ('openai', 'v1:00000000:AAAA', 'AAAA');
"""
SUMS = {"messages": "SELECT md5(string_agg(chat_id || ':' || msg_id || ':' || text, ',' ORDER BY chat_id, msg_id)) "
                    "FROM {}.messages",
        "doc_rows": "SELECT md5(string_agg(chat_id || ':' || msg_id || ':' || row_num || ':' || line, ',' "
                    "ORDER BY chat_id, msg_id, row_num)) FROM {}.doc_rows"}


async def counts(con, where: dict[str, str]) -> dict[str, int]:
    return {t: await con.fetchval(f"SELECT count(*) FROM {where[t]}.{t}") for t in where}


def run(*args: str) -> tuple[int, str, float]:
    t0 = time.monotonic()
    p = subprocess.run([sys.executable, "-m", "reader", *args], cwd=ROOT, capture_output=True, text=True,
                       env={**os.environ, "PYTHONPATH": str(ROOT)})
    return p.returncode, (p.stdout + p.stderr).strip(), time.monotonic() - t0


async def main() -> None:
    con = await asyncpg.connect(URL)
    assert await con.fetchval("SELECT count(*) FROM pg_class WHERE relnamespace = 'public'::regnamespace") == 0, \
        "the database is not empty: recreate it (see the docstring)"
    await con.execute("SET search_path = public")
    await con.execute((ROOT / "tests/fixtures/schema_v1.sql").read_text(encoding="utf-8"))
    t0 = time.monotonic()
    await con.execute(SEED)
    user_keys = sorted(USER_KEYS)
    acc_keys = sorted(set(SETTINGS) - USER_KEYS)
    await con.executemany("INSERT INTO settings (key, value) VALUES ($1, '1')", [(k,) for k in user_keys + acc_keys])
    print(f"seeded in {time.monotonic() - t0:.1f} s")
    before = await counts(con, {t: "public" for t in TABLES})
    sums_before = {t: await con.fetchval(q.format("public")) for t, q in SUMS.items()}
    size = await con.fetchval("SELECT pg_size_pretty(pg_database_size(current_database()))")
    await con.close()

    code, out, sec = run("migrate", "--check")
    assert code == 3, (code, out)
    code, out, sec = run("migrate")
    print(out)
    assert code == 0, (code, out)
    print(f"migrate: {sec:.2f} s (database {size})")

    con = await asyncpg.connect(URL)
    after = await counts(con, {t: "u_1" if t in migrate.USER_TABLES else "acc_1" for t in TABLES})
    us = await con.fetchval("SELECT count(*) FROM u_1.user_settings")
    sums_after = {t: await con.fetchval(q.format("acc_1")) for t, q in SUMS.items()}
    left = await con.fetchval("SELECT count(*) FROM pg_class c WHERE relnamespace = 'public'::regnamespace AND relkind "
                              "IN ('r', 'v') AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid "
                              "AND d.deptype = 'e')")
    await con.close()

    print(f"{'table':<20}{'before':>10}{'after':>10}")
    for t in TABLES:
        print(f"{t:<20}{before[t]:>10}{after[t]:>10}")
    print(f"{'user_settings':<20}{'-':>10}{us:>10}")
    bad = [t for t in TABLES if t != "settings" and before[t] != after[t]]
    assert not bad, bad
    assert before["settings"] == after["settings"] + us and us == len(user_keys) and after["settings"] == len(acc_keys)
    assert sums_before == sums_after, (sums_before, sums_after)
    assert left == 0, f"{left} tables or views left in public"
    code, out, _ = run("migrate", "--check")
    assert code == 0, (code, out)
    print("migrate --check after: 0; counts and checksums equal")


asyncio.run(main())
