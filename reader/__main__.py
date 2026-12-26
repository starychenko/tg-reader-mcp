# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""python -m reader <command>

login                        interactive login (the owner types everything), writes the session files
collect                      collector: one child process per account (container "collector", has the session)
collect-account <id>         the collector of one account (started by collect)
connect                      signing in to Telegram from the panel (container "connector", public key only)
service                      digest schedule (container "digest", has bot token and API key)
notify                       urgent alerts by the bot (container "notifier", has the bot token only)
admin                        web panel: state and which chats are saved (container "admin", no session, no texts)
recognize                    voice messages and photos as text (container "recognizer", no session, no texts)
courier                      what an app that asks to be connected says of itself, and telling the apps that wait for it that there
                             is a new message (container "courier", nothing but the way out)
index                        attachments as rows for search and sql (container "indexer", no session)
status                       chats of the folder, message counts, heartbeat, open items
keygen [--dir /secrets]      key pair for sealed secrets: master.key (private, copy offline) and master.pub; with
                             master.key alone: master.pub from it
digest [--dry] [--hours N]   build a digest now (--dry: print, do not send or save items)
migrate [--check]            move the single-owner database into u_1 and acc_1 (--check: exit 3 if it is needed)
"""
import argparse
import asyncio
import logging
import signal
import sys

from .common import connect_db, get_state, setup_logging
from .lang import tr


async def cmd_status(_args) -> None:
    pool = await connect_db()
    rows = await pool.fetch(
        """SELECT c.id, c.title, c.synced_msg_id, count(m.*) AS n, max(m.date) AS last
           FROM chats c LEFT JOIN messages m ON m.chat_id = c.id WHERE c.enabled GROUP BY c.id ORDER BY c.title""")
    for r in rows:
        print(f"{r['id']:>16}  {r['n']:>6}  {r['last']}  {r['title']}")
    alerts = await pool.fetch("SELECT key FROM state WHERE key LIKE 'alert:collector%' ORDER BY key")   # one per kind
    for key in ("heartbeat", "failing", *(r["key"] for r in alerts), "alert:sent"):
        st = await get_state(pool, key)
        print(f"{key}: {st['value'] if st else None}")
    print("open items:", await pool.fetchval("SELECT count(*) FROM items WHERE status = 'open'"))
    print("last digest:", await pool.fetchval("SELECT max(created_at) FROM digests WHERE sent"))


async def cmd_collect(_args) -> None:
    from .supervisor import supervise
    await supervise()


async def cmd_collect_account(args) -> None:
    from .collect import run_collector
    task = asyncio.current_task()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)   # the supervisor stops us
    try:
        await run_collector(args.id)
    except asyncio.CancelledError:
        logging.getLogger("collect").info("account %s stopped", args.id)


async def cmd_login(_args) -> None:
    from .collect import login
    await login()


async def cmd_connect(_args) -> None:
    from .connector import run_connector
    await run_connector()


async def cmd_service(_args) -> None:
    from .digest import run_service
    await run_service(await connect_db())


async def cmd_notify(_args) -> None:
    from .accounts import Pools
    from .config import cfg
    from .notify import run_notifier
    await run_notifier(await connect_db(), Pools(cfg.database_url, 1))


async def cmd_index(_args) -> None:
    from .indexer import run_indexer
    await run_indexer()


async def cmd_recognize(_args) -> None:
    from .recognizer import run_recognizer
    await run_recognizer()


async def cmd_courier(_args) -> None:
    from .courier import run_courier
    await run_courier()


async def cmd_admin(_args) -> None:
    from .admin import run_admin
    await run_admin()


async def cmd_keygen(args) -> int:
    from pathlib import Path
    from .crypto import CryptoError, generate_keypair, restore_public
    if generate_keypair(Path(args.dir)):
        print(tr(f"Made {args.dir}/master.key (private, mode 600) and {args.dir}/master.pub (public).",
                 f"Створено {args.dir}/master.key (закритий, права 600) і {args.dir}/master.pub (відкритий)."))
        print(tr("Copy master.key to a safe place offline: without it the sealed secrets cannot be opened again.",
                 "Скопіюйте master.key у безпечне місце офлайн: без нього запечатані секрети не відновити."))
        return 0
    try:
        restored = restore_public(Path(args.dir))
    except CryptoError:
        print(tr(f"There is no {args.dir}/master.pub, and it could not be made again: {args.dir}/master.key cannot be read or "
                 "is damaged.",
                 f"{args.dir}/master.pub немає, і відновити його не вдалося: {args.dir}/master.key не читається або "
                 "пошкоджений."))
        return 1
    if restored:
        print(tr(f"{args.dir}/master.pub is made again from {args.dir}/master.key, the key itself is as it was.",
                 f"{args.dir}/master.pub відновлено з {args.dir}/master.key, сам ключ не змінено."))
    else:
        print(tr(f"{args.dir}/master.key is already there, nothing is changed.",
                 f"{args.dir}/master.key уже є, нічого не змінено."))
    return 0


async def cmd_digest(args) -> None:
    from .digest import run_digest
    print(await run_digest(await connect_db(), dry=args.dry, hours=args.hours))


async def cmd_migrate(args) -> int:
    import asyncpg
    from . import migrate, schema
    from .config import cfg
    con = await asyncpg.connect(cfg.database_url)
    try:
        if args.check:
            need = await schema.pending(con)
            print(tr("A migration is needed: python -m reader migrate",
                     "Потрібна міграція: python -m reader migrate") if need else tr("No migration is needed.",
                                                                                "Міграція не потрібна."))
            return 3 if need else 0
        try:
            report = await migrate.migrate(con)
        except asyncpg.LockNotAvailableError:
            print(tr("The tables are in use by the services: stop them and run the migration again. Nothing is changed.",
                     "Таблиці зайняті сервісами: зупиніть їх і запустіть міграцію знову. Нічого не змінено."))
            return 1
        except (migrate.MigrationError, asyncpg.PostgresError) as e:
            print(tr(f"The migration failed, nothing is changed: {e}", f"Міграція не вдалася, нічого не змінено: {e}"))
            return 1
    finally:
        await con.close()
    print(migrate.describe(report))
    return 0


def main() -> None:
    setup_logging()
    p = argparse.ArgumentParser(prog="reader")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("login", "collect", "service", "status", "notify", "index", "admin", "recognize", "connect", "courier"):
        sub.add_parser(name)
    d = sub.add_parser("digest")
    d.add_argument("--dry", action="store_true")
    d.add_argument("--hours", type=float)
    k = sub.add_parser("keygen")
    k.add_argument("--dir", default="/secrets")
    a = sub.add_parser("collect-account")
    a.add_argument("id", type=int)
    m = sub.add_parser("migrate")
    m.add_argument("--check", action="store_true")
    args = p.parse_args()
    fn = {"login": cmd_login, "collect": cmd_collect, "service": cmd_service, "status": cmd_status,
          "digest": cmd_digest, "notify": cmd_notify, "index": cmd_index, "admin": cmd_admin, "recognize": cmd_recognize,
          "connect": cmd_connect, "courier": cmd_courier, "keygen": cmd_keygen, "migrate": cmd_migrate,
          "collect-account": cmd_collect_account}[args.cmd]
    try:
        code = asyncio.run(fn(args))
    except KeyboardInterrupt:
        sys.exit(130)
    if code:
        sys.exit(code)


if __name__ == "__main__":
    main()
