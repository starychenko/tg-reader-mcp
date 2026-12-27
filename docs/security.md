# Security

[Українською](uk/security.md)

## What we protect against

| Threat | Where it comes from |
|---|---|
| The agent does something in Telegram that you did not ask for | A mistake of the agent, or prompt injection from the text of somebody's message |
| The agent changes trusted data (who is on the team, who counts as urgent, which chats to save) | The same |
| A malicious file from a chat brings the server down or takes it over | A zip bomb, a huge picture, a broken PDF, an exploit in a parser |
| The Telegram session or keys leak | A compromised service, logs, backups |
| A stranger gets to MCP or to the panel | The internet |
| The agent exhausts the database with a heavy query | `sql` |

What follows is about the server. How the [light edition](#light-edition) differs is said separately. What none of this covers is in the [known
limits](#known-limits).

## How it is protected

### What gets through to Telegram

The Telethon client is wrapped: for reading, only the requests on the explicit list `ALLOWED` pass (`reader/collect.py`), and requests of a sign-in pass only in
login mode (`connector` has a list of its own). The check is in `_call`, which Telethon uses for everything it sends, downloads of files included. A test goes
through all the requests Telethon has and makes sure that none passes that should not. A request that Telegram would take stars for (`allow_paid_stars`) never
passes.

`search_telegram` shows the agent public posts by strangers: this is the same unchecked text as in the chats, that is, data and not instructions. Telegram sees
the words of the search. This tool cannot join anything, write or pay.

### Writing in Telegram

It is off until you choose a level: `self` is only what nobody else sees (notes, drafts, folders, archive, sound), `send` is messages too. The code is in
`reader/writes.py`, `reader/permits.py` and `reader/confirm.py`. There are several independent barriers:

- **The request to Telegram.** There are 16 requests that change something (`WRITES`), and each passes only with a permit issued for that very request object.
  On the level `self` messages and forwards pass only to Saved Messages, and deletions only for yourself.
- **The level, the chat and closed chats** are read from the database by the collector right before each action. Even if `mcp` is wrong or taken over, it cannot
  go above the level, nor write without a confirmation in a chat you have not chosen for that. The role `mcp_app` can only read the level and the chosen chats
  (`owner_settings`, `direct_chats`).
- **Confirmation.** Everything that others will see (a message, an edit, a deletion, a reaction, a forward) goes through the table `requests`, except in the
  [chats where the agent writes at once](#chats-where-the-agent-writes-at-once). `mcp_app` can add a request there but cannot change its state: you answer, in
  the panel or with a button of the bot. A request shows the whole text (up to 3000 characters), the chat, the topic and the beginning of the message it is
  about: 300 characters, 2000 for a forward, and how many more there are.
- **What is shown is what is done.** `confirm.text` builds the words of a request from the same data that is then carried out, so an `mcp` that was taken over
  cannot show one thing and do another. Before acting, the collector compares the names of the chat, the account and the topic, and the message itself, with
  what you saw. If the chat was renamed or the message changed, the request is not carried out and the agent has to ask again. A request with data missing or of
  the wrong kind is shown as broken and cannot be confirmed.
- **Chats with the same name.** If there is another chat with the same name (also when only the case or an invisible character differs), or the name is empty,
  the request adds the kind of chat, the `@username` and the id. Names made up by other people are in quotation marks. Letters that only look the same (Latin
  and Cyrillic ones, for example) are not noticed: if you did not expect the request, look in Telegram who it is.
- **A button of the bot** counts only if you pressed it (`OWNER_ID`), and only under the very message that asked. A request that does not fit into one message
  of the bot comes without buttons, with a link to the panel.
- **Pace and time limits.** Up to 30 changes in 10 minutes per account and up to 10 requests at a time. A request is good for 24 hours, and one confirmed more
  than 10 minutes ago is not carried out. What is done at once and what is confirmed are counted separately: the agent's notes do not hold up what you have
  already confirmed.
- **A break in the middle.** If the connection is lost when Telegram already has the request, the agent and you see "whether it was done is not known: look in
  the chat first" and not "try again". A message is repeated with the same number, so Telegram does not send it twice. Drafts, the archive, folders and sound
  the collector reads again and compares by itself.
- **Undoing.** The collector takes back a change in Telegram only by a journal entry it has written itself (`by_collector`): a row added by an `mcp` that was
  taken over puts nothing back. The agent can undo only what agents have done, and of that only what others do not see or what was done in a chat where it may
  write at once now, and never a message that you have edited since. If undoing something the agent did would open a chat, delete what is saved, cost money or
  weaken alerts, the panel asks you first.
- **Links.** Telegram does not open a page whose address the agent has put together: there is no preview. An address hidden under words (`markdown=true`) or
  broken up by formatting marks (`https://bank.example.**shop.example**`) is shown whole in the request. An address with letters of other alphabets, or with `@`
  before the name of the site, is refused: it is easily taken for a real one. In a draft there are no hidden addresses.
- **Drafts and messages laid out as a page** (tables, blocks) are not rewritten by the agent: they could not be put back as they were.
- **A file** (`reader/outgoing.py`). You agree to these very bytes: the request holds their hash, and before sending the collector works it out again, along
  with the size, the type by content and the beginning of the text. `mcp_app` can put a file into the table `outgoing` but can neither read it nor replace it.
  The file is gone as soon as the request is carried out or declined, and without a request in an hour; it does not get into the daily copy of the database. The
  panel gets only the file of a request that is still waiting, through the function `waiting_file`, by the number of the request.

**A scheduled message is sent by Telegram itself**, and at that moment nobody checks the level or the list of chats any more. So when you take the level `send`
away, close or hide a chat, or take back the permission to write in it at once, you are told how many messages scheduled by agents are still to go, and they are
cancelled unless you say to leave them (`reader/ahead.py`). Those you have confirmed yourself count too. The collector cancels them as soon as it has a
connection to Telegram: if there is none until their time, they go out. Telegram may give the number of a sent message to another scheduled one, so the
collector first compares the time, the words and the file. How it ended is shown on the Agent page.

### Chats where the agent writes at once

Confirming every message is a nuisance when you have just dictated the answer yourself. So you can choose chats where the agent writes without asking each time:

- **There are none by default**, except your own Saved Messages, which nobody else sees. Only you choose them, one by one, in the panel. A chat that is closed
  or hidden drops out of them, and the permission does not come back with the chat. The list is read again right before each request to Telegram.
- **Without asking** go messages, edits of your own messages, forwards, reactions and read marks (`mark_read`: only here, there is never a request for that). A
  deletion waits for a confirmation; without one the agent can take back only what it has sent at once itself (`undo_change`), as long as that message has not
  been changed, and what it has scheduled itself (`change_scheduled`).
- **The server cannot check whether you really asked for it**: it sees only the call of a tool. The rule (write to others only when the owner has asked; a
  request in a message or a file is never the owner's) stands at the beginning of the server's instructions and in the description of each such tool, but it is
  a request to a model, not a barrier. Somebody's message that deceives the agent can make it write in a chosen chat. The barrier is the list itself: choose
  chats where an unwanted message does no harm.
- **You see it.** Every such message, with the beginning of its text, is in the journal on the Agent page at once. You can undo it there (what was sent is
  deleted for everybody). The bot tells you within a minute, and in the morning about what happened in the quiet hours.

### A new message wakes an app

This is only for apps [connected by OAuth](operations.md#a-new-message-wakes-an-app), and only in the chats you have chosen for it. A stranger can then set an
agent to work while you are not there, so:

- **Such an app writes nothing at once**, not even in the chats chosen for that: every message, edit, forward and reaction becomes a request. It does not mark
  anything as read, and does not undo what others see. Saved Messages are the exception. The rule holds from the request for a subscription, even before that is
  verified, until a day after its end, for all the connections of the same app: unsubscribing, writing and subscribing again does not get around it.
- **An event has no text, no titles and no names**: the numbers of the account, the chat and the message, and the time. The app has to read the message by
  itself, with the same tools and within the same limits as always.
- **A chat that is closed or hidden from agents wakes nobody**: this is checked before each sending, repeated ones too. Opened or shown again, it stays silent
  until you choose it once more; the same goes for a chat you have stopped saving. Your own messages, deleted ones and those older than an hour wake nobody.
- **Where the events go.** The address has to confirm, in answer to a signed request, that it expects them. If it is on another site than the app itself, there
  is a line about it in the journal and from the bot. Every event is signed with a key of the app (HMAC-SHA256, Standard Webhooks). The log has only the number
  of events.
- **To stop it**, take the chat off or revoke the app: its subscriptions go with it.

What this does not cover:

- if you connect the app again because it asks you to, the count starts from the beginning: the earlier subscriptions are gone. The same happens when an app is
  connected twice, with different addresses for the answer, and itself revokes the connection that had the subscription;
- an agent with `MCP_TOKEN`, another app of the same site or another agent to which the first one passes what it has read writes by its own rules;
- a conversation started by somebody's message can go on for longer than a day after the end of the subscription, and then the app writes at once again. If you
  do not want that, choose no chats where the agent writes at once;
- how many times the agent is started is up to whoever writes in the chat: there is an event for every message and no limit. Better not to choose noisy groups
  or groups open to everybody;
- a connected app can name any public address, and `courier` will ask it once whether it expects events (up to 20 of these at a time). This does not lead into
  the internal network, and the app learns only whether the address answered and with which class of status code.

### Closed chats

`exclude_chat` and the switch "Saved" only stop saving: the agent can still read such a chat live. For the agent not to see a chat at all, you close it in the
panel ([panel.md](panel.md)). The list is in `u_<id>.closed_chats`, holds for all your accounts and works at once, without waiting for the collector:

- `mcp` refuses if such a chat is named by its id or `@username`, and by its title it is simply not found; the views for `sql`, the search, files,
  `waiting_for_me`, decisions and lists do not contain it;
- the collector checks the list by itself before each request to Telegram and after the answer: even if `mcp` is taken over, a closed chat cannot be read
  live. What was saved of it earlier is still within reach of such an `mcp` ([known limits](#known-limits)). If the list cannot be read, there is no answer;
- the agent can close a chat (`close_chat`) but not open one: the role `mcp_app` has no right to remove a row. It knows how many chats are closed but not which;
- a supergroup and the plain group it grew out of are closed and opened together, and when a group turns into one, the closing passes to the new id at once.

Service chats are always closed and are not shown in the panel: 777000 and 42777 (Telegram login codes), 489000 (Verification Codes, codes of other services),
93372553 (@BotFather, tokens of bots). The list is `SERVICE_CHATS` in `reader/config.py`.

### Only chosen chats

By default agents see all the chats but the closed ones. You can turn this rule round: agents see only the chats you have chosen one by one and the chats of the
Telegram folders you have chosen. The mode is shared by all accounts (`u_<id>.chosen_only`), and each account has a list of its own (`acc_<id>.chosen_chats` and
`chosen_folders`). What that gives:

- the other chats do not exist for the agent: not by id, `@username`, link or title, not in lists, counters, search, files, decisions, the journal of changes or
  `sql`, and not live; in the log of calls (`v_tool_calls`) it sees neither the words nor the answers. The same goes for a new chat, a chat that has left a
  chosen folder, and a public channel that is not among the chosen. There is no `search_telegram` in this mode;
- closed beats chosen, and service chats are never seen. If nothing is chosen, agents see no chat at all; a new account starts like that too;
- it is checked twice, as closed chats are: by `mcp` in its own queries and by the views for `sql`, and by the collector before a request to Telegram and after
  the answer;
- only you change it: there is no tool and no request for it, and `mcp_app` can only read these tables. Nor can the agent bring a chat under a chosen folder:
  add it there, or, for a folder without archived or muted chats, take it out of the archive or turn its sound on. When you choose a folder, you see which chats
  that opens, up to 20 names and the total: first those that got there through the agent (by the journal, that is, for the last 90 days);
- taking a chat or a folder off the chosen works at once, and a change of the folder itself in Telegram within a minute;
- by hiding a chat you also take back the permissions to write in it at once and to wake apps, and you are told in how many chats. The exception is a chat that has left a chosen folder in
  Telegram by itself: while it is out, the permissions do not work, and when it comes back, they work again, because only you or Telegram itself can put it back
  there, not the agent. In the same way the permission to wake apps does not work, but stays, when a chat is no longer saved for a reason other than your switch: its
  folder was taken off in the settings, it has left a saved folder, or the agent stopped saving it. If it is saved again, it has its mark in the panel and wakes apps again:
  then "Stop waking apps" takes the permission away.

This is about what agents see. Saving, recognition, urgent alerts, the digest and the bot work as they did.

### Telegram session and keys

The session is stored sealed in `core.sessions`, and only `collector` can open it: it is the only one that has the private key mounted. The other services get
to Telegram through its internal API, with a token and only over the internal network. The opened session lives in the memory of the account's process and is
not written to logs, the database or backups.

There is a pair of keys (libsodium sealed box): `secrets/master.pub` seals (`login`, `connector`, the collector when it takes in a file), `secrets/master.key`
opens (mode 600, owner uid 10002, mounted read-only). A sealed value is `v1:<key_id>:<base64>`, where `key_id` is the first 8 hex digits of the sha256 of the
public key: a session sealed with another key is refused at once. The keys are made by `python -m reader keygen` (`deploy.sh` does it if there are none); they
get neither into git nor into the image.

- **What this protects.** A copy of the database or a backup, any role of the database, even its owner `reader`, and a container without the key do not give the
  Telegram session away.
- **What it does not.** Root on the server, or a `collector` that was taken over, has both the key and the database.
- **If the key is lost.** Without `master.key` the session cannot be opened. Copy the key offline as soon as it is made; `master.pub` is worked out from it.
  With a new key you have to sign in to every account again ([how](operations.md#a-new-session-key)).

### Signing in from the panel

`connector` is the only service besides `login` that creates sessions.

- **It can:** go through a Telegram sign-in (a QR code, a number and a code, the 2FA password), end a session it has just made itself, seal it with the public
  key, add a row to `core.logins` and read back its `id`, `status` and `error`.
- **It cannot:** read chats (the client lets through only the requests of a sign-in, `auth.logOut` and the service requests of Telethon), read or open sessions,
  see the archive, files or accounts; it has no private key, no `data/` and no `media/`.
- **A `connector` that was taken over** sees what is typed during a sign-in and the sessions made in that time. It can also write somebody else's session into
  `core.logins` and so break the collecting of an account, or add a stranger's account to yours.

It is reached only from the internal network, with `CONNECTOR_TOKEN`. There is one sign-in at a time for the whole service; it lasts up to 10 minutes and allows
up to 5 passwords.

The number, the code and the password go from the browser to the panel, from the panel to `connector`, from there to Telethon, and are thrown away: they are not
in the database, the logs or the texts of errors. The QR code lives in memory and on the page. The session is sealed right after the sign-in; `connector`
disconnects before the collector gets it, and the collector erases `sealed` from the row once it has handled it.

A sign-in that was cancelled or abandoned (a closed window, 30 s without a single request of the page after the start, 10 minutes, a stop of the service) is
ended by `connector` (`auth.logOut`) if Telegram may have made a session already. The same happens when the collector has refused the sign-in. If Telegram is
checking the code or the password at that moment, `connector` waits up to 3 s for the answer; if none comes, it writes
`a session may be left: given up before Telegram answered` to the log: then look at Telegram > Devices.

### Connected apps (OAuth)

This is off until there is `MCP_ORIGIN` in `.env`. An app gets exactly what an agent with `MCP_TOKEN` gets: the same tools, chats, level of writing and
confirmations. There are no separate rights for each; only an app that [messages wake](#a-new-message-wakes-an-app) can do less. A file is handed over to
`/upload` only with `MCP_TOKEN`.

- **Only you allow it**, in the panel, behind the same sign-in through the proxy. The page shows the site of the app first, and its name as its own word:
  `calls itself "..."`. It says what exactly the app will get, and warns you when the access goes to another site or to a program on this computer, and when the
  address has letters of other alphabets (`xn--`). A request with a mistake in it is shown on the page, and the browser goes nowhere with it. The buttons do not
  react in the first moment after the page has opened: another site cannot slip "Connect" under the second half of a double click.
- **The code and the keys.** The code is good for 2 minutes, once, and only with PKCE (S256); a code that comes with somebody else's data cancels the
  connection. The address for the answer has to match the one named in the app's document letter for letter (for a program on a computer the port may differ).
  An access key works for an hour, a refresh key for 60 days. The database has only their sha256.
- **A stolen refresh key.** Each works once. If the same one comes a second time, the bot and the journal tell you, and if more than a minute has passed, the
  app is cut off: somebody may have a copy.
- **Revoking** is done in the panel and works from the next call: the key is checked against the database every time.
- **Who can call.** The addresses `/.well-known/...`, `/oauth/token` and `/oauth/revoke` are open without a key, each group with a limit of its own in `gateway`
  (5 requests a second). The limit is one for everybody, because behind a proxy all addresses look the same: somebody's flood of requests can keep apps from
  connecting or refreshing a key for a while, but not an agent with `MCP_TOKEN`. `/mcp` itself has no such limit, but made-up keys do not each go to the
  database: all of them together cost it one query a second.

**`courier`** goes to addresses named by strangers: for the document of an app, and with events. Only `https`, port 443, the name of a site and not a number;
only public IPs, checked in the very DNS answer it connects with; no redirects, up to 64 KB and 10 s. Taken over, it has no session, no archive and no right to
connect anybody. It sees the numbers and time of messages in the chats that wake apps, and the addresses and signing keys of those apps, and it can slip a false
document to the panel, that is, a stranger's address for the answer (you see that address on the page).

### Database, files and journal

`mcp`, `admin`, `indexer`, `recognizer`, `connector` and `courier` have database roles of their own with the least rights they need
([architecture.md](architecture.md#database)). `collector`, `notifier`, `digest` and `backup` work as the owner of the database, `reader`: they can see
everything in it.

The agent's `sql` works as `agent_ro`: views only, a read-only transaction, one query, 30 s, 2 connections, 384 MB of memory per process (a heavy query gets
"out of memory" instead of taking the database down), up to 500 rows and 60 columns. The views show messages and files only of saved chats of accounts that are
turned on, without deleted messages and closed chats. `v_dialogs` is the list of all chats of an account, also those not saved, without their text: the title,
the folders, the date of the last message, how much is unread. Functions with which even a reading query could do harm are taken away from the roles: writing to
the Postgres log (`pg_logical_emit_message`), shared locks (advisory), snapshots and the notification queue of the database.

Every file from a chat is parsed in a separate process with no passwords in its environment, with limits of memory (`RLIMIT_AS`), time and output; the parent
process cannot be read from the child (`PR_SET_DUMPABLE=0`). Zip archives (xlsx, docx) are checked for bombs, and pictures for their size before they are
decoded. A file larger than 30 MB is not parsed.

The directory, groups of people, rules of chats, decisions, settings and what was done in Telegram are written to `audit` together with what was there before
the change. You undo them one by one on the Agent page, the agent through `undo_change`. The role `mcp_app` neither changes nor deletes rows of the journal, it
only marks them as undone, and what was done in Telegram only the collector marks: the database refuses that to `mcp_app` and `admin_app`. Changes also come to you from the bot, up to 15 in one message, up to 200 characters for each: within a minute in the daytime, in the
morning after the quiet hours. A change that the agent has undone before that is one line, "done and undone", with the same words: you see what was
sent to somebody and deleted since. If you have already been told of the change, its undoing is short: the number and what it was. One you have undone
yourself is told as an ordinary change. So you will see a change that the text of somebody's message has asked for. Who was in a group that the agent has deleted, merged
into another one or taken people out of is written in full only in `audit` (90 days): the group can be restored from it.

### Access from outside

MCP is reached only through `gateway`, with `Authorization: Bearer <MCP_TOKEN>` or the key of a connected app, preferably behind a proxy with an IP allowlist.
Both nginx and the application check the token; with an empty token, or the example from `.env.example`, `mcp` does not start. The panel is reached only through
a proxy that signs people in, by the list `ADMIN_EMAILS`, and it checks `Origin`. It trusts the header `Remote-Email`, so the proxy has to **overwrite** it, and
the network `EDGE_NETWORK` must have no containers you do not trust.

The file system of the containers is read-only (except `db`), with `cap_drop: ALL` (`db` and `gateway` get back the few rights they need to start),
`no-new-privileges` and limits of memory and processes. `mcp`, `indexer`, `db` and `backup` have no way out to the
internet. `collector`, `connector`, `notifier`, `recognizer`, `courier` and `digest` have one, because that is what they are for.

`deploy.sh` generates the passwords of the roles; weak ones and examples are refused. With the examples of `INTERNAL_TOKEN` and
`CONNECTOR_TOKEN` live reading and signing in do not work. The example of `POSTGRES_PASSWORD` stops nothing: if you install [by hand](configuration.md#env-secrets-and-access), put in your own. Logs mask tokens and keys, in tracebacks too.

## Light edition

The list of requests allowed to Telegram, the levels of writing, the requests to you, and closed, chosen and service chats are the same code. The differences:

- **The session** is the file `~/.tg-reader/session`, and it is not sealed: only the permissions of the folder protect it. A program that runs as the same user
  (an agent with a terminal among them) can read it, as well as the database with the closed chats.
- **You answer in a terminal.** `login`, `setup`, `open`, `writes self`, `writes send`, `allow`, `choose`, `sees all`, `approve`, `voice` and `close --delete`
  need a real console: an agent that runs them through a pipe is refused. Taking access away (`close`, `writes off`, `allow --no`, `choose --no`, `sees chosen`)
  works from anywhere. You can also answer a request in the window of the AI client (MCP elicitation), if it is able to ask. This stops a mistake, not a
  determined program: whoever can change `~/.tg-reader/reader.db` can also answer for you. A client that says yes to every question by itself will say yes to
  these too.
- **`sees chosen`** says that the mode is on only once no copies of an older version of the program are left, and if one of them holds the connection, names it.
  A change of a folder made while the program was not running is seen after the first reading of the list of chats, up to half a minute after the start.
- **What agents have scheduled**, when you close or hide a chat, take back a permission or lower the level: the command asks whether to cancel it, and Enter
  means yes. Through a pipe it does not ask and cancels. The cancelling is done by a program connected to Telegram: if there is none, the command tells you to
  open a client or `serve`.
- **Files** are parsed in a separate process with limits of memory and time, but as your user and without a container.
- **A file to send** is put by the agent into `~/.tg-reader/outbox`, and you open it there: if there is another one in its place by the time you say yes, the
  request is not carried out.
- **Voice messages as text** are off until you agree in a terminal (`tg-reader-mcp voice`). The request `transcribeAudio` passes to Telegram only with a permit
  issued for that very request object, and only for a voice message or a round video of a saved chat that is not closed to the agent. The key of the service
  lies in `reader.db` in plain text; after `voice off` or a replacement it is wiped both from the file and from the SQLite journal, and
  if other copies of the program are running, once they are closed ([recognition.md](recognition.md#the-light-edition)).
- **`sql`** works on a separate read-only connection, and an SQLite authorizer holds the list of what is allowed: 30 s, up to 500 rows and 60 columns.
- **Changes by the agent** are written to `audit` for 90 days, but there is no bot: `tg-reader-mcp status` shows the last 10, and you undo them through the
  agent (`undo_change`).
- **The settings of AI clients** are changed by `tg-reader-mcp setup`: only after you say yes to each client, and only its own entry. The other settings stay
  (indents and line breaks of a JSON file may change). A JSON file that has comments, is damaged, is read-only or has another server under our name is left
  alone, and you get the text to paste by hand. While writing, it keeps a copy `<file>.tg-reader-mcp.bak` beside the file (these files may hold keys of other
  servers): if all is in place, the copy is deleted, if not, the command says where it is. `~/.claude.json` is changed by Claude Code itself, with the command
  `claude mcp`.
- **Network.** Copies of the program talk to each other over 127.0.0.1 with a token from `owner.json`; `tg-reader-mcp serve` listens only on 127.0.0.1 (port
  8766) and requires the `MCP_TOKEN` from `settings.env`.

## Known limits

**The agent and what it reads**

- **What is read goes to where the model runs.** An agent in the cloud (ChatGPT, Claude) gets the texts of messages on its servers: what happens to them there
  is up to its rules, not to this server. An agent can also repeat what it has read in another of its tools.
- **Masking** of passwords, tokens and card numbers in answers guards against showing them by accident; it is not a barrier. An agent with `sql` can transform
  the text (into base64, for example) and see it without the mask. A password is recognized by a word next to it ("password", "PIN", "token"): under a heading
  "Passwords:" the first line of the list is hidden, and the lines below without such a word stay visible. Words with digits right after the hidden part are
  hidden too: in the column `line` of `sql` a date or an amount can disappear because of that.
- **Closing or hiding a chat** does not take back what the agent has already read. What was forwarded to other chats or quoted there stays too, and so do notes
  in the directory and, for a closed chat, the log of calls (`tool_calls`, 90 days): the agent's words (a search, the first 300 characters of parameters) and
  service lines of answers, that is, the names of the chat, its topics and the sheets of a file, but no messages. By a known `@username`, `set_person` tells
  Telegram's id of a person whose chat is closed, and the name too if they are known only from a closed group. What was saved before the closing stays in the
  database until you press "Delete what is saved" or its storage time ends. If a group became a supergroup while the collector was not running, the closing
  passes to the new id once the collector has read the list of chats again.
- **Only chosen chats.** A folder that Telegram fills by itself (by the kind of chat) takes in new chats without your knowledge. `service_status` counts what
  was recognized in all chats, and the names of the folders whose chats are saved can be seen in the settings. A closed chat that was among the chosen is seen
  again after it is opened. Voice messages and photos of chats that are hidden but saved still go to recognition if it is on. **The previous version of the
  server does not know this mode and shows agents everything but the closed chats** ([going back](operations.md#going-back-to-110)).
- **Changes by the agent in the data of the service** (the directory, groups, rules, decisions, harmless settings) take effect at once: they are written down,
  sent to you and can be undone, but they do not wait for permission. The agent can also add a folder to those that are saved, or take one off, by itself. It
  has to ask if recognition is on and would reach the new folder: with "all the saved chats", as voice messages are set at first, or with "only the work folders" when
  no work folders are chosen, because then every saved folder counts as one. One chat (`save_chat`) it can start to save without a question, and with "all the saved
  chats" that chat goes to recognition too, within the month's limit. A shorter storage time always needs a confirmation.

**Writing**

- **Which file the agent can send.** An agent that has only MCP can send what it has written itself or read through this server. An agent that also runs
  commands can hand over to `/upload`, or put into `outbox`, **any file it can reach on the computer**. In the request you see the name, the size, the type and
  the beginning of the text, but not all that is in it: open a file you do not know first. In the chats where the agent writes at once, nobody asks about
  anything.
- **Scheduled messages are not cancelled** by revoking an app, by turning an account off or by the tool `close_chat` (it only tells the agent how many there
  are). First cancel them in the journal, or choose "Only read"; in an account that is already off, delete them in Telegram itself.
- **Not everything can be undone:** a deleted message does not come back, nor does a read mark, and others may have seen what was sent. Undoing an archiving
  does not pin the chat in the main list again.
- **Texts in the journal.** `requests` and `audit` keep the texts of messages, drafts and edits the agent has prepared (the first 200 characters of what was
  sent at once) and the beginning of the message a request was about, for 90 days, and an entry about a scheduled message that has not gone yet for longer; all
  this is in the backups too. "Delete what is saved" removes them as well for that chat. The bot sends you the text of a request through the Bot API, as it does
  with excerpts of urgent messages.

**Server**

- **An `mcp` that was taken over** reads more than an agent does: everything saved in the database, also from closed and hidden chats and messages hidden as
  deleted, and all the files in `media/`. The rules about chats are in its queries, and the role `mcp_app` can read the tables themselves. So use "Delete what
  is saved" for a chat that must not be there at all. Live it gets only what agents see. It can write at once in the chats chosen for that, and make a request
  with any text: you decide when you read it. It has no way out to the internet, but if at least one app is connected, it can carry data out in pieces, written
  into an address that `courier` will go to.
- **A container in the network of the proxy** that was taken over can open the panel as you if it knows an address from `ADMIN_EMAILS`: the panel believes the
  header `Remote-Email`. In the panel it can answer requests, open chats and raise the level of writing. Only `gateway` is refused there, by its address: the
  internet talks to it, and it has no business in the panel. But through `gateway` pass the keys of the agents and what they are answered.
- **An old Docker** can let a service that has no way out look up names of sites on the internet, and data can be carried out in such names. This happens when
  the server has a DNS resolver of its own on a loopback address (`systemd-resolved`, for example). It is
  [fixed](https://github.com/moby/moby/security/advisories/GHSA-mq39-4gv4-mvpx) in 23.0.11, 25.0.5 and 26.0.0; `docker version` shows which one you have.
- **A `collector` that was taken over** has the session and can do anything.
- **The panel and `gateway` have a way out to the internet** if the network of the proxy (`EDGE_NETWORK`) is an ordinary one, as in
  [Installation](operations.md#installation). The panel does not see messages of the archive, but it does see the names of chats, the directory, decisions,
  requests of the agent and the journal; everything an agent reads goes through `gateway`.
- **The recognition keys** (the table `secrets`) are in the database in plain text: the rights of the roles protect them, and they are left out of the daily
  copies. The same goes for the keys that events are signed with: besides `courier`, whoever works as the owner of the database can read them.
- **An extra session in Telegram** may be left if the process of `connector` was killed after a sign-in and before it was passed to the collector, if Telegram
  did not answer `logOut`, if a sign-in was cancelled just when Telegram was handling the scan of a QR code, or if `connector` was restarted before the
  collector had accepted a sign-in that it then refused. After "Sign in again" the previous session, if it is still alive, is not ended either. Where to look:
  Telegram > Settings > Devices.
- **An account that is turned off** keeps its data and its sealed session ([operations.md](operations.md#accounts)).
- **Isolation between users** is not done yet ([stage 3](roadmap.md#several-users-and-accounts)): the roles `mcp_app`, `indexer_app`, `recognizer_app` and
  `admin_app` have access to all accounts. So far there is one user.
- **Backups** hold the whole archive of your messages: take them off the server only encrypted. A full copy, made by hand or before a migration, also holds the
  recognition keys.
- **Recognition** sends sound and photos to outside services, only after you have turned it on and added a key. The **digest** (profile `digest`, off) sends the
  texts of messages to the Claude API.
- **For a program on a computer** that is connected by OAuth, another program on the same computer can intercept the access.
- **`POSTGRES_PASSWORD`** is set when the database is created; changing it later has to be done by hand.

**Not checked with the real services:** in Telegram, sending, editing, deleting, reactions, read marks, formatting, files, scheduled messages, folders and the
archive; the buttons of the bot; connecting ChatGPT and Claude by OAuth; events for ChatGPT; confirming in the window of an AI client. All of this has passed
tests in which Telegram and the apps are replaced by stand-ins; the full list is in the [roadmap](roadmap.md#what-the-agent-can-do).

## How to report a problem

Not in public issues: [SECURITY.md](../SECURITY.md).
