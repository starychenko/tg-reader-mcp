# Unofficial Telegram MCP

<!-- mcp-name: io.github.starychenko/tg-reader-mcp -->

[Українською](https://github.com/starychenko/tg-reader-mcp/blob/main/README.uk.md)

**Unofficial Telegram MCP** is an [MCP](https://modelcontextprotocol.io) server that lets an AI agent (Claude, Codex, Cursor and
other MCP clients) read your own Telegram: search and read chats, open files, count things in spreadsheets people sent you. The
program and the repository are called `tg-reader-mcp`.

Out of the box it only reads. If you turn that on, the agent also leaves you drafts and notes and keeps your folders in order, and one
step further it writes to people, only when you ask for it: at once in the chats you choose for that, and in any other after you have
confirmed that very text. What it sees at all is up to you too: every chat but those you close, or only the ones you choose.

It signs in as **you**, not as a bot, and keeps an archive of the chats you choose, so the agent searches months of messages at
once instead of paging through Telegram.

This is an unofficial program on the Telegram API; Telegram has no part in it.

<img src="https://raw.githubusercontent.com/starychenko/tg-reader-mcp/main/docs/images/chats.png" width="100%" alt="The web panel, page of chats: which ones are saved, how much of each, where the agent writes at once">

*The web panel of the server edition. All the people and chats in the pictures are made up.*

There are two editions of the same code:

| | Light | Server |
|---|---|---|
| Runs on | your computer: Windows, macOS, Linux | a Linux server with Docker Compose |
| Consists of | one program and a SQLite file | eleven containers with Postgres |
| Reads new messages | while an agent (or `serve`) is running, and catches up after a break | all the time |
| The agent's 38 tools, 29 of them while writing is off | the same | the same |
| Clients | Claude Code, Claude Desktop, Cursor and Codex are connected by one command, others by hand | any, by the address and a token; ChatGPT, Claude and others also by OAuth |
| You confirm what the agent asks for | in the AI client itself, if it can ask you, or in a terminal | in the web panel, or by a button of the bot |
| Telegram accounts | one per folder | several |
| Voice messages as text | through Telegram Premium or your own key | by your own key |
| Photos as text, web panel, bot with urgent messages, daily digest, new messages that wake an app | no | yes |

## Light edition: start in five minutes

1. Get your own `api_id` and `api_hash` at [my.telegram.org/apps](https://my.telegram.org/apps) (any name and platform).
2. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), which brings Python along, and [Git](https://git-scm.com/downloads).
   Then run this in a terminal of your own, not through an agent:

   ```bash
   uvx --from git+https://github.com/starychenko/tg-reader-mcp tg-reader-mcp setup
   ```
   It installs the program, signs you in by a QR code (`--phone`: by the number and a code), asks which folders of Telegram to save and
   whether agents see all your chats or only those of the folders you name, and connects Claude Code, Claude Desktop, Cursor and Codex: those
   that are on this computer, each only after your yes.
3. Restart the client and ask: "What in Telegram is waiting for my answer?"

Without Git, put `https://github.com/starychenko/tg-reader-mcp/archive/refs/heads/main.zip` in the place of `git+https://...`. For any other
client `tg-reader-mcp connect` prints the settings. If the terminal does not find `tg-reader-mcp`, run `uv tool update-shell` and open a new one.

To close or choose single chats before an agent sees anything, answer "no" about every client and run `tg-reader-mcp serve` for a minute: the
list of chats is read when the program connects. Then `close` or `choose` them and connect the clients with `tg-reader-mcp setup`.

The client starts the program itself. The latest messages come first, the last 90 days within minutes to hours, depending on how
much there is; until then the agent is told that the history is still being read. Any chat can be read live at once.

| Command | What it does |
|---|---|
| `tg-reader-mcp setup` | connect the clients that have come since; `--remove`: take the program out of them |
| `tg-reader-mcp status` | what is saved, what is wrong, what the agents changed last |
| `tg-reader-mcp folders` | choose again which folders are saved |
| `tg-reader-mcp close "Family"` | close a chat to the agent, in the archive and live; `--delete`: and delete what is saved of it |
| `tg-reader-mcp open "Family"` | open it again |
| `tg-reader-mcp sees chosen` | agents see only the chats you have chosen; `sees all`: all but the closed ones again; without a word it shows how it is |
| `tg-reader-mcp choose "Team"` | choose a chat for agents to see, `--folder "Work"`: a folder with all that is in it, `--no`: not any more |
| `tg-reader-mcp writes self` | what agents may do in Telegram: `off`, `self` or `send`, see [below](#writing-in-telegram); without a level it shows the present one |
| `tg-reader-mcp allow "Team"` | let agents write in this chat at once, `--no`: not any more; without a chat it lists such chats |
| `tg-reader-mcp voice telegram` | voice messages and video notes as text: `telegram`, `elevenlabs`, `openai`, `groq` or `off`, see [recognition](https://github.com/starychenko/tg-reader-mcp/blob/main/docs/recognition.md#the-light-edition) |
| `tg-reader-mcp approve` | answer what agents ask you to confirm |
| `tg-reader-mcp serve` | the server over HTTP on 127.0.0.1 with a bearer token; keeps reading while no client is open |

Everything is in `~/.tg-reader` (on Windows `%USERPROFILE%\.tg-reader`): `settings.env`, the session of Telegram, the database
and the files. In `settings.env` you can change `AGENT_LANG` (`en` or `uk`), `TZ_NAME`, `BACKFILL_DAYS` (90), `TEXT_RETENTION_DAYS`
(365), `RETENTION_DAYS` of files (90), `MEDIA_MAX_GB` (2) and `MEDIA_MAX_MB` (20); restart the AI client after that.
For a second account set `TG_READER_HOME` to another folder and run `setup` with it: in the clients it gets the folder and a name of
its own. A file the agent is to send goes into `~/.tg-reader/outbox`: put it there and name it.

Before an update or a removal close the AI clients and `serve`, on any system: a new version changes the database, and Windows
does not replace a program that is running at all.

- To update: the line of step 2 again. What was installed from the archive:
  `uv tool install --force --refresh-package tg-reader-mcp <the same address>`; what you installed with `uv tool install git+...`
  yourself: `uv tool upgrade tg-reader-mcp`.
- To remove: `tg-reader-mcp setup --remove`, `uv tool uninstall tg-reader-mcp`, delete the folder and end the session "Reader" in Telegram,
  Settings > Devices.

The tools, their answers, the commands, the panel, the bot and the digest are in English or Ukrainian (`AGENT_LANG`), times are in your own
time zone (`TZ_NAME`). The documents are in both languages. The search knows the word forms of English, Ukrainian and Russian: "company" finds
"companies", "paid" finds "pay". Words of other languages are found as they are written, inside longer words too.

## What the agent can do

| Task | Tools |
|---|---|
| Find messages in the archive: word forms, "or", exact phrases, context around a hit | `search_saved`, `read_saved`, `get_message` |
| Any chat or one topic of a forum, the whole history, straight from Telegram | `search_live`, `read_live` |
| All of Telegram: public channels, groups, bots and posts, with what tells a live channel from an empty or a fake one | `search_telegram` |
| What is waiting for my answer, what I have not read yet | `waiting_for_me`, `read_unread` |
| Excel, CSV, Word, PDF and text as rows with numbers and column letters; photos and scans as images | `get_attachment` |
| Search inside all the files of the archive | `search_files` |
| Counting and summaries, also over tables from chats | `sql` (read-only views) |
| Who is who: roles, groups of people, the owner's team | `who`, `set_person`, `set_people_group` |
| Memory of decisions with a link to the message they come from | `remember_decision`, `find_decisions`, `update_decision` |
| Which chats are saved | `list_chats`, `chat_rules`, `save_chat`, `exclude_chat`, `reset_chat`, `delete_saved`, `close_chat` |
| The service itself: its state, its settings | `service_status`, `get_settings`, `change_settings` |
| What agents have changed, and to put it back | `changes`, `undo_change` |
| For you alone: a note to Saved Messages, a draft in a chat, folders, archive, sound | `note_to_self`, `save_draft`, `organize_chat`, `forward_message` |
| For others, at once in the chats you choose, elsewhere once you have confirmed it: send (with formatting and a file if need be), reply, forward, edit, react; a deletion always waits for you | `send_message`, `forward_message`, `change_message` |
| Send later, up to a year ahead, and see, change or cancel what waits for its time | `send_message`, `scheduled_messages`, `change_scheduled` |
| Mark a chat as read, only in the chats you choose | `mark_read` |

<details>
<summary>All 38 tools, a line for each</summary>

| Tool | What it does |
|---|---|
| `list_chats` | Chats with their type, folders and whether they are saved |
| `search_saved` | Search the archive: word forms, "or", exact phrases, a period, an author |
| `read_saved` | Read a saved chat, or one topic of a forum, in order |
| `search_live` | Search right in Telegram: any chat, the whole history, only photos, files, links or voice messages if you like |
| `read_live` | Read any chat right from Telegram |
| `search_telegram` | Search in all of Telegram: channels, groups, bots, people, posts, similar channels |
| `get_message` | One message in full: links under words, the quote, reactions, a poll |
| `waiting_for_me` | Who is waiting for your answer |
| `read_unread` | What you have not read yet; nothing is marked as read |
| `get_attachment` | A photo as an image; Excel, CSV, Word, PDF and text as rows |
| `search_files` | Search inside all the files of the archive |
| `sql` | Any read-only `SELECT` over the archive, for counts and summaries |
| `who` | The directory of people: role, groups, your team |
| `set_person` | Add a person or change the entry |
| `set_people_group` | Groups of people: create, rename, merge, delete |
| `remember_decision` | Write down an agreement with a link to its message |
| `find_decisions` | Find what was agreed |
| `update_decision` | Mark an agreement as replaced or cancelled |
| `chat_rules` | What is being saved and by which rule |
| `save_chat` | Start saving a chat |
| `exclude_chat` | Stop saving a chat |
| `reset_chat` | Let the folders decide again |
| `delete_saved` | Delete what is saved of a chat, once you have confirmed it |
| `close_chat` | Close a chat to agents; only you can open it again |
| `service_status` | What works, how much is saved, the backup, what recognition has cost |
| `get_settings` | Settings with their limits |
| `change_settings` | Change them; what costs money or deletes data waits for you |
| `changes` | What agents have changed, and how the requests ended |
| `undo_change` | Put one change back |

These 9 appear once you allow [writing](#writing-in-telegram):

| Tool | Level | What it does |
|---|---|---|
| `note_to_self` | `self` | A note in your Saved Messages |
| `save_draft` | `self` | A draft in a chat: you look at it and send it yourself |
| `organize_chat` | `self` | Put a chat in a folder or in the archive, turn its sound off |
| `forward_message` | `self`, to others `send` | Forward to yourself or, with `send`, to a chat |
| `send_message` | `send` | Send or answer, now or at a set time, with formatting and a file if need be |
| `change_message` | `send` | Edit or delete your own message, react to any |
| `scheduled_messages` | `send` | What waits for its time in a chat |
| `change_scheduled` | `send` | Change the text or the time of such a message, or cancel it |
| `mark_read` | `send` | Mark a chat as read, only where the agent writes at once |

</details>

Voice messages and video notes can be turned into text and are then found like any other. That is off until you turn it on: in the
light edition with `tg-reader-mcp voice`, through Telegram Premium or your own key of ElevenLabs, OpenAI or Groq; on the server by adding
such a key in the panel, where Claude can read photos too.

On the server you also get a web panel (which chats the agent sees and which are saved, what it asks and what it has changed, decisions,
people, accounts, settings) and a bot that tells you about urgent messages, problems, requests of the agent and every change it makes to
your data. Several Telegram accounts of one owner work side by side.

ChatGPT, Claude and other apps can connect to the server by OAuth, without the common token: you allow each of them in the panel and revoke it
there. A new message in the chats you choose can wake such an app. It is told which message is new, not what is in it. As long as an app can be
woken, and for a day after, each message it writes waits for your yes, whatever the chat. Connecting and waking are built to the published pages
of OpenAI and Anthropic and a draft of MCP, and not tried with the real ChatGPT and Claude yet.

## The web panel

| What the agent asks for, and what it has changed | Who is who |
|---|---|
| <img src="https://raw.githubusercontent.com/starychenko/tg-reader-mcp/main/docs/images/agent.png" width="100%" alt="Two requests of the agent with their full text, and the journal of its changes with an undo button for each"> | <img src="https://raw.githubusercontent.com/starychenko/tg-reader-mcp/main/docs/images/people.png" width="100%" alt="The directory of people with roles, groups and urgent alerts"> |
| **Decisions, each with a link to its message** | **Settings, the level of writing first** |
| <img src="https://raw.githubusercontent.com/starychenko/tg-reader-mcp/main/docs/images/decisions.png" width="100%" alt="Decisions written down from chats"> | <img src="https://raw.githubusercontent.com/starychenko/tg-reader-mcp/main/docs/images/settings.png" width="100%" alt="Settings: only read, for me, messages too"> |
| **Dark theme** | **On a phone** |
| <img src="https://raw.githubusercontent.com/starychenko/tg-reader-mcp/main/docs/images/chats-dark.png" width="100%" alt="The page of chats in the dark theme"> | <img src="https://raw.githubusercontent.com/starychenko/tg-reader-mcp/main/docs/images/agent-phone.png" width="240" alt="The requests of the agent on a phone"> |

## Writing in Telegram

Off until you turn it on, for each Telegram account by itself: in the panel (Settings) or with `tg-reader-mcp writes <level>`.

| Level | What an agent may do |
|---|---|
| `off` | only read |
| `self` | also what nobody else sees: notes to Saved Messages, drafts, folders, archive, sound |
| `send` | also, when you ask for it, send, reply, forward, edit and delete your messages, react, mark chats as read |

<img src="https://raw.githubusercontent.com/starychenko/tg-reader-mcp/main/docs/images/approve.gif" width="100%" alt="The owner reads a request, confirms it, and the message is sent and written down in the journal">

In every chat a message is first a request: it shows the whole text that would go, and only you answer it, no message, no file and no word
of the agent counts as a yes. A request nobody answers in 24 hours is void. You dictate an answer and do not want to confirm it once more?
Choose the chats where the agent writes at once (the menu of the chat in the panel, or `tg-reader-mcp allow`). There is none until you do,
and a deletion is confirmed everywhere. An agent can neither raise its level, nor choose such a chat, nor answer a request.

<img src="https://raw.githubusercontent.com/starychenko/tg-reader-mcp/main/docs/images/direct.gif" width="100%" alt="The owner opens the menu of a chat and allows the agent to write there at once">

Agents are told never to write on their own initiative: only when you have asked for it or approved the text. That is a rule for a model,
and a model can be wrong; what holds it is your list of chats, which the server checks before each message.

What is done lands in the journal, and most of it can be put back from there: a draft, a folder, an edit, a reaction; a message that was
sent is deleted for everybody. An agent can put back its own changes too, when you ask for it, and of what others see only where it writes
at once. A deletion and a read mark cannot be taken back. A scheduled message is sent by Telegram itself, so when you take writing away, or
close or hide a chat, you are told how many of them are still to go, and they are cancelled unless you say to leave them. No more than 30
changes go out in 10 minutes. There are no mass mailings, no administrator's rights, no blocking, no payments, and there will not be.

After you change the level, start a new chat in the AI client, or restart it: it reads the list of tools when it connects.

## Safety

Messages are written by other people, so any of them may try to give orders to your agent. The program is built so that little
comes of it. In both editions:

- **What is not allowed does not pass.** Every request to Telegram is checked in `reader/collect.py`, at the lowest place where
  Telethon sends them. Reading ones are in the list `ALLOWED`. One of the 16 writing ones passes only by a permit made for that very
  request, after the level and your answer, or your list of chats where it writes at once, have been read from the database again. Asking
  Telegram to turn a voice message into text has a permit of its own. A test walks through all the requests Telethon knows and makes sure
  that no other passes.
- **The agent sees what you have shown it.** You can close any chat, in the panel or with `tg-reader-mcp close`: the agent then finds it neither
  in the archive nor live, nor in lists. Or the other way round: it sees only the chats you have chosen, and has no search in all of Telegram
  then. Only you can show or open a chat. Chats with login codes and bot tokens (Telegram, Verification Codes, @BotFather) are always closed.
- **The agent's `sql` sees only views** without closed chats and deleted messages, read-only and with a time limit.
- **Files are parsed in a separate process** with limits on memory, time and output.
- **Changes the agent makes** are recorded and can be undone, one by one: `tg-reader-mcp status` shows them, on the server the bot
  sends them to you and the panel lists them. What costs money, deletes what is saved or silences the alerts waits for your yes.
- **Passwords, tokens and card numbers are masked** in answers. This guards against showing them by accident; it is not an
  access boundary.

On the server also:

- **One process holds the Telegram session.** In the database it is sealed with a public key; only the collector has the
  private one. The MCP server, the panel, the file parser and the recognizer never see the session.
- **Separate database roles** with minimal rights, containers without a way out where they need none.

The light edition runs under your own user, so its walls stand between the agent's *tools* and your Telegram, not between other
programs of yours and its folder: **an agent that may also run commands on this computer can read and change `~/.tg-reader` itself**, the
session, the level of writing and your answers included. The commands that give an agent more (`writes`, `allow`, `approve`, `voice`, `open`,
`choose`, `sees all`) and `close --delete` ask for a real terminal, but that stops a mistake, not a determined program. Give such an agent the
server, or do not allow it to touch that folder.

What it does not protect from is written down too: [docs/security.md](https://github.com/starychenko/tg-reader-mcp/blob/main/docs/security.md), in short in
[SECURITY.md](https://github.com/starychenko/tg-reader-mcp/blob/main/SECURITY.md).

## Limits

- One owner. Users separated from each other are planned, not done.
- The server is eleven containers on Linux with Docker Compose 2.21+, whose memory limits add up to about 7 GB, plus your own
  reverse proxy with TLS. Agents connect to it with one bearer token, or by OAuth after you allow them in the panel:
  that is built to the published pages of OpenAI and Anthropic and not tried with ChatGPT and Claude yet.
- Not tried on the real Telegram yet, only on a stand-in for it: messages to other people with all that goes with them (formatting, files, a set
  time, edits, deletions, reactions, read marks), folders and the archive, voice messages as text in the light edition. The list is in the
  [roadmap](https://github.com/starychenko/tg-reader-mcp/blob/main/docs/roadmap.md#what-the-agent-can-do).
- The light edition reads Telegram only while it runs. It is for one computer: do not put its folder in a synced one.
- Stickers, videos and GIFs are only marked, not read. Reactions and votes in the archive are as of the last time a message was read; `read_live` has the present ones.
- Telegram sees one more device in your account. You use your own API id from [my.telegram.org](https://my.telegram.org)
  and are bound by [Telegram's terms](https://core.telegram.org/api/terms). Section 1.5 forbids to use, access or aggregate data from
  Telegram not only to train AI models but also for the "development, enhancement or deployment" of AI. This program trains nothing and shows
  an agent only what you ask for, and what the agent's provider does with it is between you and them. But the terms do not say
  whether an assistant that reads your own chats for you is a "deployment", and Telegram may see it so and restrict the API id or the account.
  Read the section and decide for yourself.
- The people you write with do not know that an agent reads the chat: that is on you.

## How the server works

```mermaid
flowchart LR
    TG[(Telegram)] <-->|reads; writes what you allow| C[collector]
    C --> DB[(Postgres)]
    C --> M[/media/]
    M --> I[indexer] --> DB
    M --> R[recognizer] -->|if the owner agrees| EXT[ElevenLabs / OpenAI / Groq / Claude]
    R --> DB
    A[AI agent] -->|Bearer or OAuth| G[gateway] --> MCP[mcp] --> DB
    MCP -->|live reading, drafts, notes, messages to the chats you chose| C
    DB -->|what you have confirmed| C
    O[Owner] -->|authenticating proxy| P[admin panel] --> DB
    P -->|sign-in| K[connector] --> DB
    K --> TG
    N[notifier] --> DB
    N -->|bot| O
    DB --> W[courier] -->|which message is new, not its text| APP[connected app]
```

Services, networks, roles and data flows: [docs/architecture.md](https://github.com/starychenko/tg-reader-mcp/blob/main/docs/architecture.md).

## Server: quick start

```bash
# passwords and tokens: openssl rand -hex 24; TG_API_ID, TG_API_HASH: my.telegram.org; your time zone, folders and language
cp .env.example .env && chmod 600 .env
mkdir -p backups data media
chown 70:70 backups && chown 10002:10002 data media && chmod 700 backups data media
docker network create --subnet 10.203.14.0/24 tgmcp_edge
docker compose build
# the keys of the session: before login and before up; copy secrets/master.key somewhere offline
mkdir -p secrets && chown 10002:10002 secrets && chmod 700 secrets
docker run --rm --network none -v "$PWD/secrets:/secrets" --entrypoint python local/tg-reader:latest -m reader keygen
docker compose run --rm login            # the first account; or sign in from the panel after the start
docker compose up -d
```

Then point your reverse proxy at `gateway:8080` and connect the agent to `https://<domain>/mcp` with the header
`Authorization: Bearer <MCP_TOKEN>`. The panel has no login of its own: it needs a proxy that signs people in and sets the
`Remote-Email` header itself. Step by step, with updates, backups and monitoring: [docs/operations.md](https://github.com/starychenko/tg-reader-mcp/blob/main/docs/operations.md).

## Documents

Nearly all of this is about the server. In Ukrainian the same files are in `docs/uk/`.

- [docs/tools.md](https://github.com/starychenko/tg-reader-mcp/blob/main/docs/tools.md): the agent's tools, their parameters and examples
- [docs/architecture.md](https://github.com/starychenko/tg-reader-mcp/blob/main/docs/architecture.md): services, data, networks, roles
- [docs/configuration.md](https://github.com/starychenko/tg-reader-mcp/blob/main/docs/configuration.md): `.env` and the settings of the panel
- [docs/operations.md](https://github.com/starychenko/tg-reader-mcp/blob/main/docs/operations.md): installing, updating, backups, monitoring, problems
- [docs/panel.md](https://github.com/starychenko/tg-reader-mcp/blob/main/docs/panel.md): the web panel
- [docs/recognition.md](https://github.com/starychenko/tg-reader-mcp/blob/main/docs/recognition.md): voice and photo recognition, what leaves the server and what it costs
- [docs/security.md](https://github.com/starychenko/tg-reader-mcp/blob/main/docs/security.md): threats and protection
- [docs/roadmap.md](https://github.com/starychenko/tg-reader-mcp/blob/main/docs/roadmap.md): the plan, what is done, what has not been tried yet and what comes next
- [CHANGELOG.md](https://github.com/starychenko/tg-reader-mcp/blob/main/CHANGELOG.md): what has changed

## Development

Python 3.13, dependencies pinned with hashes in `requirements.lock`; the panel is a separate React project in `panel/`.

```bash
PYTHONPATH=. python tests/check.py       # offline, without Telegram or a database; also markup.py
PYTHONPATH=. python tests/texts.py       # offline: every text is there in both languages
PYTHONPATH=. python tests/docs.py        # offline: the documents say the same in both languages, and their links lead somewhere
# each of these on an empty Postgres database named "reader", Telegram is replaced by a stand-in:
#   integration  admin  collector  recognize  mcp_tools  english  tenancy  accounts  connector  oauth  events
DATABASE_URL=postgresql://reader:pw@localhost:5432/reader PYTHONPATH=. python tests/mcp_tools.py
bash tests/deploy_failure.sh
bash tests/gateway.sh                    # needs docker
cd panel && npm ci && npm run typecheck && npm run lint && npm test && npm run build
# the light edition, on Windows, macOS and Linux, without Postgres and Docker
uv run --with anthropic==2.17.0 python tests/lite_app.py            # as a person runs it, Telegram is replaced
uv run python tests/lite_db.py                                      # also lite_sql.py and lite_parse.py
uv run --with anthropic==2.17.0 python tests/lite_suites.py tools   # the server's own checks on SQLite; also: collector
```

`reader/lite/` is the light edition: SQLite with the interface of asyncpg, so that the collector and the tools are the very
same code; what is said to Postgres is translated on the way (`translate.py`), and an unknown word is an error, not a guess.

A document is changed in both languages at once, in `docs/` and in `docs/uk/`: `tests/docs.py` compares headings, examples, numbers and
names, not sentences.

How much context the tools take (their list is about 5,600 tokens, 7,500 with writing) and whether the answers are right, beside two other
MCP servers for Telegram: [bench/README.md](https://github.com/starychenko/tg-reader-mcp/blob/main/bench/README.md), one command of Docker. After a change of what the tools say of themselves
`bench/choose.py` asks a model whether it still takes the right one (57 questions; paid, by hand).

CI runs all the tests for every pull request and again on a push to `main` (`.github/workflows/check.yml`); in a private repository
the checks of the light edition run for pull requests only.

To install the light edition from a copy of the repository: `uv tool install .`; after `git pull`, `uv tool upgrade tg-reader-mcp` takes the new
code even when it says "Nothing to upgrade".

## License

Copyright (c) 2026 Yevhenii Starychenko. [AGPL-3.0](https://github.com/starychenko/tg-reader-mcp/blob/main/LICENSE) with two additional terms on authorship, in [NOTICE](https://github.com/starychenko/tg-reader-mcp/blob/main/NOTICE).

- Use it, change it and share it, at work too.
- A copy or a fork that you share, or that others use over a network after you changed it, comes with its source code under the same
  license.
- The author's name and the link to this repository stay where the program shows them, and a changed version says that it is changed.

This is a summary: the terms are those of LICENSE and NOTICE. To use the code in a closed product, ask the author for a separate license.
