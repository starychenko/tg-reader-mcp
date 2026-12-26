# The owner's web panel

[Українською](uk/panel.md)

The panel is the service `admin` (`reader/admin.py`). The page is a React app with Tailwind CSS and shadcn/ui from the folder `panel/`; when the
image is built, the finished files go into `reader/web/`. The service has no Telegram session, no bot token and no files. Its database role
`admin_app` sees how many messages there are and their dates, the titles of chats, rules, the directory, settings, decisions, the agent's requests and
the journal of changes, but not the texts of messages in the archive, the files, or who wrote what. The panel is in the language set by `AGENT_LANG`
([configuration.md](configuration.md#env-language-and-time-zone)).

A request holds the text the agent has prepared and the beginning of the message it is about. The panel can get a file the agent
wants to send only by the number of the request, and only while the request is waiting.

## What is in it

- **State.** A line about the collector is at the bottom of the side panel. The Chats page shows how much is saved, the last backup of the database,
  the free disk space, how long things are kept and any problems (folders that do not exist, chats with a rule that the account no longer has). If the
  account has been signed out of Telegram, there is also a warning with the button "Sign in again".
- **Chats.** All the chats of the account on the tabs "Saved", "Work" (chats of the work folders), "Private" (those outside them), "Not saved",
  "Closed", "Writes at once", "Suggestions"; while the agent sees only chosen chats, there is also "Agent sees", and with `MCP_ORIGIN` set, "Wake apps". For each chat: how many messages, the size of its
  files, since when it has been saved. The first 100 chats are shown, the rest come with "Show more"; the search looks through all of them. The switch that saves a chat works for one
  chat or for several you have ticked. "Suggestions" are private chats with people you talk to regularly (the rule "Regular contact from N days
  a month") that are not saved, and the reverse: chats added by this rule earlier where you no longer talk regularly.
  The panel suggests turning a chat off only when its history has been read to the end.
  The collector counts this activity once a day, without texts.
- **A chat "no longer in Telegram"** (you left it or it was deleted) stays in the list as long as something from it is saved or there is a rule
  to save it. You can turn it off and delete what is saved, but not turn it on again.
- **Close to the agent** is in the menu next to a chat. After that the agent does not see the chat at all, in any of your accounts: not in the
  archive, not live, not in lists. Nothing new is saved, and what is already saved stays in the database until you delete it or its storage time is
  over. The chat keeps its rule: "Open to the agent" brings everything back except the permission to write at once. A group and the supergroup it
  became are closed and opened together. A closed chat stays on the tab "Closed" even if you leave it. While what is saved from it
  is being deleted, it cannot be opened. Turning off the switch that saves a chat does not close it: the agent can still read it live.
  For the limits see [security.md](security.md#known-limits).
- **What the agent sees.** Above the list of chats there are two modes: "All chats but the closed ones" (the default) and "Only chosen". The mode is the
  same for all your accounts, but you choose the chats in each account separately: Telegram folders, with everything that gets into them later, and
  single chats ("Show to the agent" and "Hide from the agent" in the menu next to a chat, or for several ticked ones). If nothing is chosen, the
  agent sees nothing, and the panel says so.
  - Chats the agent sees have a mark, which names the folder if that is the reason. A chat shown because of its folder cannot be hidden on its own:
    untick the folder or move the chat out of it in Telegram. A closed chat has to be opened first. A folder that is no longer in Telegram is marked
    "not in Telegram" and can be unticked.
  - Before a folder is chosen or "Only chosen" is turned on, the panel says how many chats the agent will see and names up to 20 of them. Chats that
    the agent itself has put into the folder, taken out of the archive or unmuted come first, with a mark, and all of them are named, however many
    there are.
  - Before all the chats are shown again, the panel asks once more and says how many there are. What you have chosen is kept.
  - Saving, alerts and the digest do not depend on this. See [security.md](security.md#only-chosen-chats) for more.
- **Delete what is saved** is for a chat that is turned off or closed, and asks for confirmation. The collector deletes the messages and the files (a
  request in `purge_requests`) within a few minutes, even if the account is signed out of Telegram. The agent's requests and the journal entries
  about this chat are deleted too. In the daily backups of the database the text stays until the backups themselves expire.
- **Allow writing at once** is in the menu next to a chat and asks for confirmation: when you ask the agent to write there, it does so without a separate question. All such chats are on the tab "Writes
  at once"; in the others you confirm each message. This works when "Messages too" is chosen on the Settings page; until then
  the chat is marked "write permission not active yet". If you close the chat or hide it from the agent, the permission is taken away, and later you have to give it again. Saved Messages
  does not have this item: the agent writes there anyway.
- **What the agent has scheduled.** When you close or hide a chat or a folder, turn on "Only chosen", take away the permission to write at once or turn messages off in
  the settings, and the agent has [scheduled](tools.md#scheduled-messages) messages there that are still to be sent, the panel says how many. "Cancel the
  scheduled messages" is ticked from the start; untick it if they should go. For several ticked chats the panel asks once, and nothing is changed until you answer.
- **Allow waking apps** is in the menu next to a chat and asks for confirmation: a new message there starts the agent by itself, in a connected app that has asked
  for it. How it works is in [operations.md](operations.md#a-new-message-wakes-an-app), what you risk in [security.md](security.md#a-new-message-wakes-an-app).
  Such chats have the mark "wakes apps" and a tab of their own. The chat has to be saved and seen by the agent, otherwise the item is grey and says what is missing; Saved
  Messages, closed chats and those that are no longer in Telegram do not have it. If you hide the chat, close it or stop saving it, even by an undo in the journal, this
  permission is taken away too: the panel says in how many chats, and you have to give it again. Without `MCP_ORIGIN` there is no item, no mark and no tab.
- **Agent.** What the agent asks you to allow and what has been changed, from all the accounts together. The menu shows how many requests are waiting.
  - *A request* shows in words, and with the whole text, what will be done: send a message (now or at a set time), edit or delete one, cancel a
    scheduled one, react, forward, change the settings, delete what is saved. If two chats have the same name, it says which one it is. "Confirm" does
    exactly this, "Decline" does nothing. The buttons start working a moment after the request appears or the page moves, so that you do not press the
    wrong one. A request nobody answers waits for 24 hours. A request of a disabled account cannot be confirmed until the account is enabled.
    Under a message with a file there is a link with its name and size: download it to see what will be sent. After your answer only the name is left.
  - *Answered requests* of the last 30 days: done, failed (with the reason), declined, expired. If it says that it is not known whether it was done, the connection was lost in the middle:
    look in the chat itself.
  - *Connected apps*: which have [connected by OAuth](operations.md#connect-chatgpt-or-claude-by-oauth), when, and when each was last used, with the button "Revoke".
    Under an app is what wakes it: the chats it has asked for, or all the allowed ones; until when the subscription lasts (the app renews it by itself), the site the events go
    to if it is not its own, and the last error. "Revoke" does not cancel what an app has scheduled: do that in the journal below. If there is none, you see the address to give to an app. Without `MCP_ORIGIN` this section is not there.
  - *Journal of changes*: the last 200, the agent's and yours, with the button "Undo". It puts back what was there if it has not been changed since. What was done in Telegram
    is put back by the collector in a few seconds, and the entry shows how that goes. If undoing would delete what is saved, open a chat to agents, cost
    money or weaken the alerts, the panel asks once more.
- **People.** The directory: name, role, groups, a note (up to 300 characters), your team, urgent alerts, how much the person has written
  in 30 days. The tabs are "Directory", "My team" and "Not added": those who wrote in the saved chats in the last 30 days but are not
  in the directory; from there you add a person to it.
  Groups are groups of people (departments, brands, projects), not Telegram chats; a person can be in several (up to 20), and a name has up to 60
  characters. A new group can be added right in the person's entry. The button "Groups" opens a window where groups are created, renamed,
  merged and deleted (the people stay). The list can be filtered by group.
  The agent sees this directory through `who` and in the line "Roles:" above lists. A long list opens in parts, as the list of chats does.
- **Decisions.** What the agent has written down: active, replaced and cancelled decisions, with a search and a link to the message. You can correct the
  topic, the text and the note and change the status. Up to 1000 of the newest are shown.
- **Accounts.** Telegram accounts: name, [state](#state-of-an-account), last activity, how much is saved. "Rename" gives
  an account a name of your own (up to 40 characters; an empty one brings back the name from Telegram). The agent picks an account by its name, so
  it cannot be the same as the name of another account or be just a number. For "Connect an account" and "Sign in again"
  see [below](#connecting-an-account).
- **Settings.** What the agent may do in Telegram (for each account separately), what to save and for how long, alerts, recognition with its keys and
  limits. See [configuration.md](configuration.md) and [recognition.md](recognition.md). Each key has its own button to save it, apart
  from the rest; if something is not saved, or the server did not answer when you saved, the page asks before you leave it. "... it is not known
  whether it was saved" means that the connection was lost while saving: open the page again, and it will show what the server has. A folder
  that was renamed or deleted in Telegram stays chosen, with the mark "not in Telegram", until you remove it.
- **Theme:** auto, light, dark.

A separate page, `/oauth/authorize`, opens from an app that asks to be connected. It shows which site the app is from, what it calls itself, what it
will get, and a warning if the access goes to another site or to a program on this computer. Press "Connect" only if you have just started this in the
app yourself.

The page refreshes its data by itself: once a minute while the browser tab is visible, the Accounts page every 15 seconds, the Agent page every 10, and
while something is being done every 2.5. The lists of chats, people and decisions are not refreshed while a window is open or you are working in a row
(up to 2 minutes after the last action).

### State of an account

| State | What it means |
|---|---|
| working | the collector has given a sign of life in the last 15 minutes (it usually does every minute) |
| starting | you have just signed in and there is no sign of life from the collector yet; after a while this becomes "collector is silent" |
| new sign-in needed | the account has been signed out of Telegram: press "Sign in again". You can turn a chat off and delete what is saved without signing in; chats you turn on will be saved after it |
| collector is silent | see [common problems](operations.md#common-problems) |

## Several accounts

The account switcher is at the top of the side panel (on a phone a button opens it); its last item is
"Connect an account". The chosen account is in the address of the page (`?account=<id>`), so two
browser tabs can show different accounts, and a change goes only to the one the page shows. Chats, storage
times and the settings of the collector are separate for each account; the directory of people, recognition, keys and alerts are shared.

## Connecting an account

1. "Accounts" -> "Connect an account" -> "Show QR code".
2. In Telegram on your phone: Settings -> Devices -> Link Desktop Device, and point the camera at the code. If Telegram is on this very
   phone, use "Sign in by phone number".
3. If two-step verification is on, enter the password. It is not stored.
4. The account opens by itself. On a new installation the first sign-in fills account 1: chats from the folders chosen in the settings
   (at first those in `READ_FOLDERS`) are saved automatically; turn on the others on the Chats page. Each later account starts without
   folders: turn on the chats you need on the same page.

If the code for your number comes by email or in words, it cannot be entered here: sign in with a QR code.

Only one sign-in can be under way at a time, and it has 10 minutes. If you close the window or the page before the window says
"You are signed in", the sign-in is cancelled; after that you can close it, and the account appears by itself. If the cancellation did not reach the
server, the old sign-in runs out on its own, and a new one says how many minutes to wait. "Sign in again" accepts only the same Telegram
account: if you sign in to another one, nothing changes and the extra session is ended. Connect another one as a new account.

The service `connector` does the sign-in itself. The panel only passes the steps to it with its `CONNECTOR_TOKEN`: the server, not the page, says which
user it is for, and the number, the code and the password are written neither to the database nor to the logs. The role
`admin_app` cannot read the sessions (`core.sessions`, `core.logins`).

## Signing in and protection

- The panel listens only on an address in the edge network (`EDGE_ADMIN_IP:8080`), where there are only the reverse proxy and `gateway`.
- Pangolin (or another proxy) signs people in: it sets the header `Remote-Email` and overwrites the one the client
  has sent. Only the addresses in `ADMIN_EMAILS` are let in; if that is empty, nobody is.
- Changes are accepted only as JSON from a page of the panel itself (it checks that `Origin` = `ADMIN_ORIGIN`), so another site cannot
  "click" for the owner.
- The panel can write the key of a recognition service but cannot read it back: it shows only the last 4 characters.
- What the owner does in the panel is written to `audit`. The bot sends no message about it: the owner already knows.
- Only the owner can answer the agent's request, change the level of writing or allow a chat: the agent has no tools for that, and the role `mcp_app`
  has no rights to it in the database ([security.md](security.md#how-it-is-protected)).

## Safety of the page

The panel serves everything itself: no scripts, fonts or pictures from outside. CSP: `default-src 'none'`; scripts, styles,
fonts and requests only from `'self'`, without `unsafe-inline` and `unsafe-eval`. Components that add a `<style>` while they run
are replaced (`panel/src/lib/style-singleton.ts`) or have it cut out in the build (`panel/build/csp-styles.ts`; if an update of a dependency has moved
that code, the build fails). Codes, passwords and the number are only in the input field until they are sent.

## Development

Node 22.12+ or 24+, in the folder `panel/`:

```bash
npm ci
npm run dev          # Vite; /api is proxied to PANEL_BACKEND (http://localhost:8765 by default)
npm run typecheck
npm run lint
npm test             # vitest
npm run build        # panel/dist
npm run preview      # the built page with the same CSP, /api is proxied in the same way
```

Touch sizes come from the variant `touch:` (`panel/src/index.css`): a screen of up to 767 px, or touch at any width. Buttons
are then 40 px or more, and the text of an input field is 16 px, otherwise an iPhone zooms the page in. Bars that stay on the screen while
it scrolls are marked `data-bar`: the page does not hide a focused element under them.

`PANEL_BACKEND` is the address of a running panel. The proxy also sends it as `Origin`, so `ADMIN_ORIGIN` of the backend has to be the same;
the proxy does not add the header `Remote-Email`: whatever stands in front of `reader/admin.py` has to set it. You do not have to build the page
for the server: `docker compose build` does that. To run `reader/admin.py` without the image, use `npm run build` and
`WEB_DIR=panel/dist`; without the built pages the panel does not start. The page takes its language from `<html lang>`, which the server sets, so
for `npm run dev` change `lang` in `panel/index.html` yourself.

## Test

```bash
DATABASE_URL=postgresql://reader:pw@localhost:5432/reader PYTHONPATH=. python tests/admin.py
```

On an empty database it checks who may enter, what the role sees, the switch, settings, keys, several accounts, and connecting an account with a
stand-in for `connector`. The page itself is checked by `typecheck`, `lint` and `test` in `panel/` (a separate CI job).
