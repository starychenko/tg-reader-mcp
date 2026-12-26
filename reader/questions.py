# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""What waits for the owner's yes (confirm.py), told to him by the bot at once: the whole of what would be done and the way to the panel.

With BOT_BUTTONS=1 he answers right there. Only for a bot nobody else listens to: Telegram gives each press to one listener, so a bot
shared with another program would lose its messages here and ours there. A press counts when it is the owner's own and under the very
message that asked; a text is never an answer."""
import asyncio
import html
import logging
import re
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx

from . import confirm, settings
from .config import cfg
from .digest import Taken, bot, defang, unlinked
from .lang import tr

log = logging.getLogger("questions")
LOOK = 3.0      # seconds between two looks for new requests
SHOW = 15.0     # seconds to wait for what comes of a yes, to show it under the question
POLL = 25       # seconds Telegram keeps a request for presses open
MOST = 4000     # characters: Telegram takes 4096
PRESSED = re.compile(r"(ok|no):(\d{1,18}):(\d{1,18})")


def _text(r) -> tuple[str, bool]:
    """The addresses too, whole, though none can be pressed: he says yes to them as well. False: it did not fit, and is not for a button."""
    what = unlinked(confirm.text(r))
    whole = len(what) <= MOST - 200   # the rest is for what is said around it
    what = html.escape(what if whole else what[:MOST - 200] + "…")
    return tr(f"<b>The agent asks for your confirmation</b>, #{r['id']}\n\n{what}", f"<b>Агент просить підтвердження</b>, #{r['id']}\n\n{what}"), whole


def _buttons(user_id: int, request_id: int) -> dict:
    return {"reply_markup": {"inline_keyboard": [[{"text": tr("Confirm", "Підтвердити"), "callback_data": f"ok:{user_id}:{request_id}"},
                                                  {"text": tr("Decline", "Відхилити"), "callback_data": f"no:{user_id}:{request_id}"}]]}}


def _panel() -> str:
    return "\n\n" + tr("Answer in the panel: ", "Відповісти в адмінці: ") + f"{cfg.admin_origin}/#agent" if cfg.admin_origin else ""


async def tell(pools) -> bool:
    """Each request once; one that could not be sent goes with a later look, and does not hold the others. False: there is such a one."""
    from .notify import quiet
    done = True
    for user_id, a in {a.user_id: a for a in await pools.all()}.items():   # the requests and the quiet hours are the user's
        pool = await pools.get(a)
        for r in await pool.fetch(f"SELECT id, kind, payload FROM requests WHERE told_at IS NULL AND {confirm.OPEN} ORDER BY id"):
            text, whole = _text(r)
            try:
                sent = await bot("sendMessage", chat_id=cfg.owner_id, text=text + _panel(), parse_mode="HTML", link_preview_options={"is_disabled": True},
                                 disable_notification=quiet(datetime.now(ZoneInfo(cfg.tz)), await settings.values(pool)),
                                 **(_buttons(user_id, r["id"]) if cfg.bot_buttons and whole else {}))
            except RuntimeError as e:
                if isinstance(e, Taken) or not str(e).startswith("Bot API 400"):   # it is not about this one
                    raise
                log.warning("request %s is not told: %s", r["id"], e)
                done = False
                continue
            await pool.execute("UPDATE requests SET told_at = $2, bot_msg_id = $3 WHERE id = $1", r["id"], datetime.now(timezone.utc), sent["message_id"])
    return done


async def pressed(pools, update: dict) -> None:
    q = update.get("callback_query") or {}
    m, under = PRESSED.fullmatch(q.get("data") or ""), (q.get("message") or {}).get("message_id")
    if not m or not under or (q.get("from") or {}).get("id") != cfg.owner_id:
        return
    user_id, n = int(m[2]), int(m[3])
    accs = [a for a in await pools.all() if a.user_id == user_id]
    r = await (await pools.user(user_id)).fetchrow("SELECT id, account_id, kind, payload FROM requests WHERE id = $1 AND bot_msg_id = $2", n, under) if accs else None
    a = next((a for a in accs if r and a.id == r["account_id"]), None)
    old = bool(accs) and r is None   # told twice, when the answer to the first sending was lost, or deleted with what was saved of the chat
    why = tr("This question is no longer valid: see the newer one or the panel.", "Це питання вже не чинне: дивись новіше або в панелі.") if old else \
        tr("The account is turned off: connect it again in the panel first.", "Акаунт вимкнено: спершу підключи його знову в адмінці.")

    async def show(text: str, **more) -> None:
        await bot("editMessageText", chat_id=cfg.owner_id, message_id=under, text=text, parse_mode="HTML", link_preview_options={"is_disabled": True}, **more)
    try:
        await bot("answerCallbackQuery", callback_query_id=q["id"], **({"text": why, "show_alert": True} if a is None else {}))
    except RuntimeError as e:
        if "query is too old" not in str(e):
            raise
        if a is not None:   # pressed while nobody listened: the yes is about another moment
            await show(f"{_text(r)[0]}\n\n<b>{tr('Pressed too long ago. Press once more, if it is still right.', 'Натиснуто надто давно. Натисни ще раз, якщо це досі треба.')}</b>",
                       **_buttons(user_id, n))
        return
    if old:
        await bot("editMessageReplyMarkup", chat_id=cfg.owner_id, message_id=under)   # without the buttons
    if a is None:
        return
    pool = await pools.get(a)
    async with pool.acquire() as con, con.transaction():
        await confirm.decide(con, n, m[1] == "ok", "bot")
    _, how = await confirm.outcome(pool, n, SHOW)
    await show(f"{_text(r)[0]}\n\n<b>{html.escape(defang(how))}</b>")


async def tidy(pools) -> None:
    """Of the accounts whose collector is not there to do it."""
    for a in {a.user_id: a for a in await pools.all()}.values():
        await confirm.tidy(await pools.get(a))


async def listen(pools) -> None:
    """Presses of the buttons, for as long as nobody else listens to this bot."""
    offset = 0
    while True:
        try:
            for u in await bot("getUpdates", offset=offset, timeout=POLL, allowed_updates=[]):   # all the usual ones: Telegram remembers a narrower choice, for the next program of this bot too
                offset = u["update_id"] + 1
                try:
                    await pressed(pools, u)
                except Exception:  # noqa: BLE001 - the next one is another question
                    log.exception("an answer")
        except Taken:
            log.error("another program listens to this bot: BOT_BUTTONS needs a bot of its own. The buttons are off, answers are given in the panel")
            cfg.bot_buttons = False
            return
        except (httpx.HTTPError, RuntimeError) as e:
            log.warning("presses: %s", e if isinstance(e, RuntimeError) else type(e).__name__)
            await asyncio.sleep(10)


async def run(pools) -> None:
    listening, tidied = asyncio.create_task(listen(pools)) if cfg.bot_buttons else None, 0.0
    try:
        while True:
            try:
                if time.monotonic() - tidied > 60:
                    tidied = time.monotonic()
                    await tidy(pools)
                if not await tell(pools):
                    await asyncio.sleep(30)
            except Exception as e:  # noqa: BLE001 - the loop never dies
                log.warning("not told: %s", e if isinstance(e, RuntimeError) else type(e).__name__)
                await asyncio.sleep(30)
            await asyncio.sleep(LOOK)
    finally:
        if listening:
            listening.cancel()
