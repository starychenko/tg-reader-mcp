# Architecture

[Українською](uk/architecture.md)

Docker Compose on one server. Each service gets only what it needs: the Telegram session is only for the
collector (it alone has the private key), the recognition keys only for the recognizer, the bot token only for `notifier` (and `digest`).

## Services

| Service | What it does | Has access to | Networks |
|---|---|---|---|
| `collector` | A process for each account: reads the chosen Telegram chats into Postgres, downloads attachments into `media/acc_<id>/`, serves an internal API for live reading, for changes only the owner sees and for sending to the chats where the agent writes at once, does in Telegram what the owner has confirmed, removes what is old. Takes new sign-ins, sets the passwords of the database roles | the sealed session (`core.sessions`) and the private key `secrets/master.key`, `data/` read-only, `media/` | internal, egress |
| `connector` | Signing in to Telegram from the panel (a QR code, or a number and a code, the 2FA password): seals the new session and leaves it for the collector in `core.logins` | the public key `secrets/master.pub`, the database as `connector_app`; no `data/`, no `media/` | internal, egress |
| `mcp` | The MCP server for the agent (streamable HTTP) | the database as `mcp_app` and `agent_ro` (for `sql`), `media/` read-only, the internal API of the collector | internal |
| `gateway` | nginx: lets through only `/mcp` and `/upload` with `Authorization: Bearer <MCP_TOKEN>`, and with `MCP_ORIGIN` also `/mcp` with the key of a connected app and a few [OAuth addresses](#connecting-apps-oauth) | - | internal, edge |
| `courier` | Reads the document of an app that asks to be connected, at the address the app gives, and tells apps about new messages. Without `MCP_ORIGIN` it sleeps | the database as `courier_app`: these addresses and documents, subscriptions, the numbers and time of messages; no texts, no recognition keys, no `data/`, no `media/` | internal, egress |
| `indexer` | Parses files from chats into rows (`doc_files`, `doc_rows`) | the database as `indexer_app`, `media/` read-only | internal |
| `recognizer` | Voice messages, round videos and photos into text (`messages.recognized`) | the database as `recognizer_app`, `media/` read-only, the keys from the table `secrets` | internal, egress |
| `admin` | The owner's web panel | the database as `admin_app` (without the texts of messages), the API of `connector` with a token of its own | internal, edge |
| `notifier` | Urgent alerts, failures, changes and requests of the agent, sent to the owner by the bot | the database, the bot token | internal, egress |
| `backup` | `pg_dump` into `backups/` once a day | the database | internal |
| `db` | Postgres 17 | `pgdata/` | internal |
| `digest` | An optional digest through the Claude API (profile `digest`, off) | the database, the bot token, the Anthropic key | internal, egress |
| `login` | A one-time interactive sign-in to Telegram (profile `login`): writes the session sealed from the start (`data/session.sealed`) | `data/`, the public key `secrets/master.pub` | egress |

The network `internal` has no way out to the internet. `egress` is for those who need one. `edge` is the network of the reverse proxy (Pangolin or another
one): of these services only `gateway` and `admin` are in it. They need no way out, but an ordinary Docker network gives them one
([known limits](security.md#known-limits)).

All the containers of the program have a read-only file system, `cap_drop: ALL`, `no-new-privileges` and log rotation, and all but the one-time `login`
have limits of memory and processes.

The texts for the agent, the bot and the panel are kept in the code in pairs, `tr("<English>", "<Ukrainian>")`: in Python that is `reader/lang.py`, in the
panel `panel/src/lib/lang.ts`. The description of a tool is its English docstring and `uk=` in the decorator. `AGENT_LANG` chooses the language at start, and
`admin` passes it to the page in `<html lang>`. `tests/texts.py` and `panel/src/lib/texts.test.ts` refuse a Ukrainian text without its
English pair and pairs with different values in them; what is compared (marks in the database) is either in no language or compared with both
(`docs.UNFINISHED`). Only `reader/migrate.py`, which moves a database of the [old layout](#database), still writes in Ukrainian alone.

## Collector: the supervisor and the processes of accounts

`python -m reader collect` is the supervisor (`reader/supervisor.py`). At start it:

1. checks that the database has been moved (if not, it stops and touches no files), and moves files of the old layout
   (`media/<chat>/...`) into `media/acc_1/` by one rename (`.acc_1.moving` -> `acc_1`), so `mcp`, `indexer` and
   `recognizer`, which read `media/acc_1`, never see half of the files;
2. before each start of the process of account 1, imports its session into `core.sessions`: a new `data/session.sealed` from
   `login` (so a new sign-in is picked up at the next start) or, if there is no row yet, the old open
   `data/session` (it seals that with the public key);
3. starts a child process `python -m reader collect-account <id>` for each enabled account in
   `core.accounts`. A process that has died is started again after a pause that grows with the number of failures in a row (up to 15 min);
   `docker stop` is passed on to the children.

After that, every 5 s it takes new sign-ins from `core.logins` (`reader/logins.py`) and checks the list of enabled accounts:
a new one is started, one with a new session is restarted, a disabled one is stopped. The container does not have to be restarted.

An account stays with the Telegram account it was first signed in to: with the session of another one (or of one that is already connected as
another account) nothing is collected for it, and the owner gets an alert.

The child process opens the session with the private key only in memory. If there is no key, the key is a wrong one or the file is damaged,
the owner is alerted and the previous session stays in the database. A successful sign-in withdraws an undelivered alert about the key or the old file `session`,
but not one about a damaged `session.sealed`: that file has to be fixed or removed.

## Signing in from the panel

```mermaid
flowchart LR
    B[browser] --> P[admin] -->|X-Connector-Token| K[connector] <--> TG[(Telegram)]
    K -->|sealed session| L[(core.logins)] --> C[collector] --> S[(core.sessions, acc_<id>)]
```

The panel passes the steps of a sign-in to `connector`; it names the user itself and does not take that from the browser. After the sign-in `connector`
disconnects, seals the session and writes a row into `core.logins`. The collector then creates an account (the schema `acc_<id>`, views,
the session), or updates the session of an existing one, or refuses the row and gives the reason; in each case it wipes the session from the row.
A Telegram account this user has already connected is not added a second time, and "Sign in again" takes only the same Telegram account.

The first sign-in on a new installation fills account 1, which is in the database already. Each later one gets a new account: without folders and with
a 5 GB limit for files, and nothing is saved until the owner chooses chats.

## Connecting apps (OAuth)

Only with `MCP_ORIGIN` in `.env`. ChatGPT, Claude or another app connects by itself, and the owner allows it in the panel (`reader/oauth.py`).
This has [not been tried](roadmap.md#what-the-agent-can-do) with the real ChatGPT and Claude yet.

```mermaid
sequenceDiagram
    participant A as app
    participant M as mcp (through gateway)
    participant P as panel
    participant K as courier
    A->>M: /mcp without a key
    M-->>A: 401 and the address that says how to connect
    A->>P: the owner's browser to /oauth/authorize
    P->>K: core.app_clients: who is this?
    K->>K: reads the document at the address of the app
    P->>P: the owner sees who asks and what it will get
    P-->>A: a one-time code (good for 2 min)
    A->>M: /oauth/token: the code for keys
    A->>M: /mcp with a key
```

- An app names itself by the address of a document on its own site (Client ID Metadata Document); there is no registration on the server. The document gives its name
  and the addresses that may be answered.
- An access key works for an hour. A refresh key works for 60 days and only once: a new pair is given for it. The database (`core.app_grants`, `core.app_tokens`) has only their
  sha256.
- `mcp` knows who has called a tool: `request.state.app` is the number of the connection in `core.app_grants`, or `None` for `MCP_TOKEN`.
- **A new message wakes an app** (`reader/events.py`): MCP Events by webhook, after SEP-3415 (`io.modelcontextprotocol/events`) and the page of OpenAI. An app sees the methods
  `events/list`, `events/subscribe`, `events/unsubscribe` and one event, `telegram.message.created` (with an optional argument `chat_id`). `MCP_TOKEN` gets none of this.
  A subscription is a row of `core.app_events`: up to 24 hours, no more than 20 per app, and the same request again extends it. `courier` first asks the address whether it expects events
  (a signed random word that has to be repeated; `mcp` waits for that for up to 15 s). Then every 5 seconds it compares the messages of the last hour with `core.app_deliveries` and sends what is not there yet.
  A failed attempt is repeated after 10 s, 30 s, 2 and 10 minutes with the same event number. A stop of less than an hour loses nothing, and the table itself does not allow a second row for the same message.
  Rows live for a day. An event comes after the collector has saved the message, so up to a few minutes late. An app with a subscription, and for a day after
  it, [writes nothing at once](security.md#a-new-message-wakes-an-app) (`events.woken()`).
- Addresses on the agent's domain: `/.well-known/oauth-protected-resource`, `/.well-known/oauth-protected-resource/mcp`, `/.well-known/oauth-authorization-server`,
  `/oauth/token`, `/oauth/revoke`; on the domain of the panel: `/oauth/authorize`.

## Several accounts

| Who | How it works with several |
|---|---|
| `mcp` | the parameter `account`; without it and without a chat, a section for each account ([tools.md](tools.md)); `sql` sees them all together |
| `admin` | the account is in `?account=<id>` of each request |
| `indexer` | in turn, up to 20 files of each in one pass |
| `recognizer` | two queues per account (voice messages, photos); the keys and the monthly limits are shared by the user's accounts |
| `notifier` | each account by itself, with its name in the alert; a message of a supergroup that two accounts read is one alert, and an answer from either of them counts. An alert about the key or a session file is one for the whole collector, even while account 1 is disabled |
| `courier` | the messages of every enabled account, up to 10 events of an account at a time |
| `backup` | one dump for all |
| `digest`, `status`, `login` | only account 1 |

The name of an account (`core.account_titles`) is the owner's own from the panel, else the name in Telegram, else `account <id>`; equal ones
get the number in brackets.

## How the agent changes things

```mermaid
flowchart LR
    A[agent] --> M[mcp]
    M -->|a change of data| DB[(Postgres)]
    M -->|a request| R[(requests)]
    O[owner] -->|the panel, a button of the bot| R
    M -->|/act: a note, a draft, a folder; a message to a chosen chat| C[collector]
    R -->|what is confirmed| C -->|a permit for one request| TG[(Telegram)]
    C --> J[(audit)]
```

- **The data of the service** (directory, groups, rules, decisions, settings) is changed by `mcp` itself, in one transaction with a row of the journal `audit`: what it is (`kind`,
  `ref`), what was there (`was`) and what is there now (`became`). Undoing (`reader/journal.py`) puts `was` back only if `became` is still there.
- **What is dangerous** (and a message to a chat where the owner has not allowed writing at once) becomes a row in `requests` with the status `waiting` (`reader/confirm.py`). The words the owner reads are made anew each time from `payload`,
  the very data that is carried out. His answer changes
  the status: a change in the database is made by whoever took the answer (`done` or `failed`), and what is done in Telegram becomes `approved`.
- **Telegram** is changed only by the collector (`reader/writes.py`): at once, what nobody else sees, and messages, edits, forwards, reactions
  and read marks in the chats of `direct_chats` (`/act`); and every 2 s, whatever is new in `requests` with the status
  `approved`. Before it acts, it reads the level (`owner_settings`) and whether agents see this chat, and for `/act` also whether they may write there at once (`direct_chats`). It issues
  a permit for one request to Telegram, compares names and messages with those shown to the owner, and writes into `audit` (`by_collector`) what was there before. Before the first attempt
  it sets `tried_at`: a request the collector stopped at after that counts as "not known whether it was done", not as "not done". The permits are described in [security.md](security.md#how-it-is-protected).
- **What is scheduled** is kept only in Telegram: the service has no queue of its own. `mcp` reads it through `/scheduled` of the collector, which marks (`own`) what an agent scheduled
  without the owner's word. It knows that from the journal, because Telegram does not. The queue has numbers of its own, so a request and an entry of the journal keep that number apart (`later`, `"what": "scheduled"`).
  How many messages scheduled by agents are still ahead, in all the chats, is counted from the journal too (`reader/ahead.py`): Telegram tells it only chat by chat.
- **A file** for `send_message` (`reader/outgoing.py`) is put by `mcp` into the table `outgoing` under its hash: it shares no disk with the
  collector, and both see the database. The request and `/act` carry only the hash and what is said of the file. The collector checks the bytes, gives them to Telegram in parts of 512 KB
  (each with a permit of its own; they do not count towards the rate limit) and only then sends the message; a break in the middle of the parts is "not done". The row goes away
  with the request, and a file no request names is removed by `confirm.tidy()` within an hour.
- **The bot** (`reader/questions.py`) looks for new requests every 3 s and sends them to the owner. It has buttons only with `BOT_BUTTONS=1`.

## How data gets into the archive

1. **Which chats.** Chats of the Telegram folders in `READ_FOLDERS` (or from the panel), plus those added by hand (`save_chat`, the switch in the
   panel), minus those excluded and those [closed to the agent](security.md#closed-chats). Service chats (`SERVICE_CHATS`: sign-in codes, bot
   tokens) are always closed. When a basic group becomes a supergroup, it gets a new id: the owner's own rule is carried over
   to the new chat once, as is the permission to [wake apps](security.md#a-new-message-wakes-an-app), and a closing holds for both; `audit` has an entry about it.
   [Only chosen](security.md#only-chosen-chats) is about what agents see and has no effect on what is saved. Both rules are put together for SQL by `schema.visible()` and for the collector by
   `reader/sight.py`. When a folder is changed in Telegram, the collector does not wait for the end of its pause and reads the list of chats again at once.
   Turning chats off and "Delete what is saved" work even while Telegram does not give the list of chats or the sign-in is lost; to
   turn on a new chat, Telegram is needed.
2. **Messages.** Every `POLL_SEC` (120 s) the collector asks for the latest messages of the saved chats, one request per hundred chats,
   and reads what is new only where there is something new or where the last reading failed. It reads from a mark that only
   polling moves, so a restart leaves no gaps. A new chat is read back for `BACKFILL_DAYS` in portions, and the
   progress is kept; this always comes after what is new in all the chats and takes no longer than `POLL_SEC` at a stretch, and the chat with the least history goes first. The collector asks
   for history up to ten times at once and then once a second: otherwise Telegram asks it to wait, and the agent, whose requests this pace does not hold back,
   would wait with it. A change of the rules cuts the pause short within a minute. Edits, deletions and reactions
   come at once as events, see [below](#deleted-and-edited-messages).
   Besides the text, links (`links`), the quote in a reply (`quote`) and reactions (`reactions`) are kept. An archive collected before
   these existed is read once more from the newest message back, no further than `BACKFILL_DAYS` (the mark
   `backfill:content` in `state`). When `BACKFILL_DAYS` is raised, older history is read by itself.
3. **Attachments.** Photos, voice messages, round videos and documents up to `MEDIA_MAX_MB` (50 MB) are downloaded into `media/acc_<id>/`
   (`media_path` in the database is relative to this folder; `mcp`, `indexer` and `recognizer` get the root `MEDIA_ROOT` and
   take the folder of the account they need). Videos, gifs and stickers are not downloaded (a label stays).
   - The name of a file is `<msg_id>_<id of the file in Telegram><extension>`. By this id (`messages.media_id`) the collector notices that the file of a
     message was replaced, even by one of the same size. Files saved before that have old names: a replacement of those is seen
     only by type and size.
   - The files of an account take up to `MEDIA_MAX_GB`. This is checked during a download too (every 100 MB); the oldest files
     are removed until 90 % of the limit is left, and older ones are not downloaded any more. When there is room again (a higher limit,
     a deleted chat), the newest of those skipped are downloaded by themselves.
   - A full disk, a lost connection or a request of Telegram to wait does not count against a file: the queue waits. A file that failed
     three times is tried again once a day.
4. **Parsing files.** `indexer` takes saved documents (xlsx, xlsm, xltx, xltm, xls, csv, tsv, docx, pdf, txt, md, log, json, xml,
   html, htm; if the name says nothing, by the type of the file) and writes their rows into `doc_rows`. Each file is parsed in a process of its own,
   `python -m reader.parse_file`, with limits of memory, time (180 s) and output. An Excel file encrypted with the default password of Excel is decrypted. When the parsing
   changes, its version in the code is raised (`PARSER` in `reader/indexer.py`), and all files except Excel are read again by themselves.
   A stop or an update of `indexer` in the middle of a file does not cost it an attempt. The rows of a file are removed when the message is
   deleted or has another file in it; if the file was only removed from the disk to free space, they stay.
5. **Recognition** (if it is on): `recognizer` sends the audio or the photo to the service you chose and writes the text into
   `messages.recognized`. Search, reading and `sql` see it.

### Deleted and edited messages

- **Channels and supergroups:** the text and the file of a deleted message are erased, also in a chat that is not saved now.
- **Private chats and basic groups:** Telegram does not say which chat a deletion is from, and clearing a chat for yourself alone
  looks the same. So these messages are hidden from the agent, and the text and the file stay until the end of their storage time. The same happens when
  the whole old history of a supergroup disappears.
- **After a break of more than 10 minutes** the collector looks for missed edits and deletions among the last 100 messages of each
  chat saved before it; older edits from that time do not get into the archive. A restart in the middle of this check does not end it, and a
  shorter break (a restart, a deploy) does not start one.

## Retention

| What | How long | Setting |
|---|---|---|
| Texts of messages | 365 days | `TEXT_RETENTION_DAYS` |
| Files and the rows parsed from them | 90 days | `RETENTION_DAYS` |
| Log of the agent's calls | 90 days | - |
| Marks of the alerts sent | 90 days, as files | `RETENTION_DAYS` |
| Journal of changes (`audit`) | 90 days after it was sent, and an entry about a scheduled message also as long as that is in the queue | - |
| Requests of the agent and the answers to them | 90 days | - |
| Backups | 14 days | `BACKUP_KEEP_DAYS`, see [operations.md](operations.md#backups) |

Text takes megabytes and the rows of files take gigabytes, so their times differ. For old messages `get_attachment`
takes the file right from Telegram.

## Database

Schemas (so far there is only user 1, who may have several accounts):

| Schema | What is in it | Template |
|---|---|---|
| `core` | the platform: `users`, `accounts` (a Telegram account belongs to a user), `sessions` (sealed sessions), `logins` (sign-ins that wait for the collector), `app_clients`, `app_grants`, `app_tokens` (connected apps), `app_events`, `app_deliveries` (whom messages wake and what has been sent), the view `account_titles` | `schema/core.sql` |
| `u_<id>` | the user's data: `directory` (the directory of people), `people_groups` and `people_group_members` (groups of these people), `decisions`, `audit` (the journal of changes), `requests` (requests to the owner), `outgoing` (files waiting to be sent), `tool_calls`, `secrets` (recognition keys), `recognition_usage`, `user_settings` (voice messages, photos, alerts), `closed_chats` (chats closed to the agent), `chosen_only` (has a row while agents see only the chosen chats); the views `v_*` over all the accounts for `sql` | `schema/user.sql`, the views in `reader/schema.py` |
| `acc_<id>` | the data of an account: `chats` (saved chats and how far they have been read), `dialogs` (all the chats of the account), `messages`, `people`, `topics`, `recognition` (what has been recognized and what has failed), `doc_files` / `doc_rows` (parsed files), `chat_rules`, `settings` (what to save and for how long, the work of the collector), `owner_settings` and `direct_chats` (the level of writing and the chats where agents write at once), `wake_chats` (chats that wake apps), `chosen_chats` and `chosen_folders` (chosen chats and folders; the view `chosen_now` says which chats that is now), `activity` (on how many days a month the owner talked in private chats that are not saved, for the suggestions of the panel), `purge_requests` (what is to be deleted from the archive), `alerts_sent`, `items` and `digests` (the digest), `state` (internal state and heartbeat), the views for the agent and `wake_messages` for `courier` (numbers and time) | `schema/account.sql` |
| `public` | the functions `num()`, `dt()` and the extension `pg_trgm` | - |

The templates create tables without the name of a schema, and the services write SQL without one: the tables are found through `search_path`.
For the database roles it is set to account 1 (`acc_1, u_1, public`; for `agent_ro`, `u_1, acc_1, public`). Services that work with
all the accounts have a few shared connections and take one each time with the `search_path` of the account they need
(`reader/accounts.py`). A schema name that goes into SQL is always checked by the regular expression `^(core|u_\d+|acc_\d+)$`.

Roles:

| Role | Who | What it may do |
|---|---|---|
| `reader` | the collector, notifier, digest, backup | owns the schemas: may do anything |
| `connector_app` | `connector` | add a row to `core.logins` and read only `id`, `status`, `error` of it |
| `courier_app` | `courier` | read from `core.app_clients` the addresses the panel asks about, and write a document or an error there; read subscriptions with their signing key, mark them as verified, remove old ones; keep `core.app_deliveries`; of the accounts, only `wake_messages` |
| `mcp_app` | `mcp` | read the archive, change the rules of chats, the directory, groups of people (and delete those), decisions, settings; close a chat but not open it; add a row to `audit`, `tool_calls` and `requests` but not answer a request; put a file into `outgoing` but not read it; only read the level of writing and the chats where writing at once is allowed; issue keys to an app the owner has allowed and disconnect it, but not allow one; keep subscriptions, but not read their signing key nor mark them as verified; of the recognition keys, the name and the state |
| `agent_ro` | the tool `sql` | only `SELECT` from the views in `u_<id>` (the tables and views of the account schemas are closed); 30 s per query, 2 connections, 384 MB of memory per process |
| `indexer_app` | `indexer` | read the media columns of messages, write `doc_files` / `doc_rows` |
| `recognizer_app` | `recognizer` | see media without the text of messages and without names of people (only the list of the owner's accounts) and the numbers of closed chats, read the recognition keys, write `recognized` and what it has cost |
| `admin_app` | `admin` | the numbers and dates of messages, names of chats, rules, closed chats, the directory and groups of people, decisions, settings; the journal of changes, requests and the answers to them, the file of a request that is waiting (`waiting_file`), the level of writing, the chats where writing at once is allowed; connect an app and revoke it, choose the chats that wake it, see subscriptions without their key; write and delete the recognition keys, but read only the last 4 characters and the state of each |

Only the owner of the database (`reader`: the collector, notifier, backup, digest) reads `core.sessions`. Of `core`, `mcp_app`, `indexer_app`,
`recognizer_app` and `admin_app` see only the list of accounts (`admin_app` may also change a name), and `mcp_app` and `admin_app` also the
connected apps. `courier_app` sees only the numbers of these, whether an account is enabled and whether the access of an app is still valid.

The views for the agent are in `u_<id>`: `v_messages`, `v_files`, `v_doc_rows`, `v_chats`, `v_dialogs`, `v_items` join the
accounts of the user (`UNION ALL`, the last column is `account`), and there are `v_directory`, `v_decisions` and `v_tool_calls`. All of
them are `security_barrier`. The first six show only enabled accounts and leave out the chats agents do not see: service chats, closed chats and, when the owner
has set "Only chosen", those not chosen (`schema.visible()`). All of the six but `v_dialogs` show only saved chats, without deleted messages.
`v_dialogs` is the list of the chats of an account (name, folders, the date of the last message, how many are unread); its column `saved` says whether the chat
is saved. `v_decisions` leaves out decisions from hidden chats, and `v_tool_calls` does not show what agents asked and got while "Only chosen" is on.

The templates (`schema/*.sql`) are idempotent: every service that enters the database as `reader`, except `backup`, applies them at start. The passwords of the roles
are set by the collector alone.
If the database is still in the old single-user layout (everything in `public`), the collector does not start until it has been moved by
`python -m reader migrate` (`deploy.sh` does this, see [operations.md](operations.md)).

## Internal APIs

Both listen only in the network `internal` (`10.250.12.0/24`).

| API | Address | Who calls it | How it is protected |
|---|---|---|---|
| The collector, the process of an account | `10.250.12.11`, port `8080 + id` | `mcp`: `search_live`, `search_telegram`, `read_live`, `read_unread`, `get_message`, topics of forums, files that are not on the disk, `/scheduled` for scheduled messages, `/act` for changes only the owner sees and for all that is done at once in the chats where that is allowed | `X-Internal-Token` = `INTERNAL_TOKEN`, plus `X-User-Id` and `X-Account-Id`: a process answers only for its own account |
| `connector` | `10.250.12.13:8080` | `admin`: `/start`, `/state`, `/phone`, `/code`, `/password`, `/cancel` | `X-Connector-Token` = `CONNECTOR_TOKEN` |

## Light edition

`reader/lite/` is the same reader as one program for one computer, without Docker and Postgres (`TGR_LITE=1`, `cfg.lite`).
The collector, the parsing of files, the tools and the limits of access are shared code; it has only its own surroundings:

| File | What it does |
|---|---|
| `db.py`, `translate.py`, `functions.py` | the interface of asyncpg over SQLite: a query for Postgres is translated on the fly; a word the translator does not know is an error, not a guess |
| `store.py`, `schema.sql` | the tables and views of the light edition; the few queries SQLite cannot do are written separately (`SPECIAL`). After a change of `schema.sql`, raise `VERSION` and write into `CHANGES` (`store.py`) what to do with a database that exists already (for example, `ALTER TABLE ... ADD COLUMN`): `schema.sql` itself only creates the tables that are missing |
| `sql.py` | the tool `sql` on SQLite: a separate read-only connection, a list of what is allowed, a time limit |
| `owner.py`, `run.py`, `reading.py` | each MCP client starts its own copy of the program. The one that has taken the lock `owner.lock` holds the connection to Telegram; the others read the same database and pass live requests to it over 127.0.0.1 with the token from `owner.json`. When it closes, the next one takes the lock, and it reads `settings.env` anew before each connection. Chats known from the last time (`state`, the key `peers`) it reads at once; a new chat waits until Telegram gives the list. Basic groups, an @name and a search everywhere wait too if a basic group or an unknown number is closed: such a group could have become a supergroup meanwhile |
| `home.py`, `login.py`, `cli.py` | the folder `~/.tg-reader` and the files from its `outbox`, signing in, the commands, among them `setup`, `writes`, `allow`, `approve`, `voice` |
| `clients.py` | where Claude Code, Claude Desktop, Cursor and Codex keep their settings and how `setup` changes only its own entry in them |

A new query in shared code only has to be checked on both databases: `tests/lite_suites.py` runs on SQLite the same
checks of the collector and the tools that run on Postgres for the server. The queue of voice messages (`reader/recognizer.py`) is shared as well: in the light
edition it is run by the process that holds the connection, and it asks Telegram through `Reader.transcribe`. The light edition does not have
photo recognition, the panel, the bot, the digest, several accounts, a sealed session, connecting apps by OAuth, or events for them.

`uvx` runs a program from the cache of uv, which can be cleaned at any time, so `setup` first installs it with `uv tool install` from the same source
it was started from (`home.source()`: a name on PyPI, a commit in Git, an archive or a folder) and hands over to the installed one. For this reason what was installed from Git
stays at its commit, and `uv tool upgrade` does not change it: a new version is installed by the same line with `uvx --from git+...`.
