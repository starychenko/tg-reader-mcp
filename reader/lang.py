# Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
"""The language of what the agent reads, of the panel and of what the bot writes to the owner: AGENT_LANG, English or Ukrainian.

Both texts stand side by side where they are used, tr(<English>, <Ukrainian>): each is a whole sentence with its own word
order, and a value left out of one of them is seen at once (tests/texts.py checks it). The pages of the panel have the same tr()
in panel/src/lib/lang.ts and are told the language by admin.load_pages(). Read once, at the start: the descriptions of the tools
are made then."""
from .config import cfg

if cfg.lite:
    from .lite.home import RUN
else:   # nor does the child of parse_file.py come here: it is told of no folder of the user, and without one home.py fails on Windows
    RUN = ""


def tr(en: str, uk: str) -> str:
    return uk if cfg.lang == "uk" else en


# where the owner does what an agent cannot: in the panel, or, in the light edition, which has none, with a command
SIGN_IN = tr(f"with the command {RUN} setup in a terminal", f"командою {RUN} setup у терміналі") if cfg.lite else \
    tr("in the panel", "в панелі")
OPENING = tr(f"with the command {RUN} open in a terminal", f"командою {RUN} open у терміналі") if cfg.lite else \
    tr("in the panel", "в панелі")
CLOSING = tr(f"with the command {RUN} close in a terminal", f"командою {RUN} close у терміналі") if cfg.lite else \
    tr("in the panel", "у панелі")
CHOOSING = tr(f"with the command {RUN} choose in a terminal", f"командою {RUN} choose у терміналі") if cfg.lite else \
    tr("in the panel", "у панелі")
ANSWER_AT = tr(f"The owner answers with the command {RUN} approve in a terminal", f"Власник відповідає командою {RUN} approve у терміналі") if cfg.lite else \
    tr("The bot has told the owner of it; they answer in the panel, on its page for the agent", "Бот сказав про це власнику; відповідає він в адмінці, на сторінці \"Агент\"")
ALLOWING = tr(f"with the commands {RUN} writes and allow in a terminal", f"командами {RUN} writes і allow у терміналі") if cfg.lite else \
    tr("in the panel", "у панелі")
STATE = tr(f"with the command {RUN} status in a terminal", f"командою {RUN} status у терміналі") if cfg.lite else \
    tr("in the panel", "у панелі")
