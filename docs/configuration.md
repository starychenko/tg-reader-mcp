# Configuration

[Українською](uk/configuration.md)

There are two levels:

1. **`.env`**: passwords, tokens, networks and the values to start with. The template is `.env.example`.
2. **The Settings page of the panel**: what the owner changes himself. A row in the database wins over `.env` and takes effect in
   a minute or two without a restart; when the row is removed, the value of `.env` is back. Voice messages, photos and alerts are settings
   of the user (`u_<id>.user_settings`); what to save, for how long and the work of the collector are settings of an account (`acc_<id>.settings`). The values
   of `.env` are what every account starts with (except three of a new one, see below).

## `.env`: secrets and access

| Variable | What it is |
|---|---|
| `POSTGRES_PASSWORD` | The password of the owner of the database (`reader`). Set when the database is first created; later it can be changed only by hand in Postgres |
| `MCP_DB_PASSWORD`, `AGENT_RO_PASSWORD`, `INDEXER_DB_PASSWORD`, `ADMIN_DB_PASSWORD`, `RECOGNIZER_DB_PASSWORD`, `CONNECTOR_DB_PASSWORD`, `COURIER_DB_PASSWORD` | Passwords of the database roles. Only letters and digits, 16 characters or more. The collector sets them in the database at every start; `deploy.sh` generates those that are missing or weak |
| `MCP_TOKEN` | The bearer token an agent uses to connect to `/mcp`. It has to be your own: if it is empty or the one of the example, `deploy.sh` deploys nothing and `mcp` does not start |
| `INTERNAL_TOKEN` | The token of the internal API of the collector. `deploy.sh` generates a missing or weak one |
| `CONNECTOR_TOKEN` | The token between the panel and `connector`. If it is empty, `connector` refuses every request. `deploy.sh` generates a missing or weak one |
| `TG_API_ID`, `TG_API_HASH` | The application from [my.telegram.org](https://my.telegram.org), one for all the accounts; the panel does not ask for them. Without them signing in from the panel does not work. If they are not in `.env` but there is a file `data/session.api` (written by `login`), `deploy.sh` copies them into `.env` once |
| `BOT_TOKEN`, `OWNER_ID` | The bot for alerts (@BotFather) and the owner's Telegram id. Both are required: without them `notifier` restarts without end and `deploy.sh` ends with an error. The owner has to press Start in the bot |
| `ANTHROPIC_API_KEY` | Only for the optional digest. The recognition keys are entered in the panel, not here |

For every password and token: `openssl rand -hex 24`. With the example passwords of the roles from `.env.example` the collector does not start.
The example of `INTERNAL_TOKEN` or `CONNECTOR_TOKEN` counts as an empty one: live reading or signing in to an account does not work. But nobody stops you with the
example of `POSTGRES_PASSWORD`, though everybody can read it there: change it yourself. `deploy.sh` replaces the two tokens, but about the password it only writes a warning.

The addresses inside the stack are set by `docker-compose.yml`, not by `.env`:

| Variable | Value | What it is |
|---|---|---|
| `MEDIA_ROOT` | `/media` | The root of the files, with a folder `acc_<id>` for each account |
| `INTERNAL_URL` | `http://10.250.12.11` | The collector, without a port: the port depends on the account (`8080 + id`) |
| `CONNECTOR_URL` | `http://10.250.12.13:8080` | Where the panel passes the steps of a sign-in |

## A new account

The second account and each later one do not take three values from `.env`: they have no folders that are saved
(`READ_FOLDERS` is only for the first one), no work folders (`WORK_FOLDERS`), and the space for files is 5 GB instead of 30. Nothing is
saved until the owner chooses chats or folders. All the other values are those of `.env`; in the panel each account is
changed by itself.

## `.env`: language and time zone

| Variable | Without it | In `.env.example` | What it is |
|---|---|---|---|
| `AGENT_LANG` | `uk` | `en` | The language of the panel, of what the agent reads (descriptions of the tools, answers, errors), of the bot's messages and of the digest: `uk` or `en`. With any other value the services do not start |
| `TZ_NAME` | `Europe/Kyiv` | `UTC` | The time zone (`Europe/Kyiv`, `America/New_York`): the time in answers and alerts, the limits of a day in `sql`, the quiet hours, dates without a time zone in parameters, dates in the panel. With an unknown time zone the services do not start |

Only the move of a database of the old layout (`python -m reader migrate`) still speaks Ukrainian alone. The language of your chats does not matter for any of this.

To change either of the two, edit `.env` and run `docker compose up -d` (not `restart`: it keeps the old values). After that:

- new labels in English are these: the owner is `Me` (not `Я`), what is masked is `[hidden]`, a page of a PDF is `page 5`, a date is
  `2026-12-17 14:30` (not `17.12.2026 14:30`). Parameters understand both languages: `sender="me"` or `"я"`, `sheet="page 5"` or `"стор. 5"`, dates
  in both formats;
- what is already in the database is not translated: labels of attachments (`фото`, `голосове`, `файл: ...`), the reasons why a file was not
  parsed, the journal of changes, digests. To find old photos by their label, search for it in the language it was written in;
- the agent has to be connected again or restarted: it reads the descriptions of the tools when it connects. Reload the page of the panel if it is open.

## `.env`: networks and the panel

| Variable | Default | What it is |
|---|---|---|
| `EDGE_NETWORK` | `tgmcp_edge` | The external Docker network of the reverse proxy |
| `EDGE_GATEWAY_IP`, `EDGE_ADMIN_IP` | `10.203.14.10`, `.11` | The addresses of `gateway` and `admin` in it. With another network change both: they have to be free and inside its subnet, and the network has to be made with `--subnet` |
| `ADMIN_ORIGIN` | - | The address of the panel (`https://tg-admin.example.com`): changes are accepted only from a page of this origin |
| `ADMIN_EMAILS` | empty | Who may enter the panel, separated by commas. Empty: nobody |
| `MCP_ORIGIN` | empty | The address agents come to (`https://tg-mcp.example.com`): `https`, in small letters, a port is allowed, a path or a `/` at the end is not. With it ChatGPT, Claude and others [connect by OAuth](operations.md#connect-chatgpt-or-claude-by-oauth), without `MCP_TOKEN`; the token itself goes on working. [New messages can wake](operations.md#a-new-message-wakes-an-app) such apps. It needs `ADMIN_ORIGIN` with `https://`. Empty: only `MCP_TOKEN`. With a wrong address `mcp`, `admin` and `courier` do not start |

## `.env`: writing in Telegram

| Variable | Default | What it is |
|---|---|---|
| `AGENT_WRITES` | `off` | The level of writing until the owner has chosen one in the panel: `off`, `self` or `send` ([what they allow](tools.md#writing-in-telegram)). What is chosen in the panel wins |
| `BOT_BUTTONS` | empty | `1`: the buttons "Confirm" and "Decline" under a request in the bot. Only for a bot no other program listens to: Telegram gives a press to one listener, and a shared bot would lose messages of the other program. If there is one after all, `notifier` writes this in its log and turns the buttons off. It asks for the usual set of updates (`allowed_updates` is empty), so as not to narrow it for the other program. Without buttons the bot sends the text of the request and a link to the panel (`ADMIN_ORIGIN`) |

The chats where the agent writes at once are chosen only in the panel. After a change of the level, connect the agent again or start a new chat with it.

## `.env` and the panel: what to save

| Variable | Setting in the panel | Default | Limits in the panel |
|---|---|---|---|
| `READ_FOLDERS` | Folders that are saved | `Робота` (`Work` in `.env.example`); none for a new account | may be none: then only the chats you choose |
| `WORK_FOLDERS` | Work folders: the tab "Work" and the choice "only the work folders" for recognition | empty: all the folders that are saved now, also those chosen in the panel | may be none |
| `TEXT_RETENTION_DAYS` | Storage time of messages | 365 days | 90-1825 |
| `RETENTION_DAYS` | Storage time of files and photos | 90 days | 7-365, no longer than messages |
| `BACKFILL_DAYS` | Read the history back | 365 days | 30-1825, no further than messages are kept |
| `MEDIA_MAX_GB` | Space for files (per account) | 30 GB; 5 GB for a new account | 1-60 |
| `MEDIA_MAX_MB` | Largest file | 50 MB | 1-50 |
| `POLL_SEC` | Check the chats every | 120 s | 60-900 |
| - | Regular contact from | 8 days a month | 2-30 |
| `STALE_MIN` | Warn if the collector is silent for | 15 min | 5-240 |
| `BACKUP_KEEP_DAYS` | - | 14 days, see [backups](operations.md#backups) | |

The agent sees these settings (`get_settings`) and may change them (`change_settings`), but what deletes data, costs money or silences
alerts needs the [confirmation of the owner](tools.md#confirmation-by-the-owner). So does a new folder while
recognition is on, set to "only the work folders", and no work folders are chosen. With "all the saved chats", as voice messages are set at first, a new folder goes
to recognition [without a question](security.md#known-limits).

A shorter storage time or less space deletes data, so the panel asks twice. After a raise:

- `BACKFILL_DAYS`: saved chats are read further back from the oldest message saved;
- `RETENTION_DAYS`, `MEDIA_MAX_MB`: files skipped earlier are downloaded within an hour;
- `MEDIA_MAX_GB`: files removed or skipped for lack of space too, the newest first and only as many as fit.

## Alerts (notifier)

| Variable | Setting in the panel | Default |
|---|---|---|
| - | Send alerts | yes |
| `ALERT_DELAY_MIN` | Wait for an answer before an alert | 10 min |
| `QUIET_FROM`, `QUIET_TO` | Quiet from / until | 21 / 8 |
| - | Urgent words | `термінов, срочн, негайно, asap, горить, сьогодні до, до кінця дня` and their Russian forms; with `AGENT_LANG=en` also `urgent, immediately, right away, by end of day, by the end of the day, by eod` |
| `URGENT_CHATS` | - | Chats (ids separated by commas) where an urgent word counts even if the owner is not mentioned. When a basic group has become a supergroup, the old id may stay |

Whose messages are urgent is set by the mark `alert` in the directory (in the panel, or by `set_person` when the owner asks for it).

- **Waiting.** An alert also waits for the next pass of the collector, to see an answer you gave from your phone: it comes
  later by one polling interval and a minute at most.
- **Urgent words** are looked for at the start of a word (`горит` is not found in `алгоритм`), so the beginning of a word is enough. There may be up to 40 of them,
  up to 60 characters each. The recognized text of voice messages and round videos counts too, the text of photos does not.
- **Quiet hours** of any length lose nothing: what is urgent and unanswered comes when they are over.

## Recognition

Only in the panel, and the keys are there too. See [recognition.md](recognition.md).

## Digest (profile `digest`, off)

`DIGEST_MODEL` (`claude-sonnet-5-5`), `DIGEST_EFFORT` (`low`), `DIGEST_TIMES` (`09:00,14:00`), `DIGEST_DAYS` (`1,2,3,4,5`), `MY_ALIASES` (what else
you are called in chats), `MAX_WINDOW_H` (72), `ITEM_TTL_DAYS` (7). To turn it on: `COMPOSE_PROFILES=digest`.

By hand: `docker compose run --rm digest python -m reader digest --dry` only shows a digest (it does ask the Claude API):
it sends nothing and changes no items, and all that is left in the database is a row in `digests` with `sent = false`.
`--hours N` takes the last N hours; what was before them is taken by the next digest of the schedule. Separate alerts about
failures of the collector come only from `notifier`; the digest just adds a line at the top if the collector has been silent for longer than `STALE_MIN` or some
chats cannot be read.
