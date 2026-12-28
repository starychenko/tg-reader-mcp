# Roadmap

[Українською](uk/roadmap.md)

There are two independent directions: [what the agent can do](#what-the-agent-can-do) and
[several users and accounts](#several-users-and-accounts). Each has its own numbering of stages. "Done" means written and tested with stand-ins for
Telegram and the other services; what has not been tried on the real ones is listed under the tables.

## What the agent can do

| # | Stage | What the owner gets | State |
|---|---|---|---|
| 1 | Sees everything | A message in full (links under words, quotes, reactions, polls), `read_unread`, forum topics live, groups of people instead of a department; the light edition | done 2026-12-25 |
| 2 | Parity between the panel and the agent | The agent sees the state, the settings and what recognition costs. It changes what is safe itself, and the rest once the owner has confirmed it. The panel has the decisions and a journal of the agent's changes, with a way to undo them | done 2026-12-25 |
| 3 | First writing in Telegram | Drafts and notes to oneself; folders, the archive, muting. Nothing goes to other people | done 2026-12-25 |
| 4 | Sending | Messages and replies, each confirmed by the owner; editing and deleting one's own, reactions, marking as read, forwarding | done 2026-12-25 |
| 5 | Sending at once | In chats the owner has chosen the agent writes without a separate confirmation when asked to; everywhere else it still needs one | done 2026-12-26 |
| 6 | Search over all of Telegram | Finding a public channel, group, bot or post and seeing at once whether it is alive: subscribers, the last post, Telegram's labels | done 2026-12-26 |
| 7 | Only chosen chats | The owner can show agents only chosen folders and chats; agents neither read the rest nor see it in lists | done 2026-12-26 |
| 8 | Formatting, files, scheduled messages | Bold, code, a quote, links under words; a file in a message; sending later, and seeing, changing or cancelling what is scheduled | done 2026-12-26 |
| 9 | Voice messages in the light edition | Voice messages and round videos become text: by Telegram itself or by a service with the owner's key | done 2026-12-26 |
| 10 | Two languages | The tools, the panel, the bot, the digest and the documents in English or Ukrainian; the search knows the forms of English words | done 2026-12-26 |
| 11 | ChatGPT and Claude | Connecting [by OAuth](operations.md#connect-chatgpt-or-claude-by-oauth), each app can be disconnected separately; [a new message wakes the app](operations.md#a-new-message-wakes-an-app) in chats the owner has chosen | done 2026-12-26 |

What will not be done: mass mailing, admin rights, blocking people, profile changes, payments, stories, deleting history.

Writing in Telegram is off until the owner chooses a level ([tools.md](tools.md#writing-in-telegram)); how it is protected is in
[security.md](security.md#how-it-is-protected).

Some things can be done only in the panel, because the agent must not be able to do them: connecting or renaming an account, the recognition keys,
opening a closed chat, choosing what the agent sees, the level of writing, the chats where it may write at once, the chats that wake an app,
connecting an app or revoking it, answers to requests.

Not checked:

- [x] The level "For me" on the real Telegram, in Saved Messages (2026-12-25): a note, forwarding to oneself, a draft, the sound, undoing each.
- [ ] On the real Telegram: folders and the archive; the level "Messages too": sending, editing, deleting, a reaction, marking as read.
- [x] On the real Telegram, in Saved Messages (2026-12-26): formatting; a file, one of 10 MB too, and an image; scheduling, changing the time and the
      text, cancelling; editing, a reaction, undoing each.
- [ ] Only chosen chats with the folders of a real account: a chat added to a folder or taken out of it in Telegram.
- [ ] The bot's buttons (`BOT_BUTTONS`), with a separate bot.
- [ ] Connecting the real ChatGPT and Claude by OAuth, including the refresh of the keys after an hour and signing in through the panel's proxy.
- [ ] Events for the real ChatGPT: whether it sees them, whether it confirms the address, whether it wakes up.
- [ ] `tg-reader-mcp setup` on a clean Windows and on a Mac; whether the real Claude Code, Claude Desktop, Cursor and Codex see the server afterwards.
- [ ] Confirming in the window of a real AI client (light edition): checked only at the level of the MCP protocol.
- [ ] Voice messages in the light edition on the real Telegram, with Premium and without it, and with a real key of one of the services.

Ideas for recognition, nothing decided or begun:

- [ ] Voice messages by Telegram Premium on the server too, for those who do not want a key of another service: one more choice in the panel. Only the
      light edition has it now. `recognizer` has no Telegram session and should not get one, so `collector` would have to ask Telegram, for the account that
      has the chat. First compare the quality with ElevenLabs on the same messages.
- [ ] ElevenLabs without filler words and false starts: `no_verbatim`.
- [ ] Mixed languages in one message, for Scribe v3: a main language and `secondary_language_codes`.
- [ ] A dictionary of names and terms, edited in the panel: `keyterms`. It costs extra, and the words go to ElevenLabs.
- [ ] Audio sent as a file (`.mp3`, `.m4a`): it is stored as a document but not recognized. Its length has to be read from more formats, for the monthly limit.
- [ ] Ordinary videos: they are not even downloaded now. To decide: only when the agent or the owner asks, or all of them up to some length; whether to send
      only the sound; what to do with music and videos without speech; a separate limit.

Ideas for the page "Agent" and the bot, nothing decided or begun:

- [ ] The page "Agent": requests and the journal apart, not one under the other. What waits for an answer comes first and is counted in the menu; what has
      been answered and the journal are history. One sending is now told twice, as a request and as a change: tell it once, with a link between the two.
- [ ] History by pages, with a search and filters (account, chat, kind, who, dates). Now "Show more" ends at 200 changes and at 100 requests of the last 30
      days, and what is older cannot be seen in the panel at all.
- [ ] Shorter rows in both: what was done and where, the rest when opened. The name of the account only when there is something to tell apart, once and not twice.
- [ ] Notices of the bot that can be read at a glance: grouped by chat, without the account and the chat repeated in every line, with a link to the change in
      the panel. To decide: what is worth a message at once, what can wait for one summary, and what only the journal needs.
- [ ] Buttons under a request without editing `.env`. They are off until `BOT_BUTTONS=1`, because a bot that another program listens to would lose messages.
      The panel should say so, check whether the bot is free and turn them on.
- [ ] The bot set up in the panel: its token, a check that it works, to whom it writes, the buttons. The token would then lie in the database, so it is to
      be sealed like the Telegram sessions, and `notifier` must start without a bot.

## Several users and accounts

The aim is for several people to use one server without seeing anything of each other's. Every stage ends with a working system.

### Stages

| # | Stage | What the owner gets | State |
|---|---|---|---|
| 1 | The base, with no change in behaviour | Nothing visible: the data is separated by user and account, the session is encrypted, the collector is ready for several accounts | done 2026-12-19 |
| 2 | Several accounts of the owner | A second account next to the main one, signing in with a QR code or a phone number in the panel, the agent reads both | done 2026-12-24 |
| 3 | Isolation of users | Postgres keeps people apart; each has their own MCP token and connected apps | not started |
| 4 | A portal | Signing in with Telegram, invitations and approved applications, a personal page, one's own recognition keys and alerts | not started |
| 5 | Before it is opened to others | No storage of other people's files, limits on chats and on how long texts are kept, access for agents outside the IP allowlist, the state of accounts, encrypted backups, deletion, a security review | not started |

### What is left to do

Before stage 3 (a second user):

- [ ] The shared roles (`mcp_app`, `indexer_app`, `recognizer_app`, `admin_app`) have access to every `acc_*`/`u_*`: each user
      needs roles of their own, `u<id>_app` / `u<id>_ro`.
- [ ] Telling users apart by the token and the sign-in: now `mcp` and the panel always assume user 1, and apps are connected to that user.
- [ ] Alerts from all accounts go to the one `OWNER_ID`: each user needs a recipient of their own.
- [ ] `agent_ro` (the tool `sql`) has 2 connections for everybody.
- [ ] `notifier` connects to the database as its owner: it needs a role of its own, `notifier_app`, because the code reads the texts and
      keys of all users.

Before stage 4 (keys of other people):

- [ ] Seal the recognition keys the way the Telegram sessions are sealed: now they are stored in the database unencrypted
      ([security.md](security.md#known-limits)).

Can wait:

- [ ] The migration: `lock_timeout` before the advisory lock; the reset of rights skips rights on single columns; the message
      "nothing is changed" for errors that are not from Postgres.
- [ ] Moving the files: `lost+found` in the root of `media/` moves to `acc_1` too; what is left in `.acc_<id>.moving` next to
      `acc_<id>` is not merged.
- [ ] Importing a session when the process starts has no timeout.
- [ ] `tests/rehearse_migration.py` is not in CI; stopping a real `collect-account` (SIGTERM) is tested only without a sign-in to Telegram.
- [ ] If `POSTGRES_PASSWORD` is in quotes in `.env`, `deploy.sh` and compose read it differently.

### Not checked

- [ ] Signing in to an account that is not in DC 2, signing in with a 2FA password, cancelling at the code step; whether Telegram gives a new QR
      code early and whether the old one still works then; a number whose code comes by email.

### Known limits

- The same voice message in two accounts is recognized twice.
- An alert may come twice if the account that sent it was turned off and another one saved the message later.
- Masking of passwords in the agent's answers is always on.
- An account can be turned off only in the database ([operations.md](operations.md#accounts)). Signing it out of Telegram at the same time is
  part of stage 5; the collector will do it.

The risk: Telegram may restrict an unofficial app that signs in from a data centre's address.
Connect accounts one at a time, with a pause between them.
