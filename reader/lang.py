# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The language of what the agent reads, of the panel and of what the bot writes to the owner: AGENT_LANG, English or Ukrainian.

Both texts stand side by side where they are used, tr(<English>, <Ukrainian>): each is a whole sentence with its own word
order, and a value left out of one of them is seen at once (tests/texts.py checks it). The pages of the panel have the same tr()
in panel/src/lib/lang.ts and are told the language by admin.load_pages(). Read once, at the start: the descriptions of the tools
are made then."""
from .config import cfg


def tr(en: str, uk: str) -> str:
    return uk if cfg.lang == "uk" else en


# where the owner does what an agent cannot: in the panel, or, in the light edition, which has none, with a command
SIGN_IN = tr("with the command tg-reader-mcp login in a terminal", "командою tg-reader-mcp login у терміналі") if cfg.lite else \
    tr("in the panel", "в панелі")
OPENING = tr("with the command tg-reader-mcp open in a terminal", "командою tg-reader-mcp open у терміналі") if cfg.lite else \
    tr("in the panel", "в панелі")
CLOSING = tr("with the command tg-reader-mcp close in a terminal", "командою tg-reader-mcp close у терміналі") if cfg.lite else \
    tr("in the panel", "у панелі")
CHOOSING = tr("with the command tg-reader-mcp choose in a terminal", "командою tg-reader-mcp choose у терміналі") if cfg.lite else \
    tr("in the panel", "у панелі")
ANSWER_AT = tr("The owner answers with the command tg-reader-mcp approve in a terminal", "Власник відповідає командою tg-reader-mcp approve у терміналі") if cfg.lite else \
    tr("The bot has told the owner of it; they answer in the panel, on its page for the agent", "Бот сказав про це власнику; відповідає він в адмінці, на сторінці \"Агент\"")
ALLOWING = tr("with the commands tg-reader-mcp writes and allow in a terminal", "командами tg-reader-mcp writes і allow у терміналі") if cfg.lite else \
    tr("in the panel", "у панелі")
STATE = tr("with the command tg-reader-mcp status in a terminal", "командою tg-reader-mcp status у терміналі") if cfg.lite else \
    tr("in the panel", "у панелі")
