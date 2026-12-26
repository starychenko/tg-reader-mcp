# Operations

[Українською](uk/operations.md)

This is about the server. The light edition is installed and set up by one command: [README](../README.md#light-edition-start-in-five-minutes).

## Installation

You need a Linux server with Docker (25.0.5 or newer is better, [here is why](security.md#known-limits)) and Docker Compose 2.21+, a reverse proxy with TLS
(Pangolin, Traefik, Caddy or another), an API id and hash from [my.telegram.org](https://my.telegram.org) and a bot from @BotFather. Run the commands as root:
`chown` needs it.

1. Put the code into `/opt/stacks/tg-reader` (or anywhere), run `cp .env.example .env && chmod 600 .env` (the file holds all the passwords) and fill it in: see
   [configuration.md](configuration.md). Every password and token is an `openssl rand -hex 24` of its own.
2. Folders: the backups belong to uid 70 (postgres), `data` and `media` to uid 10002 (the application). Otherwise docker makes them as root, and the sign-in and
   the collector cannot write to them:
   ```bash
   mkdir -p backups data media
   chown 70:70 backups && chown 10002:10002 data media && chmod 700 backups data media
   ```
3. The network of the reverse proxy. Only the proxy, `gateway` and `admin` should be in it. If you take one of your own, set `EDGE_NETWORK` in `.env` and also
   `EDGE_GATEWAY_IP` and `EDGE_ADMIN_IP`, two free addresses of its subnet. Docker gives fixed addresses only in a network made with `--subnet`:
   ```bash
   docker network create --subnet 10.203.14.0/24 tgmcp_edge
   ```
   Without it `deploy.sh` stops with the line `network ... declared as external, but could not be found`.
4. The keys that seal the session. Make them before the sign-in and before the first `docker compose up`, or docker makes empty folders where the key files
   should be:
   ```bash
   docker compose build
   mkdir -p secrets && chown 10002:10002 secrets && chmod 700 secrets
   docker run --rm --network none -e AGENT_LANG=en -v "$PWD/secrets:/secrets" --entrypoint python local/tg-reader:latest -m reader keygen
   ```
   Copy `secrets/master.key` to a safe place offline: without it the session cannot be opened (see [security.md](security.md#telegram-session-and-keys)). The
   other file needs no copy: if there is only `master.key`, the same command makes `master.pub` from it.
5. Sign in to Telegram for the first account. You can skip this and sign in from the panel after the start: Accounts > "Connect an account". You type the API id
   and hash, the phone number, the code and the 2FA password yourself; the session goes into `data/session.sealed`, sealed, and the collector moves it into the
   database:
   ```bash
   docker compose run --rm login
   ```
6. Start:
   ```bash
   docker compose up -d
   ```
7. The reverse proxy: the agent's domain goes to `gateway:8080` (preferably with an IP allowlist), the panel's domain to `admin:8080` (the address
   `EDGE_ADMIN_IP`) through Pangolin or another proxy that signs people in by itself and **overwrites** the header `Remote-Email`.
8. The bot for alerts: the owner presses Start in it.
9. The agent: the URL `https://<agent domain>/mcp` with the header `Authorization: Bearer <MCP_TOKEN>`. Instead of this header, ChatGPT, Claude and others can
   [connect by OAuth](#connect-chatgpt-or-claude-by-oauth).
10. The directory of people is filled in in the panel, or by asking the agent (`set_person`); recognition is set up in the panel. Writing in Telegram is off
    until you choose a level in the settings.

[`deploy.sh`](#updating-deploysh) does steps 2 and 4 by itself, but the folder with a filled `.env` and the network of step 3 have to be there before it.

### Hand over a file to send

A file too big for a tool call is first handed over by an agent that has a terminal, with the key `MCP_TOKEN` (the key of a [connected
app](#connect-chatgpt-or-claude-by-oauth) does not work here):

```bash
curl --fail-with-body --data-binary @report.pdf -H "Authorization: Bearer $MCP_TOKEN" https://<agent domain>/upload
# {"upload": "<number>", "size": 48213}
```

The number goes into `send_message`: `file={"name": "report.pdf", "upload": "<number>"}`. It is good for an hour, or for as little as two minutes when there are
too many other files. Refusals: 400, the file is empty; 401, the wrong key; 403, no account has the level `send`; 408, it took longer than 5 minutes; 409, too
many files are waiting; 413, it is bigger than 10 MB. Two files are taken at a time, the rest wait. If the proxy in front of `gateway` has a smaller limit on
the body of a request, raise it for `/upload`.

## Connect ChatGPT or Claude by OAuth

This follows the published pages of OpenAI and Anthropic and the MCP specification of 2026-07-28; it has not been checked with the real ChatGPT and Claude yet.

1. In `.env` set `MCP_ORIGIN=https://<agent domain>`, and `ADMIN_ORIGIN` to the address of the panel, also `https`. Then run `docker compose up -d`. `MCP_TOKEN`
   works as before.
2. On the agent's domain the proxy has to let through to `gateway:8080` not only `/mcp` but also `/.well-known/oauth-protected-resource`,
   `/.well-known/oauth-protected-resource/mcp`, `/.well-known/oauth-authorization-server`, `/oauth/token` and `/oauth/revoke`, without a sign-in page of its
   own. If there is an IP allowlist, add the published addresses: [OpenAI](https://developers.openai.com/api/docs/guides/ip-addresses) (the line about ChatGPT)
   and [Anthropic](https://platform.claude.com/docs/en/api/ip-addresses) (Outbound). They change from time to time. Do not open the panel's domain to them: only
   your browser goes there.
3. On the panel's domain the proxy has to return, after the sign-in, to the same address `/oauth/authorize` with everything that follows the `?`. If it has lost
   that, the panel says that the app does not ask in the right way: sign in to the panel beforehand and start again in the app.
4. Check it. The first command has to show an address with `/mcp` in `resource`, the second a line `WWW-Authenticate` with `resource_metadata`:
   ```bash
   curl -s https://<agent domain>/.well-known/oauth-protected-resource/mcp
   curl -si https://<agent domain>/mcp | grep -i www-authenticate
   ```
5. In the app, add a connector with the address `https://<agent domain>/mcp`, exactly this one: you can copy it in the panel, Agent > "Connected apps". The
   panel opens: check the site and press "Connect".

Connecting the same app a second time replaces the first connection. So one program on two computers (Claude Code, for example) would keep pushing itself out:
leave `MCP_TOKEN` on the second one. An app that has not called for 60 days has to be connected again. After a change of `MCP_ORIGIN`, every app has to.

### A new message wakes an app

A connected app can learn by itself that something has been written in a chat: ChatGPT, for example, subscribes to events of an MCP server. This follows the
page of OpenAI and the extension MCP Events (SEP-3415, still Beta); where they differ, OpenAI's page wins. It has not been checked with the real ChatGPT yet.

1. In the panel, in the menu of a chat, choose "Allow waking apps". The chat has to be saved, open and seen by agents. Until at least one is chosen, an app sees no
   events. An app connected earlier may remember that there are none: after the first chosen chat, refresh the list of the server's tools in it.
2. In the app, ask it to watch for new messages. It subscribes by itself and renews the subscription every day.
3. In the panel, Agent > "Connected apps", see what it is subscribed to and whether there were errors.

`courier` has to reach the site of the app, `https` and port 443; nothing has to be opened on your side. While an app is subscribed, it [writes nothing at
once](security.md#a-new-message-wakes-an-app).

## Accounts

**Connect one more** in the panel, Accounts > "Connect an account" ([panel.md](panel.md#connecting-an-account)). No commands on the server are needed: the
collector takes the sign-in over within seconds.

**Sign in again** (the session was ended, the key was replaced) with "Sign in again" on the card of the account. Only the same Telegram is accepted.

`docker compose run --rm login` is a spare way, for account 1 only, when the panel cannot be reached. It cannot put in the session of another Telegram: the
collecting of the account stops, with an alert, until you sign in again with the same account.

**Turn an account off** (the panel has no button for it). What agents have scheduled in it Telegram sends anyway, and nobody can cancel it any more, so first
choose "Only read" for this account and wait until the journal shows that it is cancelled. Then, on the server:

```bash
docker compose exec -T db psql -U reader -d reader -c "SELECT id, title, enabled FROM core.account_titles"
docker compose exec -T db psql -U reader -d reader -c "UPDATE core.accounts SET enabled = false WHERE id = 2"
```

The collector stops the process of the account within seconds; the agent, the panel, parsing, recognition and alerts stop seeing it in about 15 s. The data and
the sealed session stay, storage times do not apply to an account that is off, and you have to end the session in Telegram yourself (Settings > Devices). To
turn it back on, set `enabled = true` or connect the same Telegram from the panel again.

**How many accounts.** There is no hard limit, but each account is one more process of the collector, and they share:

- the 1.5 GB of memory of the container: look at `docker stats` after each new account;
- the 100 connections Postgres allows: the process of an account takes up to 4 of its own. All the other services together may take about 60, however many
  accounts there are. So there is enough for 9 accounts even in the worst case.

## Updating (deploy.sh)

From a working computer with bash that can reach the server by ssh as root (the script gives folders to other owners and does not use `sudo`):

```bash
git pull && DEPLOY_HOST=<ssh-alias> ./deploy.sh
```

Set `DEPLOY_DIR` if the stack is not in `/opt/stacks/tg-reader`. The script:

1. checks Docker Compose (2.21+) and `MCP_TOKEN` (your own, not the example), and gives `.env` the mode 600;
2. unpacks the new version beside the old one, in `.next/`, builds the image (together with the panel, so the server needs access to the npm registry; about
   half a minute on 2 cores) and runs the offline tests in it;
3. generates the missing or weak passwords of the roles, `CONNECTOR_TOKEN` and `INTERNAL_TOKEN` in `.env`; if `TG_API_ID` and `TG_API_HASH` are not there,
   copies them once from `data/session.api` (the values are not printed);
4. makes the folders `backups`, `data`, `media` and `secrets` with the right owners and leaves what is in them alone. Keys: if there are none, it makes a pair
   and writes `WARNING: copy secrets/master.key offline`; if there is only `master.key`, it makes `master.pub`; if there is no `master.key`, or a folder in
   place of the file, it stops;
5. puts the new files and image in place of the old ones; the old ones wait in `.prev/` until step 6 is over;
6. starts the database (recreates it only if its settings have changed) and checks whether data has to be moved;
7. recreates the other services, and `digest` too if it is running;
8. waits 20 s, checks that all the services are running and that there are no errors in the logs since the start. If all is well, it says `deploy ok`.

| How the deploy ended | What it means |
|---|---|
| `NOT DEPLOYED`, then `the version in use ... keeps running` or `the old version are in place again` | The files and the image of the old version are in place. The reason is in the output above. If a service is stopped: `docker compose up -d` |
| `NOT DEPLOYED: the database is already moved or does not answer` | The connection broke while the database was being moved. The new version stays in place, services may be stopped: deploy again, do not start the old version |
| `NOT DEPLOYED: there was no version here before` | A first installation, and the database did not start. Remove the cause given in the output and deploy again |
| `NOT DEPLOYED: starting ... failed` without any of the lines above | The new files are already in place, but not all the services have started. Remove the cause and deploy again |
| `NOT RUNNING: ...` or `The new version is running, but with the errors above` | The new version is already running, look into the error in the output |

If the connection to the server broke, there is no message to see: look at `docker compose ps` on the server.

The collector adds what is missing in the tables, roles and views (`schema/*.sql`) by itself at every start. Databases of versions before 1.1.0 had to be moved.
The public repository begins with 1.1.0, so only the author's own servers need that, and only the [Ukrainian file](uk/operations.md) describes it.

### Updating from 1.1.0

Run `deploy.sh` as always. Nothing has to be moved: the database is only added to, and `MCP_TOKEN`, the level of writing, the closed chats and the chats where
the agent writes at once stay as they were. The new things ("Only chosen", OAuth, events) are off until you turn them on. What changes at once:

- there is a new service, `courier`, with the password `COURIER_DB_PASSWORD`. `deploy.sh` adds it to `.env` by itself; if you update by hand, add your own
  `openssl rand -hex 24`. While `MCP_ORIGIN` is empty, `courier` sleeps;
- `AGENT_LANG` is now also the language of the panel, the digest and the errors of a sign-in. With `en`, as in `.env.example`, they become English;
- there are more tools: connect the agents again or start a new chat, because they read the list when they connect;
- for the agent to send files from its own computer, the proxy on the agent's domain has to let through `POST /upload` with a body of up to 10 MB.

### Going back to 1.1.0

The database does not have to be restored: 1.1.0 does not see the new tables, and after the next update they work again. But there are new things it does not
know, so first, while the new version is still running:

1. Cancel what agents have scheduled: one by one in the journal (the Agent page), or all at once by choosing "Only read" in Settings for each account with
   "Cancel the scheduled messages" ticked. Wait until the journal shows it as undone. Otherwise Telegram will send it, and 1.1.0 can neither show nor cancel it.
2. Answer the requests that are waiting. A request with a file, a time or formatting is shown by 1.1.0 as broken.
3. If "Only chosen" is on, close the chats the agent must not see: 1.1.0 does not know this mode and shows agents every chat that is not closed. Or put a new
   `MCP_TOKEN` into `.env`: with the old one the agent does not get in.

Then deploy the old version, **all the services together**. Do not take a single service back: `mcp` of the new version with the collector of 1.1.0 would send a
scheduled message at once.

```bash
git checkout v1.1.0 && DEPLOY_HOST=<ssh-alias> ./deploy.sh
```

Right after that, on the server:

```bash
docker compose exec -T db psql -U reader -d reader -c "DELETE FROM core.app_grants" -c "DELETE FROM u_1.outgoing"
```

The first part removes the connected apps (they do not work with 1.1.0 anyway), the second the files that were waiting to be sent. The daily copy of 1.1.0 does
not know that they have to be left out, and would take them, together with the keys that events are signed with; it makes its first copy 10 minutes after the
start.

Going back and updating again have been checked on a test server with invented data and no Telegram: `deploy.sh` took about a minute and a half each way,
and nothing was lost. Nobody has done it on a working server yet.

### By hand, without `deploy.sh`

Make a [full copy](#full-copy) of the database, update the files, then start the collector first (it gives the others their new rights and views when it
starts):

```bash
grep -q '^COURIER_DB_PASSWORD=.' .env || echo "COURIER_DB_PASSWORD=$(openssl rand -hex 24)" >> .env   # not in the .env of 1.1.0
docker compose build
docker compose up -d --no-deps collector && docker compose up -d
docker compose up -d --no-deps --force-recreate gateway   # read mcp/nginx.conf.template again
```

## Backups

Once a day `backup` runs `pg_dump` into `backups/reader-<yyyymmdd-hhmm>.dump` (the time is UTC). If that fails, it tries again in 15 minutes. It deletes old
copies only after a new one has been made, when `BACKUP_KEEP_DAYS` full days have passed: with 14, a file goes on day 15-16.

What the copy does not have:

- `media/`, `.env` and `secrets/master.key`: keep them separately. The Telegram session is sealed in the copy and cannot be opened without this key;
- the parsed rows of files (the indexer makes them again from `media/`) and the recognition keys (enter them in the panel again);
- files that were waiting to be sent: a request with such a file is not carried out after a restore, the agent has to ask again;
- connected apps: an old copy would bring back access you have already revoked. Connect them again after a restore.

A copy holds the whole archive of your messages. Take it off the server only encrypted, for example:

```bash
age -r <public-key> backups/reader-20261218-0300.dump > reader-20261218-0300.dump.age
```

### Full copy

Make one before risky changes. It has the parsed rows, the recognition keys and the connected apps too (after restoring one, check the list of apps in the
panel):

```bash
(umask 077 && docker compose exec -T db pg_dump -U reader -d reader -Fc > backups/pre-<name>.dump)
```

Such copies are not removed by themselves: delete them when you are sure you will not need them.

### Restoring

The order is the same for this server and for a new one. Run the commands one at a time.

1. **Only on a new server.** Follow the [installation](#installation) up to step 4 with the `.env` you have kept. Before the command `keygen`, put the
   `master.key` you have kept into `secrets/` (`chown 10002:10002 secrets/master.key`), and the files you have kept into `media/`
   (`chown -R 10002:10002 media`). Then start the database and make empty roles (the collector gives them their passwords):
   ```bash
   docker compose up -d --wait db
   docker compose exec -T db psql -U reader -d reader -c "CREATE ROLE mcp_app; CREATE ROLE agent_ro; CREATE ROLE indexer_app; CREATE ROLE admin_app; CREATE ROLE recognizer_app; CREATE ROLE connector_app; CREATE ROLE courier_app"
   ```
2. **Only on the present server.** Make a [full copy](#full-copy) of the present database and stop everything that works with it (the second line is for those
   who use `digest`):
   ```bash
   docker compose stop collector connector courier mcp notifier indexer admin recognizer backup
   docker compose --profile digest stop digest
   ```
3. Check that the file of the copy is whole, and restore it into an empty database:
   ```bash
   docker compose exec -T db pg_restore -f /dev/null < backups/reader-20261218-0300.dump && echo "the copy is whole"
   docker compose exec -T db psql -U reader -d postgres -c "DROP DATABASE reader WITH (FORCE)" -c "CREATE DATABASE reader"
   docker compose exec -T db pg_restore -U reader -d reader < backups/reader-20261218-0300.dump
   docker compose up -d collector admin
   ```
4. The agent's limits have also gone back to the day of the copy: the closed chats, "Only chosen", the level of writing and the chats where it writes at once.
   Check them in the panel, and only then start the rest, `mcp` among them (`digest` separately, if you stopped it):
   ```bash
   docker compose up -d
   docker compose --profile digest up -d digest
   ```

Do not restore over a database that is there (`pg_restore --clean`): new tables stay, rows are doubled, and the collector does not start.

After a restore:

- the collector reads messages newer than the copy from Telegram by itself. If somebody signed in to the account again after the copy was made, the session in
  the copy may no longer work: sign in once more;
- if an account was connected after the copy was made, delete its folder `media/acc_<id>` and connect it again: otherwise the next new account gets the same
  number, together with somebody else's files;
- if the files in `media/` are gone, tell the collector to download them again (within the storage time), with its own `acc_<id>` for each account:
  ```bash
  docker compose exec -T db psql -U reader -d reader -c "UPDATE acc_1.messages SET media_status = 'pending', media_path = NULL, media_tries = 0 WHERE media_status = 'stored'" -c "DELETE FROM acc_1.doc_files WHERE error IN ('файлу немає на диску', 'the file is not on the disk')"
  ```

## Monitoring

The notifier writes to the owner through the bot. In the quiet hours (from 21 to 8 by default) it sends nothing but requests of the agent: what happened at
night comes in the morning. It tells you when:

- the collector has been silent for more than `STALE_MIN` minutes, or has never started working after the account was connected (each account separately, with
  its name);
- an account has been signed out of Telegram: one alert about the sign-in, without a separate "not working";
- the key of the session does not fit, or the file of the session cannot be read: one for the whole collector;
- some chats could not be read in two passes in a row: all of them in one list;
- the indexer has not been working for over 30 min;
- there has been no backup for over 36 hours;
- the directory, groups of people, rules of chats, decisions, settings or something in Telegram was changed by somebody other than the owner, usually the agent
  (up to 15 changes in one message);
- the agent asks for something to be confirmed: at once, in the quiet hours too (then without a sound), with the whole text and a link to the panel.

It reminds you of the same problem once in 12 hours, and if the problem has passed and come back, it writes at once. "Not working" is over once the collector
has worked for more than 10 minutes. About chats that cannot be read it writes once; again when one more such chat has been added, when a chat was readable for
over an hour and broke again, or after a restart of the collector (no more than once in 12 hours). Whether it is over can be seen in the panel, on the Chats
page.

The state is shown in the panel (the main page) and to the agent by `service_status`. Logs: `docker compose logs -f <service>`; the lines of an account's
process have its number, for example `collect[2]`.

The log of the agent's calls is `tool_calls`; it can be analysed through the agent too. Of a database error in a query of `sql` it keeps only the type, because
the text may quote messages.

```sql
SELECT tool, count(*), sum((error IS NOT NULL)::int) AS errors, round(avg(ms)) AS ms
FROM v_tool_calls WHERE at > now() - interval '7 days' GROUP BY 1 ORDER BY 2 DESC;
```

## Resources

Memory limits in compose: `mcp` and `collector` (all accounts together) 1.5 GB each, `indexer` 1.25 GB, `db` and `recognizer` 1 GB each, `digest` 384 MB,
`connector` and `backup` 256 MB each, the rest less. Each process of Postgres has up to 384 MB of its own memory. Disk: `media/acc_<id>/` of each account up to
its `MEDIA_MAX_GB`; the database is mostly the parsed rows of files (about 1 GB for 600 files in 90 days), the texts of messages are megabytes.

## Common problems

| Symptom | What to do |
|---|---|
| `deploy.sh`: `Docker Compose 2.21 or newer is needed` | Update Docker Compose. Nothing has been changed yet |
| `deploy.sh`: `address already in use` | Another container has taken a fixed address, `docker network inspect tg-reader_internal` shows which. Stop it, deploy, then start it again |
| `deploy.sh`: `NOT DEPLOYED: secrets/master.key is missing or is a directory` | Remove the empty folder that is in place of the key (`rmdir`) and put `master.key` back from the offline copy; `master.pub` is made by itself. If the key is lost, see [a new key](#a-new-session-key) |
| The collector does not start, the logs have `TG_API_ID must be a number` (or `OWNER_ID`) | The value in `.env` is not a number; most often `TG_API_ID` and `TG_API_HASH` are swapped |
| The collector keeps restarting, the logs have `placeholder or too short` | The password of a role in `.env` is the example or too short; `deploy.sh` replaces it, or run `openssl rand -hex 24` by hand |
| `mcp`, `admin` or `courier` do not start, the logs have `MCP_ORIGIN must be like` or `MCP_ORIGIN needs ADMIN_ORIGIN` | Correct `.env`: [what the address has to be](configuration.md#env-networks-and-the-panel) |
| The logs of `courier` have `courier_app cannot log in` | `COURIER_DB_PASSWORD` is missing in `.env` or was changed while the collector was running: put it in and restart both, `docker compose up -d collector courier`. Once or twice at the very first start it is normal |
| The logs have `the database is being read, waiting to update its layout` | A service is starting while a long query of the agent or a backup is running. It keeps trying by itself, for up to 10 minutes; there is nothing to do |
| "The chat reader cannot open the Telegram session" | `secrets/master.key` is not the one that sealed the session, or uid 10002 cannot read it. Put the right one back, see [a new key](#a-new-session-key) |
| "The chat reader is not signed in to Telegram" | The session has been ended (Telegram > Devices), or nobody has signed in yet. Panel > Accounts > "Sign in again". Without the panel, for account 1 only: `docker compose run --rm login`, then `docker compose restart collector`. Until you sign in, nothing new is saved, but turning chats off, "Delete what is saved" and storage times still work |
| "The file of the Telegram session in the folder data cannot be read" | Correct the permissions (uid 10002 reads it), or remove the file `data/session.sealed` or `data/session`: until it can be read, the collector takes no new sign-ins |
| "The file of the Telegram session (session.sealed) is damaged or sealed with another key" | The file from `login` was not taken, the collector works with the previous session. Remove the file or run `login` once more |
| "Cannot read chat ..." | Look at the chat in Telegram itself: the account probably has no access to it any more. If you do not need it, turn it off in the panel |
| After a sign-in the panel shows "The collector is picking up the account" for a long time, or "the collector does not answer" | The collector is not running, or `secrets/master.key` is missing or damaged (then there is an alert): the sign-in waits in `core.logins` and is taken by itself |
| The panel: "another sign-in is under way" | An earlier sign-in was abandoned without cancelling. Wait as long as the panel says, or `docker compose restart connector` |
| The panel: "the sign-in service does not answer now" | `docker compose logs connector`; check that `CONNECTOR_TOKEN` is set |
| The panel: "TG_API_ID and TG_API_HASH are not set on the server" | Add them to `.env` and run `docker compose up -d connector collector` |
| A file is "being parsed now (or the parsing did not finish)" | If it is new, wait a few minutes. "The parsing did not finish in two tries" means it is not tried again: the parser itself probably crashes on it |
| A file is "protected with a password" | Its author set the password; you need a copy without one |
| The agent does not see a new chat | Is it in a folder that is saved, or turned on in the panel: `chat_rules` shows the rules. Is it closed to the agent (the panel, the tab "Closed"). Is "Only chosen" set on the Chats page: then you have to show a new chat to the agent yourself |
| The agent says it cannot write in Telegram, or does not see the tools for it | Writing is off: panel > Settings, "What the agent may do in Telegram". After a change of the level start a new chat with the agent or connect it again: it reads the list of tools when it connects |
| The agent says the owner has not given his permission to write in this chat at once | This is about marking as read: choose the chat in the menu next to it, "Allow writing at once" |
| A request was confirmed, but "confirmed too long ago" | The collector was stopped for over 10 minutes after the answer. Check it and ask the agent once more |
| A request in the bot has no buttons | `BOT_BUTTONS=1` turns them on. If the logs of `notifier` have `another program listens to this bot`, another program is using this bot: make a separate one in @BotFather |
| The panel: "Could not connect the app" | The reason is there too. "The app must be given exactly this address": add the connector again with this address, with `/mcp` at the end. "Is the service courier running?": `docker compose logs courier`. "The site ... does not answer": try again in a minute |
| An app does not get to the page of the panel | The proxy on the agent's domain does not let through `/.well-known/...` or the addresses of the app: [steps 2 and 4](#connect-chatgpt-or-claude-by-oauth) |
| An app does not wake up on new messages | Is the chat chosen in the panel, and is there a subscription in "Connected apps"; the last error is there too. An event goes out after the message is saved, that is, in up to a few minutes, and after a stop of over an hour old ones are not sent. How many were accepted: `docker compose logs courier` |
| A connected app asks for confirmation where another agent writes at once | Messages wake it: [that is how it should be](security.md#a-new-message-wakes-an-app), also for a day after the subscription ends |
| The bot: "the same key came twice within a minute" | If the app keeps working, the answer was lost on the way and there is nothing to do. If it asks to be connected again, revoke it in the panel first |
| The bot: "app ... is cut off: its old key was used again" | Somebody may have a copy of the key. The access is already gone; if you need the app, connect it again |
| Recognition has stopped | Panel > Settings: the reason is next to the key (no money left, the key is not accepted, the monthly limit). "The service does not answer": wait, the queue goes on by itself; "the service rejects every file": check the chosen model |

### A new session key

A new sign-in helps only when `secrets/master.key` and `secrets/master.pub` are one pair: the second file seals the session, the first opens it.

1. If you have the right `master.key`, put it in place, give it to the application (`chown 10002:10002 secrets/master.key`) and delete `master.pub`. If you do
   not, delete both and get ready to sign in to every account again.
2. The command `keygen` from step 4 of the [installation](#installation) makes `master.pub` or a new pair. Copy a new `master.key` offline.
3. Recreate the containers, because they hold on to the old files: `docker compose up -d --force-recreate collector connector`.
4. Only with a new pair: panel > Accounts > "Sign in again" on every account.

## Releasing

The light edition gets to PyPI, and what `server.json` says of it to the [MCP registry](https://registry.modelcontextprotocol.io), from GitHub Actions
(`.github/workflows/publish.yml`) when a release is published on GitHub. There is no password or token: both recognize the workflow itself.

Once, before the first release:

1. [pypi.org](https://pypi.org): an account with two-factor sign-in. Account > Publishing > a new pending publisher for GitHub: project `tg-reader-mcp`, owner
   `starychenko`, repository `tg-reader-mcp`, workflow `publish.yml`, environment `pypi`. It does not reserve the name until the first publication.
2. GitHub > Settings > Environments > `pypi`, with yourself in Required reviewers: without that a release goes to PyPI with no last question.

For every version:

1. The same number in `pyproject.toml` and twice in `server.json` (`tests/texts.py` compares them), a section in `CHANGELOG.md`, all in `main`.
2. A release on GitHub with the tag `vX.Y.Z`, the same number: with another one the workflow stops.
3. Actions > publish > Review deployments > Approve.

A number can be used on PyPI only once, even if the version is deleted: a mistake is corrected only by the next number.

## What not to do

- `chown -R` on the whole folder of the stack: `pgdata` and `backups` belong to uid 70, `data`, `media` and `secrets` to uid 10002.
- `docker compose up` without the keys in `secrets/`: empty folders appear in their place.
- Opening `admin` or `gateway` to the internet without a proxy that signs people in.

## Taking access away

**The server in Telegram:** Settings > Devices > "Reader (server)", in each account separately.

**Writing in Telegram:** panel > Settings > "Only read". It works at once, also for what is confirmed but not yet done. Telegram would send what agents have
scheduled by itself, so the panel says how much of it there is and cancels it unless you clear the tick. The collector does the cancelling: if it is not
running, start it or delete what is scheduled in Telegram itself.

**An app connected by OAuth:** panel > Agent > "Connected apps" > "Revoke". It works from the next call. What the app has scheduled Telegram sends anyway:
cancel it in the journal on the same page. To cut them all off at once, empty `MCP_ORIGIN` and run `docker compose up -d`: with the same address they come back,
so revoke the ones you do not need.

**An agent with `MCP_TOKEN`:** put a new `MCP_TOKEN` into `.env` (`openssl rand -hex 24`) and recreate both services. `docker compose restart` will not do: it
does not read `.env` again, and the old token keeps working.

```bash
docker compose up -d gateway mcp
curl -s -o /dev/null -w '%{http_code}\n' -H 'Authorization: Bearer <old token>' https://<agent domain>/mcp   # has to be 401
```

Put the new token into the settings of the agent.
