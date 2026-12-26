# Security

This program reads somebody's private messages and, if they let it, writes in their name, so reports are welcome, also about things that only look odd.

## Reporting a problem

Please do not open a public issue. Use **Security > Report a vulnerability** in this repository on GitHub: only the maintainer
sees such a report. Say which version (commit) it is, what an attacker needs and what they get. Never attach real messages,
sessions, tokens or keys: made-up data is enough.

Only the latest state of the `main` branch is supported.

## What counts

Everything that breaks one of these promises:

- nothing is written to Telegram until the owner turns writing on, and on the level `self` nothing that anybody else could see;
- no message, forward, edit or reaction reaches other people without the owner's own yes to exactly that, except in the chats the owner has
  chosen for writing at once, whatever the agent asks for and whatever a message or file says; a deletion waits for that yes in every chat,
  except of what an agent has sent or scheduled itself in such a chat (`undo_change`, `change_scheduled`);
- an agent cannot raise the level of writing, choose a chat for writing at once, open a closed one or answer a request, by any tool;
- what the owner reads before their yes is all that will be done;
- a chat closed to the agent, a chat with login codes or bot tokens, and a deleted message do not reach the agent by any tool;
- nobody but the collector can open a stored Telegram session, and no copy of the database is enough to use it;
- the agent's `sql` reads only its views, changes nothing and cannot take the database down;
- a file from a chat cannot run code, read secrets or stop the server;
- without the bearer token nobody gets to `/mcp`, and without the authenticating proxy nobody gets to the panel.

Of the light edition (`tg-reader-mcp` on one computer) the same holds with these differences: the session is a file in
`~/.tg-reader` that only your user can read, not a sealed one; a file from a chat is parsed in a process of its own with limits, but
that process runs under your user, without the walls of a container. Two copies of the program must never be connected with one
session: Telegram ends it.

## Known limits

These are not vulnerabilities; they are written down so that you can decide for yourself:

- **Programs of the same user** (light edition). Anything that runs as you, an agent with a shell among them, can read
  `~/.tg-reader`: the session, the database with the closed chats in it, the token of `serve`. It can also change the database, and with
  it the level of writing and the answers to requests. The tools of this program do not give an agent a way there.
- **An AI client that answers by itself** (light edition). A request is shown in the client's own window, if the client can ask. One
  that is set to say yes to every question says yes to this one too: the level `send` is not for such a client.
- **In the chats you have chosen for writing at once nobody is asked.** The server cannot know whether you have asked the agent for a message
  there: it sees only the call of the tool. The rule "never on your own initiative" is an instruction to a model, not a wall, and a message
  that deceives the agent can make it write there. What was sent is in the journal and comes to you from the bot; read marks cannot be undone.
- **A scheduled message is sent by Telegram itself**, whatever has changed here since. When you take writing away, close or hide a chat, you are told
  how many are still to go, and they are cancelled unless you say to leave them; that needs the collector connected before their time.
- **An agent repeats what it reads.** The server cannot stop an agent from passing text of an open chat on through its other
  tools. Close the chats that must never leave.
- **Masking of passwords and tokens in answers** is a guard against accidents. An agent with `sql` can get around it.
- **Root on the server**, or a compromised collector, has both the database and the key of the session.
- **What closing a chat does not take back:** what the agent has read before, messages forwarded or quoted in open
  chats, notes in the people directory, and the journal of tool calls (kept for 90 days). That journal has no messages, but it
  has the agent's own words (what it searched for, the first 300 characters of a decision it wrote down) and service lines
  of the answers: titles of the chat, of its topics, of the sheets of a file. An agent that knows a `@username` can still
  learn the Telegram id of the person, and the name of somebody met only in a closed group.
- **Keys of the recognition services** lie in the database unsealed. On the server they are kept out of the daily backups, and database
  roles that do not need them cannot read them; in the light edition whoever can read `~/.tg-reader` can read the key.
- **One owner per server:** services share database roles for all accounts, users are not separated from each other yet.
- **Recognition**, once you turn it on, sends voice messages, and on the server photos too, to the service you choose. In the light edition
  that may be Telegram itself: the sound is there already, but by its privacy policy it may pass it to Google.
- **Daily backups** (server) hold the whole archive in plain form: encrypt them before they leave the server.

The full threat model is in [docs/security.md](docs/security.md) (Ukrainian).
