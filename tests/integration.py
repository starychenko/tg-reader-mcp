"""Checks against a real Postgres (no Telegram, no model): schema, role grants, indexer, MCP tools.

    DATABASE_URL=postgresql://reader:pw@localhost:5432/reader python tests/integration.py

DATABASE_URL must be the owner of an EMPTY database named "reader" (the schema grants on that name): the test
writes into it. Tools run as mcp_app and sql as agent_ro, exactly as in production, so a missing GRANT fails here.
"""
import asyncio
import io
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

OWNER = os.environ["DATABASE_URL"]
MEDIA_ROOT = tempfile.mkdtemp(prefix="tgr-media-")
MEDIA = os.path.join(MEDIA_ROOT, "acc_1")   # the folder of account 1
os.makedirs(MEDIA)


def as_role(url: str, user: str, password: str) -> str:
    u = urlsplit(url)
    host = u.hostname + (f":{u.port}" if u.port else "")
    return urlunsplit((u.scheme, f"{user}:{password}@{host}", u.path, u.query, ""))


os.environ.update({
    "MCP_DB_PASSWORD": "itMcp1234567890ab", "INDEXER_DB_PASSWORD": "itIdx1234567890ab", "AGENT_RO_PASSWORD": "itRo1234567890abc", "MEDIA_ROOT": MEDIA_ROOT,
    "INDEXER_DATABASE_URL": as_role(OWNER, "indexer_app", "itIdx1234567890ab"),
    "MCP_DATABASE_URL": as_role(OWNER, "mcp_app", "itMcp1234567890ab"),
    "SQL_DATABASE_URL": as_role(OWNER, "agent_ro", "itRo1234567890abc"),
})

from openpyxl import Workbook  # noqa: E402

from reader import accounts, common, indexer  # noqa: E402
from reader import mcp_server as M  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

TEAM, PERSON, OTHER = -1001234567890, 123456789, -1009999999999
NOW = datetime.now(timezone.utc)


def xlsx() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "!!!"
    ws.append(["Категорія", "ТТ", "SKU", "К-сть"])
    for i in range(3000):
        ws.append(["Dyson", f"ТРЦ {i % 30}", 100000 + i, 1])
    for i in range(40):
        ws.append(["Годинники", f"ТЦ Північ {i}", 200000 + i, 2])
    wb.create_sheet("Довідник").append(["код", "назва"])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


async def seed(pool) -> None:
    await pool.execute("INSERT INTO chats (id, title, kind, enabled) VALUES ($1, 'Команда_1', 'supergroup', true), "
                       "($2, 'Тарас', 'user', true), ($3, 'Чужий', 'supergroup', false)", TEAM, PERSON, OTHER)
    await pool.execute("INSERT INTO dialogs (id, title, kind, username, last_date) VALUES "
                       "($1, 'Команда_1', 'supergroup', 'team_chat', now()), ($2, 'Тарас', 'user', 'taras', now()), "
                       "($3, 'Чужий', 'supergroup', NULL, now()), (777000, 'Telegram', 'user', NULL, now())",
                       TEAM, PERSON, OTHER)
    rows = []
    for i in range(1, 251):   # 250 ordinary messages, one a minute, oldest first
        rows.append((TEAM, i, NOW - timedelta(minutes=300 - i), 11, "Олена", f"повідомлення {i} про акції"))
    await pool.executemany("INSERT INTO messages (chat_id, msg_id, date, sender_id, sender_name, text) "
                           "VALUES ($1,$2,$3,$4,$5,$6)", rows)
    long = "Звіт по ТТ: " + "; ".join(f"ТТ {i} відправити {i} шт" for i in range(300))
    await pool.execute("INSERT INTO messages (chat_id, msg_id, date, sender_id, sender_name, text) "
                       "VALUES ($1, 300, $2, 12, 'Максим', $3)", TEAM, NOW - timedelta(minutes=5), long)
    os.makedirs(f"{MEDIA}/{TEAM}", exist_ok=True)
    data = xlsx()
    with open(f"{MEDIA}/{TEAM}/301.xlsx", "wb") as f:
        f.write(data)
    await pool.execute(
        "INSERT INTO messages (chat_id, msg_id, date, sender_id, sender_name, text, media, media_kind, media_size, "
        "media_status, media_path, media_mime, media_name) VALUES ($1, 301, $2, 12, 'Максим', 'матриця', "
        "'файл: Матриця Максим.xlsx', 'doc', $3, 'stored', $4, '', 'Матриця Максим.xlsx')",
        TEAM, NOW - timedelta(minutes=4), len(data), f"{TEAM}/301.xlsx")
    # a deleted message with a file, and a chat that is not saved: neither may show up anywhere
    with open(f"{MEDIA}/{TEAM}/302.csv", "wb") as f:
        f.write("годинники;секрет\n".encode())
    await pool.execute(
        "INSERT INTO messages (chat_id, msg_id, date, sender_name, text, media, media_kind, media_size, media_status, "
        "media_path, media_name, deleted) VALUES ($1, 302, $2, 'X', 'годинники видалене', 'файл: s.csv', 'doc', 20, 'stored', $3, "
        "'s.csv', true)", TEAM, NOW - timedelta(minutes=3), f"{TEAM}/302.csv")
    await pool.execute("INSERT INTO messages (chat_id, msg_id, date, sender_name, text) VALUES ($1, 1, now(), 'Y', "
                       "'годинники в чужому чаті')", OTHER)
    await pool.execute("INSERT INTO state (key, value) VALUES ('heartbeat', 'x')")
    # a forum topic, a person with a role, a person known only by id in the directory
    await pool.execute("INSERT INTO topics (chat_id, topic_id, title) VALUES ($1, 7, 'Логістика'), ($1, 8, 'Логістика 2')",
                       TEAM)
    await pool.execute("UPDATE messages SET topic_id = 7 WHERE chat_id = $1 AND msg_id BETWEEN 100 AND 104", TEAM)
    await pool.execute("INSERT INTO people (id, name, username) VALUES (11, 'Олена', 'olena'), (13, 'Ігор', 'igor')")
    await pool.execute("INSERT INTO directory (person_id, name, role, team) VALUES (11, 'Олена', 'менеджер', true), "
                       "(13, 'Ігор', '', false)")


async def expect_error(coro, part: str) -> None:
    try:
        await coro
    except ToolError as e:
        assert part in str(e), str(e)
        return
    raise AssertionError(f"expected an error with {part!r}")


async def main() -> None:
    os.environ["DATABASE_URL"] = OWNER
    common.cfg.database_url = OWNER
    pool = await common.connect_db()   # schema + mcp_app password, as the collector does
    await common.connect_db()          # the schema runs on every start: a second run must not fail
    await seed(pool)

    # indexer, as its own role: parses the stored file, skips the deleted one, a second pass has nothing to do
    ipools = accounts.Pools(os.environ["INDEXER_DATABASE_URL"], 2)
    ipool = await ipools.get((await ipools.all())[0])
    # started before the collector moved the files: it waits for acc_1, never records a file as missing
    os.rename(MEDIA, os.path.join(MEDIA_ROOT, ".acc_1.moving"))
    indexer.IDLE_SEC = 0.2
    run = asyncio.create_task(indexer.run_indexer(ipools))
    await asyncio.sleep(1.5)
    assert await pool.fetchval("SELECT count(*) FROM doc_files") == 0
    os.rename(os.path.join(MEDIA_ROOT, ".acc_1.moving"), MEDIA)
    for _ in range(100):
        if await pool.fetchval("SELECT count(*) FROM doc_files WHERE chat_id = $1 AND msg_id = 301 "
                               "AND error IS NULL", TEAM):
            break
        await asyncio.sleep(0.2)
    run.cancel()
    try:
        await run
    except asyncio.CancelledError:
        pass
    assert await pool.fetchval("SELECT count(*) FROM doc_files WHERE error = 'файлу немає на диску'") == 0
    parsed = await pool.fetchval("SELECT parsed_at FROM doc_files WHERE chat_id = $1 AND msg_id = 301", TEAM)
    assert await indexer.index_once(ipool, Path(MEDIA)) == 0
    assert await pool.fetchval("SELECT parsed_at FROM doc_files WHERE chat_id = $1 AND msg_id = 301", TEAM) == parsed
    # media_path stays relative to the account's folder: the move under acc_1 changes nothing in the database
    assert await pool.fetchval("SELECT media_path FROM messages WHERE chat_id = $1 AND msg_id = 301", TEAM) \
        == f"{TEAM}/301.xlsx"
    assert os.path.isfile(os.path.join(MEDIA_ROOT, "acc_1", str(TEAM), "301.xlsx"))
    assert await pool.fetchval("SELECT count(*) FROM state WHERE key = 'indexer:heartbeat'") == 1
    for denied in ("SELECT text FROM messages", "SELECT * FROM state", "UPDATE messages SET text = ''", "SELECT * FROM directory"):
        try:
            await ipool.execute(denied)
            raise AssertionError(f"indexer_app may run: {denied}")
        except Exception as e:  # noqa: BLE001
            assert "permission denied" in str(e), e
    f = await pool.fetchrow("SELECT * FROM doc_files WHERE chat_id = $1 AND msg_id = 301", TEAM)
    assert f["error"] is None and f["rows"] == 3042 and f["kind"] == "excel", dict(f)
    assert await pool.fetchval("SELECT count(*) FROM doc_rows WHERE msg_id = 302") == 0
    # deleted after it was parsed: until the next pass of the indexer its rows are still here, but nothing shows them
    await pool.execute("INSERT INTO doc_files (chat_id, msg_id, source, name, kind, rows) VALUES ($1, 302, 'x', 's.csv', "
                       "'csv', 1)", TEAM)
    await pool.execute("INSERT INTO doc_rows (chat_id, msg_id, sheet, row_num, cells, line) VALUES ($1, 302, 0, 1, "
                       "'{годинники,секрет}', 'годинники | секрет')", TEAM)

    # search inside files
    r = await M.search_files(query="годинники")
    assert "Матриця Максим.xlsx" in r and "рядків зі збігом: 40" in r and 'аркуш "!!!" рядок 3002' in r, r[:800]
    assert "Файлів зі збігами: 1" in r and 'заголовок (рядок 1): Категорія' in r
    assert "чужому" not in r and "секрет" not in r
    r = await M.search_files(query="годинник північ", rows_per_file=3)
    assert "показано перші 3" in r, r[:500]
    r = await M.search_files(query="годинники", offset=1)
    assert "Більше файлів" in r, r
    r = await M.search_files()
    assert "Матриця Максим.xlsx" in r and "2 арк." in r and "s.csv" not in r, r
    r = await M.search_files(chat="Команда_1")
    assert "Чат Команда_1" in r and "[301]" in r, r
    r = await M.search_files(older_than=f"{TEAM}/301")
    assert "Більше файлів немає" in r, r

    # the file: overview, a filter, rows by number, columns
    r = (await M.get_attachment(chat=str(TEAM), msg_id=301, find="годинники", columns="A,B"))[0]
    assert "Знайдено рядків: 40" in r and "3002\tГодинники\tТЦ Північ 0" in r and "200000" not in r, r[:600]
    r = (await M.get_attachment(chat="Команда_1", msg_id=301, rows="3040-", sheet="!!!"))[0]
    assert "\n3040\t" in r and "\n3041\t" in r and "\n3039\t" not in r and "Знайдено рядків: 2" in r, r[-300:]
    r = (await M.get_attachment(chat=str(TEAM), msg_id=301))[0]
    assert "аркушів 2" in r and "Це огляд" in r and len(r) < 4000, r
    r = (await M.get_attachment(chat=str(TEAM), msg_id=301, page=2))[0]
    assert "сторінка 2 з" in r and "1 (заголовок)\tКатегорія" in r
    await expect_error(M.get_attachment(chat=str(TEAM), msg_id=301, rows="abc"), "rows")

    # long message: cut in lists, whole in get_message
    r = await M.read_saved(chat="Команда_1", limit=5)
    assert "повністю: get_message" in r
    r = await M.get_message(chat=str(TEAM), msg_id=300)
    assert "ТТ 299 відправити 299 шт" in r
    r = await M.get_message(chat=str(TEAM), msg_id=301)
    assert "Файл розібрано" in r and "2 арк." in r

    # read_saved paging: newest page, then older by before_msg_id, oldest first by after_msg_id
    r = await M.read_saved(chat=str(TEAM), limit=10)
    assert "(старші: before_msg_id=243)" in r and "\n[301]" in r and "t.me/c/1234567890/<msg_id>" in r, r[:300]
    assert "Ролі: Олена - " in r and "менеджер" in r, r[:400]   # roles once, above the list
    r = await M.read_saved(chat=str(TEAM), limit=10, before_msg_id=243)
    assert "[242]" in r and "[233]" in r and "[232]" not in r and "[243]" not in r
    r = await M.read_saved(chat=str(TEAM), limit=10, oldest_first=True)
    assert "[1]" in r and "[10]" in r and "after_msg_id=10" in r and "[11]" not in r
    r = await M.read_saved(chat=str(TEAM), limit=10, after_msg_id=10)     # after_msg_id alone reads forward
    assert "[11]" in r and "[20]" in r and "[21]" not in r, r[:300]
    await expect_error(M.read_saved(chat=str(TEAM), around_msg_id=302), "немає")   # a deleted message

    # forum topics: the name next to a message, a filter by name, an ambiguous name
    r = await M.read_saved(chat=str(TEAM), topic="логістика", limit=50)
    assert "Тема: Логістика" in r and "[100]" in r and "[104]" in r and "[105]" not in r, r[:500]
    assert '(тема "Логістика")' in r
    await expect_error(M.read_saved(chat=str(TEAM), topic="склад"), "Теми:")
    await expect_error(M.read_saved(chat=str(TEAM), topic="999"), "Теми:")
    # General (id 1) is stored without a topic id
    await pool.execute("INSERT INTO topics (chat_id, topic_id, title) VALUES ($1, 1, 'General')", TEAM)
    r = await M.read_saved(chat=str(TEAM), topic="General", limit=3)
    assert "[301]" in r and "[104]" not in r, r[:300]
    r = await M.search_saved(query="акції", chat="Команда_1", topic="7")
    assert "Знайдено 5" in r, r[:300]

    # search_saved: word forms, the continuation hint, deleted and unsaved chats never shown
    r = await M.search_saved(query="акція", limit=5)
    assert "повідомлення 250 про акції" in r and "Знайдено 250, показано 1-5" in r, r[:400]
    assert f'(далі: older_than="{TEAM}/246")' in r, r[-300:]
    r = await M.search_saved(query="акція", limit=5, older_than=f"{TEAM}/246")
    assert "[" + f"{TEAM}/245]" in r and f"{TEAM}/241]" in r and f"{TEAM}/246]" not in r, r[:400]
    r = await M.search_saved(query="акція | повідомлення", limit=5)
    assert "(далі: offset=5)" in r, r[-200:]
    r = await M.search_saved(query="акція | повідомлення", limit=5, offset=5)
    assert "показано 6-10" in r, r[:300]
    await expect_error(M.search_saved(query=" | "), "немає слів")
    await expect_error(M.search_saved(query="акція", offset=5), "older_than")
    await expect_error(M.search_saved(query="акція | промо", older_than=f"{TEAM}/5"), "offset")
    r = await M.search_saved(query="акція", limit=5, older_than=f"{TEAM}/246")
    assert "Старших знайдено ще 245, показано наступні 5" in r, r[:300]
    # a collector that stands still is said in the answer: an old archive must not pass for a complete one
    assert "УВАГА" not in r, r[:300]
    await pool.execute("UPDATE state SET updated_at = now() - interval '1 hour' WHERE key = 'heartbeat'")
    r = await M.search_saved(query="акція", limit=1)
    assert r.startswith("УВАГА") and "повідомлення 250" in r, r[:300]
    await pool.execute("UPDATE state SET updated_at = now() WHERE key = 'heartbeat'")
    # context: whole blocks, the next-page hint, the roles legend
    r = await M.search_saved(query="акція", chat=str(TEAM), context=1, limit=3)
    assert "--- [250] ---" in r and "Ролі: Олена" in r and f'(далі: older_than="{TEAM}/248")' in r, r[-400:]
    # the owner as a sender
    await pool.execute("UPDATE messages SET out = true WHERE chat_id = $1 AND msg_id = 7", TEAM)
    r = await M.search_saved(sender="я", chat=str(TEAM))
    assert "[7]" in r and "Знайдено" not in r and "[8]" not in r, r[:300]
    r = await M.search_saved(query="годинники")
    assert "чужому" not in r and "видалене" not in r, r
    await expect_error(M.get_attachment(chat=str(TEAM), msg_id=302), "Telegram")   # not from the archive
    await expect_error(M.search_saved(query="годинники", chat="Чужий"), "не зберігається")

    # names with _ and %: matched as text, not as patterns
    r = await M.list_chats(query="да_1")
    assert "Команда_1" in r and r.startswith("Чатів: 1"), r
    assert "Нічого" in await M.list_chats(query="да%1")
    await expect_error(M.read_live(chat="777000"), "службові")

    # sql as agent_ro: the file views work, the tables do not
    r = await M.sql("SELECT sheet, row_num, cells[1], cells[2] FROM v_doc_rows WHERE lower(cells[1]) LIKE "
                    "'%годинник%' ORDER BY row_num LIMIT 3")
    assert "!!!\t3002\tГодинники\tТЦ Північ 0" in r, r
    # a file with no header found does not fail the query that takes all its columns
    sheets = await pool.fetchval("SELECT sheets FROM doc_files WHERE chat_id = $1 AND msg_id = 301", TEAM)
    await pool.execute("UPDATE doc_files SET sheets = jsonb_set(sheets, '{0,header}', 'null') WHERE chat_id = $1 AND msg_id = 301", TEAM)
    r = await M.sql("SELECT * FROM v_doc_rows WHERE sheet_no = 1 LIMIT 3")
    assert "Матриця Максим.xlsx" in r and "hdr" in r.split("\n")[0], r
    await pool.execute("UPDATE doc_files SET sheets = $2 WHERE chat_id = $1 AND msg_id = 301", TEAM, sheets)
    r = await M.sql("SELECT name, rows FROM v_files")
    assert "Матриця Максим.xlsx\t3042" in r and "s.csv" not in r
    r = await M.sql("SELECT sum(num(cells[4])), count(*) FROM v_doc_rows WHERE sheet = '!!!' AND row_num > header_row")
    assert "3080\t3040" in r, r
    r = await M.sql("SELECT dt('17.12.2026 10:00'), num('1 234,50'), num('81.67%'), num('abc')")
    assert "2026-12-17\t1234.50\t81.67\t" in r, r
    r = await M.sql("SELECT g FROM generate_series(1, 600) g")
    assert "показано перші 500 рядків" in r, r[-100:]
    t0 = asyncio.get_running_loop().time()
    r = await M.sql("SELECT repeat('1 ', 5000000) FROM generate_series(1, 3)")   # 30 MB: cut, not stuck on masking
    assert asyncio.get_running_loop().time() - t0 < 10 and len(r) < 20000, len(r)
    for view in ("v_messages", "v_doc_rows", "v_files"):
        assert "0" == (await M.sql(f"SELECT count(*) FROM {view} WHERE msg_id = 302")).split("\n")[1], view
    await expect_error(M.sql("SELECT * FROM doc_rows"), "permission denied")
    await expect_error(M.sql("SELECT * FROM messages"), "permission denied")
    await expect_error(M.sql("DELETE FROM decisions"), "")
    # the query cannot break out of the wrapper, take parameters or return 1000 columns
    await expect_error(M.sql("SELECT 1) q) s; SELECT (SELECT 1"), "")
    await expect_error(M.sql("SELECT $1::int"), "")
    await expect_error(M.sql("SELECT " + ", ".join(f"{i} AS c{i}" for i in range(70))), "")
    r = await M.sql("SELECT num('−5'), num('(1 234,50)'), num('12.'), dt('17.12.2026р')")
    assert "-5\t-1234.50\t12\t2026-12-17" in r, r
    r = await M.sql("SELECT num('1.234.567'), num('12,345,678'), num('1,5'), current_setting('TimeZone')")
    assert "1234567\t12345678\t1.5\tEurope/Kyiv" in r, r
    r = await M.sql("SELECT num('1,234.567'), num('1.234,567')")
    assert "1234.567\t1234.567" in r, r
    await expect_error(M.sql("SHOW timezone"), "SELECT")
    await expect_error(M.sql("EXPLAIN SELECT 1"), "SELECT")
    r = await M.sql("SELECT count(*) FROM v_doc_rows WHERE header_row IS NULL")
    assert "\n0" in r or "\t0" in r or r.strip().endswith("0"), r

    # an attachment-less message, and set_person on a person the directory knows only by id
    r = (await M.get_attachment(chat=str(TEAM), msg_id=5))[0]
    assert "немає вкладення" in r, r
    await expect_error(M.set_person("Олена", role="x"), "@username")
    await M.set_person("@igor", role="склад")
    assert await pool.fetchval("SELECT count(*) FROM directory WHERE person_id = 13") == 1
    assert await pool.fetchval("SELECT role || '/' || username FROM directory WHERE person_id = 13") == "склад/igor"
    assert "довідник, @igor оновлено: role=склад" in await pool.fetchval("SELECT text FROM audit ORDER BY id DESC LIMIT 1")
    # calls about a new person at once: one adds him, the others complete the entry. Eight, so that some do overlap
    await asyncio.gather(*(M.set_person("777", name="Нова", **{k: "каса"}) for k in ("role", "note") * 4))
    assert await pool.fetchval("SELECT role || '/' || note FROM directory WHERE person_id = 777") == "каса/каса"
    await pool.execute("DELETE FROM directory WHERE person_id = 777")
    # many agents about one group at once: nobody's change is lost, and none waits for another for good
    await M.set_people_group("Каса", "create")
    ids = [r[0] for r in await pool.fetch("INSERT INTO directory (person_id, name) SELECT g, 'Касир ' || g FROM generate_series(7001, 7008) g RETURNING person_id")]
    await asyncio.gather(*(M.set_people_group("каса", "add", people=[i]) for i in ids), *(M.set_person(str(i), role="касир", groups=["Каса"]) for i in ids))
    assert "Каса (8)" in await M.who("касир") and "людей: 8" in await M.set_people_group("Каса", "rename", to="Каси")
    await M.set_people_group("Каси", "delete")
    await pool.execute("DELETE FROM directory WHERE person_id > 7000")

    # decisions: the source is chat and msg_id together, and it must exist in a saved chat
    await expect_error(M.remember_decision("x", topic="t", msg_id=5), "разом")
    await expect_error(M.remember_decision("x", topic="t", chat=str(TEAM), msg_id=99999), "немає в архіві")
    assert "Записано" in await M.remember_decision("Ціни з 1.01", topic="ціни", chat=str(TEAM), msg_id=5)
    # digest items of chats that are not saved never show in sql
    await pool.execute("INSERT INTO items (chat_id, msg_id, kind, text) VALUES ($1, 1, 'task', 'чужа задача')", OTHER)
    assert "чужа" not in await M.sql("SELECT text FROM v_items")
    assert "Telegram" not in await M.list_chats()

    # the search index is the one search_saved can use
    async with pool.acquire() as con:
        await con.execute("SET enable_seqscan = off")
        plan = "\n".join(r[0] for r in await con.fetch(
            f"EXPLAIN SELECT 1 FROM messages m WHERE {M.SEARCH_DOC} ~ 'годинник'"))
        assert "messages_words_trgm" in plan, plan
        for word in ("companies", "met", "adding"):   # a choice of forms leaves it something to go by
            [[pattern]] = M.parse_query(word)[1]
            plan = "\n".join(r[0] for r in await con.fetch(f"EXPLAIN ANALYZE SELECT 1 FROM messages m WHERE {M.SEARCH_DOC} ~ '{pattern}'"))
            assert "messages_words_trgm" in plan and "Rows Removed by Index Recheck" not in plan, plan
    # those of the versions before are gone: each would be written to with every message
    assert [r[0] for r in await pool.fetch("SELECT indexname FROM pg_indexes WHERE schemaname = 'acc_1' AND indexname LIKE 'messages%trgm'")] == ["messages_words_trgm"]
    await pool.execute("UPDATE messages SET media = 'голосове', recognized = 'везіть бегемотика у Львів' WHERE chat_id = $1 AND msg_id = 5", TEAM)
    assert "розпізнано: везіть бегемотика" in await M.search_saved("бегемотик")
    assert "бегемотика" in await M.sql("SELECT recognized FROM v_messages WHERE recognized <> ''")

    # Postgres reads the patterns of a query the way Python does
    await pool.executemany("UPDATE messages SET text = $3 WHERE chat_id = $1 AND msg_id = $2", [
        (TEAM, 21, "Є в наявності, домовились минулого року"), (TEAM, 22, "Колеги, доброго ранку, який строк?"),
        (TEAM, 23, "набір «Лего» чорного кольору, об’єм 5 л, для екшн-камери"),
        (TEAM, 27, "The company met its supplier, who pays for shipping"), (TEAM, 28, "a companion, metal, a payment plane")])
    await pool.executemany("UPDATE messages SET media = $3 WHERE chat_id = $1 AND msg_id = $2", [
        (TEAM, 25, "файл: Нові_ціни_2026.xlsx"), (TEAM, 26, "файл: вітрина_фото.jpg")])
    for query, found in (("наявність", "[21]"), ("рік", "[21]"), ("лего", "[23]"), ("обєм", "[23]"), ("колір", "[23]"),
                         ("екшн-камера", "[23]"), ("ціна", "[25]"), ("фото", "[26]"),
                         ("companies", "[27]"), ("meeting", "[27]"), ("paid", "[27]"), ("shipped", "[27]"), ("companion", "[28]"), ("planes", "[28]")):
        r = await M.search_saved(query, chat=str(TEAM))
        assert "Знайдено 1," in r and found in r, (query, r)

    # a secret in a message is hidden in sql too
    await pool.execute("UPDATE messages SET text = E'оплата\\nкартка 4111 1111 1111 1111\\nпароль: qwerty123' "
                       "WHERE chat_id = $1 AND msg_id = 24", TEAM)
    r = await M.sql("SELECT text, ARRAY[text] FROM v_messages WHERE msg_id = 24")
    assert r.count("картка") == 2 and "4111" not in r and "qwerty123" not in r, r

    # a replaced file is parsed again; a deleted message takes its parsed rows with it
    await pool.execute("UPDATE messages SET media_size = media_size + 1 WHERE chat_id = $1 AND msg_id = 301", TEAM)
    assert await indexer.index_once(ipool, Path(MEDIA)) == 1
    await pool.execute("UPDATE messages SET deleted = true WHERE chat_id = $1 AND msg_id = 301", TEAM)
    await indexer.index_once(ipool, Path(MEDIA))
    assert await pool.fetchval("SELECT count(*) FROM doc_rows") == 0

    # waiting_for_me: a private chat where the other side spoke last; group mentions not answered in their topic
    assert "Нічого не чекає" in await M.waiting_for_me()
    await pool.executemany(
        "INSERT INTO messages (chat_id, msg_id, date, sender_id, sender_name, text, out, mentioned, topic_id) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)", [
            (PERSON, 1, NOW - timedelta(minutes=60), PERSON, "Тарас", "старе питання", False, False, None),
            (PERSON, 2, NOW - timedelta(minutes=50), None, None, "відповів", True, False, None),
            (PERSON, 3, NOW - timedelta(minutes=10), PERSON, "Тарас", "коли буде звіт?", False, False, None),
            (TEAM, 400, NOW - timedelta(minutes=20), 12, "Максим", "глянь логістику", False, True, 7),
            (TEAM, 401, NOW - timedelta(minutes=15), 12, "Максим", "і ціни", False, True, None),
            (TEAM, 402, NOW - timedelta(minutes=12), None, None, "ціни ок", True, False, None)])
    r = await M.waiting_for_me()
    assert "коли буде звіт" in r and "старе питання" not in r, r
    assert "глянь логістику" in r and "і ціни" not in r, r
    assert "чатів 2" in r, r
    await asyncio.gather(*list(M._LOG_TASKS))   # the log keeps the order of the calls
    r = await M.waiting_for_me(chat=PERSON)
    assert "Команда_1" not in r and "коли буде звіт" in r, r

    # every tool call is logged, failures too; the agent can read the log through sql
    assert "картка" in await M.get_message(chat=str(TEAM), msg_id=24)
    assert "склад" in await M.who("Ігор") and "Ціни з 1.01" in await M.find_decisions("ціна")
    await asyncio.sleep(0.3)
    n = await pool.fetchval("SELECT count(*) FROM tool_calls")
    assert n > 20, n
    assert await pool.fetchval("SELECT count(*) FROM tool_calls WHERE tool = 'remember_decision' AND error LIKE "
                               "'%немає в архіві%'") >= 1
    assert await pool.fetchval("SELECT args->>'chat' FROM tool_calls WHERE tool = 'waiting_for_me' "
                               "ORDER BY id DESC LIMIT 1") == str(PERSON)
    assert "waiting_for_me" in await M.sql("SELECT tool, count(*) FROM v_tool_calls GROUP BY 1")
    # the log keeps service lines only, never message text
    assert await pool.fetchval("SELECT count(*) FROM tool_calls WHERE head LIKE '%коли буде звіт%' "
                               "OR tail LIKE '%коли буде звіт%' OR head LIKE '%про акції%' OR tail LIKE '%про акції%' "
                               "OR tail LIKE '%Північ%' OR head LIKE '%Північ%'") == 0
    # an answer that is text of messages, files or people leaves no line of itself at all
    for name in ("get_message", "get_attachment", "sql", "who", "find_decisions"):
        rows = await pool.fetch("SELECT head, tail FROM tool_calls WHERE tool = $1 AND error IS NULL", name)
        assert rows and all(r["head"] is None and r["tail"] is None for r in rows), (name, rows)
    head = await pool.fetchval("SELECT head FROM tool_calls WHERE tool = 'waiting_for_me' AND chars > 100 "
                               "ORDER BY id LIMIT 1")
    assert head.startswith("Чекає твоєї відповіді"), head

    # retention: files and their rows go after RETENTION_DAYS, the text stays until TEXT_RETENTION_DAYS
    from reader.collect import Collector
    old = datetime.now(timezone.utc) - timedelta(days=200)
    with open(f"{MEDIA}/{TEAM}/500.xlsx", "wb") as f:
        f.write(data := xlsx())
    await pool.execute(
        "INSERT INTO messages (chat_id, msg_id, date, sender_name, text, media, media_kind, media_size, media_status, "
        "media_path, media_name) VALUES ($1, 500, $2, 'Максим', 'стара матриця', 'файл: old.xlsx', 'doc', $3, 'stored', "
        "$4, 'old.xlsx'), ($1, 501, $5, 'Максим', 'дуже старе', NULL, NULL, NULL, NULL, NULL, NULL)",
        TEAM, old, len(data), f"{TEAM}/500.xlsx", datetime.now(timezone.utc) - timedelta(days=400))
    await indexer.index_once(ipool, Path(MEDIA))
    assert await pool.fetchval("SELECT count(*) FROM doc_rows WHERE msg_id = 500") > 0
    col = Collector.__new__(Collector)
    col.pool = pool
    common.cfg.media_dir = MEDIA   # as run_collector does
    await col.cleanup()
    common.cfg.media_dir = ""
    r = await pool.fetchrow("SELECT text, media_status, media_path FROM messages WHERE chat_id = $1 AND msg_id = 500",
                            TEAM)
    assert r["text"] == "стара матриця" and r["media_status"] == "expired" and r["media_path"] is None, r
    assert not os.path.exists(f"{MEDIA}/{TEAM}/500.xlsx")
    assert await pool.fetchval("SELECT count(*) FROM doc_files WHERE msg_id = 500") == 0
    assert await pool.fetchval("SELECT count(*) FROM messages WHERE msg_id = 501") == 0
    assert "стара матриця" in await M.search_saved("стара матриця")

    # a raised BACKFILL_DAYS goes on from the oldest message still stored, not from the first backfill's end
    from reader import collect
    await pool.execute("UPDATE chats SET synced_msg_id = 500, backfill_low = 0, backfill_done = true WHERE id = $1",
                       TEAM)
    await pool.execute("INSERT INTO state (key, value) VALUES ('backfill:days', '90'), ('backfill:content', '1') "
                       "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value")
    await collect.extend_backfill(pool)
    r = await pool.fetchrow("SELECT backfill_low, backfill_done FROM chats WHERE id = $1", TEAM)
    assert r["backfill_done"] is False and r["backfill_low"] == await pool.fetchval(
        "SELECT min(msg_id) FROM messages WHERE chat_id = $1", TEAM), dict(r)
    print("integration checks passed")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
