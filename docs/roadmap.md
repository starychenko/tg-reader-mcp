# Roadmap

[Українською](uk/roadmap.md)

There are two independent directions: [what the agent can do](#what-the-agent-can-do) and
[several users and accounts](#several-users-and-accounts). Each numbers its stages on its own. "Done" means written and tested with stand-ins for
Telegram and the other services; what has not been tried on the real ones is said under the tables.

## What the agent can do

| # | Stage | What the owner gets | State |
|---|---|---|---|
| 1 | Sees everything | A message in full (links under words, quotes, reactions, polls), `read_unread`, topics of forums live, groups of people instead of a department; the light edition | done 2026-12-25 |
| 2 | The panel and the agent on a par | The agent sees the state, the settings and what recognition costs; what is safe it changes itself, what is not, with the owner's confirmation. The panel has the decisions and a journal of what the agent has changed, with undoing | done 2026-12-25 |
| 3 | First writing in Telegram | Drafts and notes to oneself; folders, the archive, muting. Nothing goes to other people | done 2026-12-25 |
| 4 | Sending | Messages and answers, each confirmed by the owner; editing and deleting one's own, reactions, marking as read, forwarding | done 2026-12-25 |
| 5 | Sending at once | In chats the owner has chosen the agent writes without a separate confirmation when it was asked to; everywhere else with one, as before | done 2026-12-26 |
| 6 | Search over all of Telegram | Finding a public channel, group, bot or post and seeing at once whether it is alive: subscribers, the last post, the marks of Telegram | done 2026-12-26 |
| 7 | Only chosen chats | The owner can show agents only chosen folders and chats; the rest they neither read nor see in lists | done 2026-12-26 |
| 8 | Formatting, files, scheduled messages | Bold, code, a quote, links under words; a file in a message; sending later, and seeing, changing or cancelling what is scheduled | done 2026-12-26 |
| 9 | Voice messages in the light edition | Voice messages and round videos become text: by Telegram itself or by a service with the owner's key | done 2026-12-26 |
| 10 | Two languages | The tools, the panel, the bot, the digest and the documents in English or Ukrainian; the search knows the forms of English words | done 2026-12-26 |
| 11 | ChatGPT and Claude | Connecting [through OAuth](operations.md#connect-chatgpt-or-claude-through-oauth), each app can be disconnected separately; [a new message wakes the app](operations.md#a-new-message-wakes-an-app) in chats the owner has chosen | done 2026-12-26 |

What will not be done: mass mailing, administrator rights, blocking people, changes of the profile, payments, stories, deleting history.

Writing in Telegram is off until the owner chooses a level ([tools.md](tools.md#writing-in-telegram)); how it is protected is in
[security.md](security.md#how-it-is-protected).

Some things stay in the panel alone, because the agent must not be able to do them: connecting or renaming an account, the keys of recognition,
opening a closed chat, choosing what the agent sees, the level of writing, the chats where it may write at once, the chats that wake an app,
connecting or disconnecting an app, answers to requests.

Not checked:

- [x] The level "For me" on the real Telegram, in Saved Messages (2026-12-25): a note, forwarding to oneself, a draft, the sound, undoing each.
- [ ] On the real Telegram: folders and the archive; the level "Messages too": sending, editing, deleting, a reaction, marking as read.
- [ ] On the real Telegram: formatting; a file and an image, the biggest ones of 10 MB too; scheduling, changing the time and the text, cancelling.
- [ ] Only chosen chats with the folders of a real account: a chat added to a folder or taken out of it in Telegram.
- [ ] The buttons of the bot (`BOT_BUTTONS`) with a bot of its own.
- [ ] Connecting the real ChatGPT and Claude through OAuth, with the refresh of the keys after an hour and signing in through the proxy of the panel.
- [ ] Events for the real ChatGPT: whether it sees them, whether it confirms the address, whether it wakes.
- [ ] `tg-reader-mcp setup` on a clean Windows and on a Mac; whether the real Claude Code, Claude Desktop, Cursor and Codex see the server after it.
- [ ] Confirming in the window of a real AI client (light edition): checked only by the MCP protocol.
- [ ] Voice messages in the light edition on the real Telegram, with Premium and without it, and with a real key of a service.

## Several users and accounts

The aim is that several people can use one server and none of them sees what belongs to another. Every stage ends with a working system.

### Stages

| # | Stage | What the owner gets | State |
|---|---|---|---|
| 1 | The base, with no change in behaviour | Nothing visible: the data is laid out by user and account, the session is encrypted, the collector is ready for several accounts | done 2026-12-19 |
| 2 | Several accounts of the owner | A second account beside the main one, signing in by QR or number in the panel, the agent reads both | done 2026-12-24 |
| 3 | Isolation of users | Postgres holds the line between people, each has an MCP token and connected apps of their own | not begun |
| 4 | A portal | Signing in with Telegram, invitations and applications with approval, a personal page, one's own recognition keys and alerts | not begun |
| 5 | Before it is opened to others | No storage of other people's files, limits on chats and on how long texts are kept, access for agents outside the IP allowlist, the state of accounts, encrypted backups, deletion, a security review | not begun |

### What is left to do

Before stage 3 (a second user):

- [ ] The shared roles (`mcp_app`, `indexer_app`, `recognizer_app`, `admin_app`) have access to every `acc_*`/`u_*`: each user
      needs roles of their own, `u<id>_app` / `u<id>_ro`.
- [ ] The user by the token and the sign-in: now `mcp` and the panel always take it to be user 1, and apps are connected to that user.
- [ ] Alerts of all accounts go to the one `OWNER_ID`: each user needs a recipient.
- [ ] `agent_ro` (the tool `sql`) has 2 connections for everybody.
- [ ] `notifier` works in the database as its owner: it needs a role of its own, `notifier_app`, because the code reads the texts and
      keys of all users.

Before stage 4 (keys of other people):

- [ ] Seal the keys of recognition as the Telegram sessions are: now they lie in the database in the open
      ([security.md](security.md)).

Can wait:

- [ ] The migration: `lock_timeout` before the advisory lock; the reset of rights leaves out rights on single columns; the message
      "nothing is changed" for errors that are not from Postgres.
- [ ] Moving the files: `lost+found` in the root of `media/` moves to `acc_1` too; what is left in `.acc_<id>.moving` beside
      `acc_<id>` is not merged.
- [ ] The import of a session at the start of the process has no timeout.
- [ ] `tests/rehearse_migration.py` is not in CI; the stopping (SIGTERM) of a real `collect-account` is tested only without a sign-in to Telegram.
- [ ] A `POSTGRES_PASSWORD` in quotes in `.env` is read by `deploy.sh` otherwise than by compose.

### Not checked

- [ ] Signing in to an account that is not in DC 2, with a 2FA password, cancelling at the step of the code; whether Telegram gives a new QR code
      early and whether the old one works then; a number whose code comes by email.

### Known limits

- The same voice message in two accounts is recognized twice.
- An alert may come again if the account that sent it was turned off and another one saved the message later.
- Hiding passwords in the agent's answers is always on.
- An account is turned off only in the database ([operations.md](operations.md#accounts)); signing out of Telegram when it is
  disconnected is stage 5, done by the collector.

The risk: Telegram may restrict an unofficial app that signs in from an address of a data centre.
Connect accounts one at a time, with a pause between them.
