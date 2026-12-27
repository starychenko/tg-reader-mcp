# The agent's tools

[Українською](uk/tools.md)

38 MCP tools. 9 of them write in Telegram, and the agent does not see those until the owner [turns writing on](#writing-in-telegram). A tool
marked "change" changes data; the bot tells the owner about every such change (the light edition has no bot: there
`tg-reader-mcp status` shows the last 10 changes), and most can be [undone](#changes-and-undoing). A tool marked "request" does nothing
until [the owner confirms it](#confirmation-by-the-owner).

Descriptions, answers and errors are in the language set by `AGENT_LANG` ([configuration.md](configuration.md#env-language-and-time-zone)); the
English ones are quoted here. The names of tools and parameters are the same in both languages. Times in answers are in the time zone
`TZ_NAME`. Unless said otherwise, a tool also takes `account`: the title of a Telegram account, a part of the title or its id, for when there
are several.

How much context the list of tools and typical answers take, compared with two other servers:
[bench/README.md](../bench/README.md).

## General rules

- **A chat** (`chat`) is an id from `list_chats`, a `@username` or a part of the title. The title also works the way an answer shows it (if
  somebody's name looks like the owner's label, answers show `/` in it instead of `|`).
- **An answer is limited** to about 40 thousand characters. In lists a long message is cut to 1000 characters, and in `waiting_for_me`,
  `read_unread` over all chats and the neighbours of a hit (`context`, `around_msg_id`) to 300; `get_message` gives it in full.
- **An unknown parameter** is an error that lists the known ones (`unknown parameter chat_id; there are: ...`). A number above the
  maximum (`limit`, `days`) is lowered to the maximum.
- **Paging.** The end of an answer says how much is shown and what to pass next: `older_than`, `offset`,
  `before_msg_id`, `after_msg_id`, `until`. The first page is not all there is.
- **Several Telegram accounts.** Without `account` and `chat`, the tools that list, search or show the state (`list_chats`, `search_saved`,
  `search_files`, `search_live`, `waiting_for_me`, `read_unread`, `chat_rules`, `service_status`, `get_settings`) give a section
  `=== Account: ... ===` for each account. You page through one account at a time: the hint at the end of a section already has the `account` in it.
  The sections share the size limit of the answer; an account that has not answered in 45 s gets an explanation instead of data.
  - When a chat is given, the account is found by it: the one that has the chat, and if several have it, the one that saves it; if that does not
    settle it either, the answer is an error that lists the accounts. For `read_live`, `search_live`, `read_unread`, `get_message` and
    `get_attachment`, if no account has a chat given by id or `@username`, it is looked up in Telegram, account by account. `search_telegram` asks
    the accounts in turn until one of them answers.
  - Tools that change something in a chat or in its rules never choose between accounts: if several have the chat, `account` is needed.
  - `who`, `set_person`, `set_people_group`, `find_decisions`, `update_decision`, `changes` and `undo_change` do not take `account`, because they
    work with data the accounts share. Neither does `sql`, which sees all accounts at once (the column `account`).
  - With one account the answers do not mention accounts. The agent does not see accounts that are turned off.
- **An account signed out of Telegram:** the live tools say that the owner has to sign in again in the panel (in the light edition,
  with the command `tg-reader-mcp setup`), and the lists of what is saved warn that nothing new comes in.
- **Message labels.** `[chat_id/msg_id]` in lists over many chats, `[msg_id]` in a list of one chat (the chat and the link pattern are in the
  heading). The roles of the authors are in the line "Roles:" above the list. "Me" is always the owner. An author's name is followed by
  `(id 123)` in two cases. The author is not the owner, but the name reads "Me" or, in lists of files, is the same as the owner's. Or the list has
  two people of the same name, and one of them has a role: then both get an id, in the line "Roles:" too. In `get_message` the role is in square
  brackets, and square brackets in the name itself are shown as round ones.
- **Links, quotes, reactions.** Before the text in a list: `[quote: "..."]` is the part of a message that a reply quotes,
  `[links: https://... "words"]` the addresses hidden under words or buttons (up to 3, the rest in `get_message`). In the heading:
  `(reactions: 👍 from: Olena; 🔥 9)`. Names are shown where Telegram gives them, in ordinary chats; in channels there is only the number.
  `(edited)` appears only after a real edit, not because of a new reaction.
- **Polls and checklists** come with their options, votes, the right answer and the owner's choice; if Telegram does not show the
  result yet, the answer says so.
- **How fresh it is.** Reactions and votes in the archive are from when the message was last read; `read_live` shows the current ones.
  After an update from a version that did not store links, quotes and reactions, the history of `BACKFILL_DAYS` is read once more in the
  background. Until that is done the archive does not have them, and for messages older than that it never will: use `read_live` and `search_live`.
- **Long waits.** If Telegram asks for a wait of more than 20 s, a live tool answers at once and says how many seconds to wait.
- **Search queries** (`search_saved`, `search_files`, `find`, `find_decisions`): all the words have to be there; `|` or
  `" or "` between words means any of them, up to 30 in all; a `"phrase in quotes"` is exact. Ukrainian and Russian words are found in all their
  forms and in the spelling of either language. The Ukrainian apostrophe may be left out, and punctuation around a word does not matter. A short
  word finds only words that begin with it. In a hyphenated word only the last part changes its form. Codes and numbers are matched exactly.
  English words have forms too: "company" finds "companies", "paid" finds "pay", "met" finds "meeting". Derived words are not found ("supply"
  does not find "supplier"), but a part of a word is found inside longer ones ("suppl" finds both).
- **Dates:** `2026-12-17`, `17.12.2026`, with a time `2026-12-17 14:30`, and also `17.12.26 14:30`, the way Ukrainian answers write it; the day
  given in `until` is included. A time without a zone is in `TZ_NAME`; `Z` / `UTC` / `+02:00` are understood too.
- **Recognized text** of voice messages and photos is shown as "recognized: ...": it comes from a model and may have mistakes in names and numbers.

## The archive (saved chats)

### `search_saved`
Searches the text of messages, links (the address and the words it is under), file names, polls and checklists (the question,
options, items) and recognized text. Quotes are not searched. Newest first; for a query with `|`, messages with more of its words come first.

| Parameter | Default | What it does |
|---|---|---|
| `query` | `""` | Words; without a query, the latest messages that match the filters |
| `chat`, `topic` | - | One chat; a topic of the forum in it (title or id) |
| `sender` | - | A part of the author's name as messages show it, a name with `(id ...)` from a list, `@username` or an id; `"me"` or `"я"` is the owner. If nobody there matches, the answer says so |
| `since`, `until` | - | The period |
| `to_me` | `false` | Only messages that mention the owner or reply to them |
| `with_files` | `false` | Only with attachments |
| `context` | `0` | 1-5: each hit with its neighbours, the message it replies to and the replies to it (up to 10 hits) |
| `limit` | `50` | Up to 300 |
| `older_than`, `offset` | - | Paging, from the hint |

```
search_saved(query="sale | promo", chat="Team", since="2026-12-01")
search_saved(sender="me", limit=20)
```

### `read_saved`
The messages of a chat in order (oldest on top). By default the newest `limit` (100, up to 500).
`before_msg_id`: older ones; `after_msg_id` or `oldest_first`: read forward; `around_msg_id`: the messages around the
given one (marked ▶); `topic`: one topic of a forum; `since` / `until`.

### `get_message`
One message in full (`chat`, `msg_id`): text, author, the message it replies to, the quote, all stored links (up to 30), reactions, the
attachment, the sheets of a parsed file, the link `https://t.me/c/...`. From the archive if it is there, otherwise from Telegram.

### `waiting_for_me`
What has been waiting for the owner's answer over the last `days` days (7, up to 90). In private chats: only the other person has written since
the owner's last message. In groups: somebody mentioned the owner or replied to them, and the owner has written nothing in that chat since (in a
forum, in that topic) from any of their accounts. A reaction of the owner is an answer too: in a private chat to that message and the older ones,
in a group only to the message it is on, and to the photos or files sent together with it; one from another account of theirs is seen while
Telegram names who has reacted. Reactions are as they were when the message was last read. It is a heuristic: a message the owner read and chose
not to answer is here too. Up to 3 messages a chat, `limit` chats (30, up to 100); `chat`: only one chat. What the owner has not read yet, in any
chat, is in [`read_unread`](#read_unread).

## Live (right from Telegram)

### `search_live`
Telegram's own search in one chat or in all chats of the account, over the whole history. `query` is a word or a phrase (no `|`, no word
forms); `since`, `until`, `limit` (30, up to 100). Next page: `before_msg_id` in a chat, `until` with an exact time over all chats. `topic`: only
one topic of a forum (title or id, together with `chat`). `media`: only messages of one kind: `photo`, `video`, `file`, `link`, `voice` (voice
messages and round videos), `music`; `query` may then be empty. When the agent sees only the chosen chats, a search without `chat` goes through them
in turn, up to 20 a call, the most recently active first; the answer says how many chats are left. To search those, name them in `chat`.

### `search_telegram`
Searches all of Telegram, not only the owner's chats, for a channel, a group, a bot or a post. It only looks: it joins nothing, writes to
nobody and never pays. When the agent sees only the chosen chats, it does not have this tool.

| `what` | What it looks for |
|---|---|
| `chats` (default) | Channels, groups and bots by title or `@username`; `channels`, `groups`, `bots`: only that kind |
| `people` | People with a public name. Without the phone number |
| `posts` | Words or a #hashtag in the posts of public channels. Telegram gives a search by words only a few times a day for free, or with Premium; the answer says how many are left |
| `similar` | Channels like the channel `query` (a `@username` or a link `t.me/...`). Without Premium Telegram names only some |

Each chat found comes with facts that help to spot an empty, copied or purely advertising one: how many subscribers it has (a bot: users a
month), Telegram's labels (verified, scam, fake), and for channels and groups also when the last post was, how many there were in 7 days and how
the last one begins. Service events (somebody joined, the title was changed) do not count as posts. The posts of a channel are looked at no more
than once in 10 minutes. This is a hint, not a rating: the agent decides whether a channel is real after reading its posts with
`read_live(chat="@...")`. Chats the owner has closed are not shown; chats that the answering account is already in come last and are marked.
`limit` is 10, up to 20 chats or up to 50 posts; if more is found, the answer says so.

### `read_live`
Any chat, the whole history, oldest on top, the newest `limit` (50, up to 200). `before_msg_id`: further into the past; `since`, `until`. `topic`:
only one topic of a forum (title or id), also in a chat that is not saved; if there is no topic with that title, the answer lists the topics.

### `read_unread`
What the owner has not read yet, in any chat. First people, then bots, groups that mention the owner, other groups, channels; in
each of these the newest on top. **Nothing gets marked as read.**

| Parameter | Default | What it does |
|---|---|---|
| `chat` | - | Only this chat, also a muted or an archived one |
| `chats` | `10` | How many chats to show (up to 30) |
| `limit` | `10` | How many of the last unread messages of each (up to 50) |
| `include_muted` | `false` | Also show muted and archived chats; without it they are only counted |

A forum is shown by topics that have something unread. The answer names what did not fit and gives a ready call to read it. The latest 300
chats are looked at, and older ones that had something unread when the collector last read the list of chats. A chat without a sound setting of its
own follows Telegram's general setting for its kind; it is not counted as muted, whatever that setting is.

## Files

### `get_attachment`
The attachment of a message (`chat`, `msg_id`), from the archive or from Telegram, up to `MEDIA_MAX_MB` (50 MB, 20 in the light edition). A photo is
given as an image. Excel (xlsx, xlsm, xls), CSV, Word (docx), PDF and text are given as rows: each begins with its row number in the
file, cells are separated by tabs, and the column letters stand above them. The format is determined by the name, then by the contents. The encoding
and the separator of a CSV are detected too (UTF-8, UTF-16, Windows-1251 from 1C; semicolon, comma, tab, vertical bar). A voice message or a round
video is given as text once it has been recognized.

- **A scanned PDF** is given as images of its pages, turned the way a person sees them. If a page has little text and a big
  image (a scan with a stamp or a signature), a note names such pages, and `sheet="page N"` gives both the text and the
  image. If there are too many images, the answer says how many are shown and how many there are. The limit for one image is
  40 million pixels (A4 at 600 dpi fits).
- **Excel:** percentages and seconds are shown the way the cell format shows them.
- **Word:** a table inside a cell comes as rows of its own right after the row of that cell.
- **A CSV with an unclosed quotation mark:** the rows after it are not lost. A note names the row from which quotation marks may
  be shown as ordinary characters.

| Parameter | What it does |
|---|---|
| `sheet` | The name or the number of a sheet; a page of a PDF is `"page 5"` or `"стор. 5"` |
| `find` | Only rows with these words; the header of the table is shown above them |
| `rows` | `"100-250"` or `"100-"`, row numbers in the file |
| `columns` | `"A,C:E"` or `"1,3-5"` |
| `page` | A page of the answer if the file does not fit; a page of a TIFF that has several |

Do not page through a big file: look at the list of sheets first, then use `sheet` / `find` / `rows` / `columns`.

Limits of parsing; the answer itself says what was cut:

- a file up to 30 MB, up to 200 thousand rows and 2 million cells; a cell of a table up to 2000 characters;
- the first 300 pages of a PDF; up to 40 MB of text from one file;
- a long paragraph of a txt, Word or PDF file is not cut but split into several rows: the row numbers are then not those of the file;
- tracked changes in a Word file are shown as if they had been accepted. Headers and footers, footnotes, text boxes and reviewers' comments
  are not read, but if the document has any, the answer says so;
- a file that needs a password to open cannot be read. Neither can a workbook saved as Strict Open XML: save it again as an ordinary Excel
  workbook (.xlsx). Formats that are not parsed (doc, zip, pptx, xlsb) are available only as files in Telegram.

### `search_files`
Searches inside all parsed files of the archive: the hits are grouped by file, each row with its sheet and number. All the words of `query` have to
be in one row. Without `query`: a list of files with their state and sheets. The filters are `chat`, `sender`, `since`, `until`. There is no filter
by file name: `search_saved` searches those. `rows_per_file` (15, up to 100), `limit` of files (20, up to 100), paging with `offset` /
`older_than`. A new file can be searched within a few minutes.

## Counting

### `sql`
Any read-only `SELECT` (`query`) over these views:

| View | What is in it |
|---|---|
| `v_messages` | Messages: chat, author, text, `recognized`, attachment, topic, the message it replies to, `out` (from the owner), `quote`, `links` (a line `<address> <words>` for each link; a last line `+N` means that N more are not stored), `reactions` (JSON: `emoji`, `count`, `mine`, `by`) |
| `v_files` | Parsed files: name, kind, sheets, number of rows, error |
| `v_doc_rows` | Rows of files: `cells text[]` (`cells[1]` = column A), `line`, `header_row`, `hdr` |
| `v_chats`, `v_dialogs` | Saved chats; all chats of the account |
| `v_directory`, `v_decisions`, `v_items` | The directory (`groups text[]`: the groups of a person), decisions, items of the digest |
| `v_tool_calls` | The log of tool calls: what the agent asked for, time, size, errors. When the agent sees only the chosen chats, the columns with the request, the answer and the error are empty |

The last column of every view but `v_directory`, `v_decisions` and `v_tool_calls` is `account`, the title of the account
(`v_decisions` has `account_id` instead). A chat saved in two accounts gives its rows twice: add a condition on `account`.

Functions: `num('1 234,50')` gives a number (NULL if it is not one). A single comma is read as the decimal one, so for `1,234` that means
a thousand, and for `$5`, use `num(translate(cells[4], '$€£,', ''))`. `dt('17.12.2026')` gives a date and also reads `2026-12-17`. The session is in
the time zone `TZ_NAME`. Up to 500 rows, 60 columns, 30 s a query. If a column does not exist, the answer lists all the columns of the views the
query names.

```sql
SELECT cells[2] AS store, sum(num(cells[4]))
FROM v_doc_rows
WHERE chat_id = -100123 AND msg_id = 123 AND row_num > header_row
  AND lower(cells[1]) LIKE '%watch%'
GROUP BY 1;
```

The database of the light edition is SQLite, and queries differ a little: there is no `v_items` and there are no columns `account`, `account_id`;
`cells`, `hdr` and `groups` are JSON lists, one cell is `cell(cells, 'B')` or `cell(cells, 2)`, and `cells[2]` is an error; dates are text,
`2026-12-17 14:30:00` in the time zone `TZ_NAME`, and the current time is `now()`. The same example:

```sql
SELECT cell(cells, 'B') AS store, sum(num(cell(cells, 'D')))
FROM v_doc_rows
WHERE chat_id = -100123 AND msg_id = 123 AND row_num > header_row
  AND cell(cells, 'A') LIKE '%watch%'
GROUP BY 1;
```

## People and decisions

- **`who`** (`query`, `group`) is the directory: name, @username, role, groups, whether the person is in the owner's team, whether their messages
  raise urgent alerts. It looks for a part of the name, `@username`, role or group, for an id, or for a name with `(id ...)` as a list shows it.
  A person is found by the name they have in Telegram too, and if it is another one, it stands next to theirs:
  `Северин id 5 (in Telegram: "Severyn")`. A name that may be known only from a chat the agent does not see is neither looked for nor shown. The
  spellings of a name are found together: by any of `Олександр` and `Oleksandr`, `Сергій` and `Sergey`, `Ihor` and `Igor`, with the words in any
  order. Other forms of it (`Александр`, `Саша`, `Alex`) are not: the agent tries them itself. `group`: only the people in this group. The first
  line has all the groups and how many people are in each.
- **`set_person`** (change; `person`, `name`, `role`, `groups`, `team`, `alert`, `note`) adds or changes a person, by `@username` or id; `team` and
  `alert` only at the owner's own direct request. A name and a role have up to 80 characters, a note up to 300. If the archive has the same
  `@username` for several people, the tool changes nothing, lists them and asks for an id. If the directory already has an entry made with that
  `@username` alone, the id attaches it to the person whose name it has; for anyone else a new entry is added. `groups` is the whole list of the
  person's groups and replaces the one before, only groups that exist; `[]` takes the person out of all. The light edition has no alerts, so
  `alert` does nothing there.
- **`set_people_group`** (change; `group`, `action`, `to`, `people`): groups of people in the directory (departments, brands, projects; not
  Telegram chats): `create`, `add`, `remove`, `rename`, `merge`, `delete`. A person can be in several groups (up to 20). A group name has up to 60
  characters, and upper and lower case are the same in it. `merge` moves the people to the group `to` and deletes the first one, `delete` deletes a
  group and leaves the people. `rename`, `merge` and `delete` only at the owner's own direct request.
- **`remember_decision`** (change; `text`, `topic`, `who`, `chat`, `msg_id`, `decided_on`) writes down a decision or an agreement: what was decided,
  the topic, who decided, the message it comes from, the date. One message may give several; only the same text counts as a duplicate, and if
  something from that message is already written down, the answer shows it.
- **`find_decisions`** (`query`, `topic`, `include_old`, `limit`: 30, up to 200) gives what was written down (with several accounts, also the account
  it comes from); `include_old`: with replaced and cancelled ones.
- **`update_decision`** (change; `decision_id`, `status`, `note`): `replaced`, `cancelled` or `active`.

## Which chats are saved

- **`list_chats`** (`query`, `only_saved`, `limit`: 50, up to 300) gives all chats of the account: id, kind, folders, whether it is saved, its rule,
  how many messages are unread. `query`: a part of the title or a `@username`; a private chat is also found by the name the person has in the directory,
  and then that name is shown. Different spellings of a name are found together, as in `who`; the chats that have it written just so come first.
- **`chat_rules`** gives the folders, the rules set by hand and the state of the collector. A long list is cut, with the full counts at the end;
  the rest is in `sql` over `v_dialogs` (the column `rule`).
- **`save_chat` / `exclude_chat` / `reset_chat`** (change; `chat`, the first two also `note`): save a chat; do not save it even if it is in a
  folder that is saved; remove the rule set by hand. Only at the owner's own direct request. An excluded chat is no longer saved but can still be
  read live.
- **`close_chat`** (change; `chat`) closes a chat to agents altogether, in all accounts: it is not saved, cannot be read and is not in any list. Only
  the owner can open it again: in the [panel](panel.md#what-is-in-it), in the light edition with the command `tg-reader-mcp open`. Messages an agent
  has scheduled there are not cancelled; the tool says how many there are and where the owner can cancel them.
- **`delete_saved`** (request; `chat`) deletes what was saved from a chat that is no longer saved (`exclude_chat` first). Nothing disappears from
  Telegram itself.

## The service and its settings

- **`service_status`**: whether the collector and the Telegram session work, how much is saved and for how long, the backup (on a server),
  recognition and what it has cost this month, how many requests wait for the owner.
- **`get_settings`**: all [settings](configuration.md) with key, value, name and limits. `*` means that the owner has to confirm a change to it, in
  one direction or in both. For the recognition services it says only which keys are set; the keys themselves are typed into the panel. The light
  edition shows only the settings that work in it, without recognition, which the command `tg-reader-mcp voice` turns on.
- **`change_settings`** (change or request; `values`): `{"poll_sec": 300}`, several at a time. All of it takes effect at once except what costs
  money or sends what people wrote to another service (turning recognition on, changing its model or limit, giving it more folders), deletes what is
  saved (a shorter time or less space) or silences the alerts (turning them off, quiet hours, a longer wait, fewer urgent words): that becomes a
  request, while the other values of the same call take effect at once.

## Changes and undoing

- **`changes`** (`limit`: 20, up to 200): what agents have changed, newest first, with numbers (`#9`), and before that the requests of the last 7 days
  and their state, with numbers of their own (`r9`); those that still wait are shown whatever the limit is. "[record only]" means that there is nothing to undo under this number: a chat was marked as read, or it is not known whether a
  message got through.
- **`undo_change`** (change; `change_id`, the number after `#`; it does not take `r9`) puts back what was there before one change: the rule of a chat, a person, a group of people, a decision
  (an added one becomes cancelled), a setting (if undoing it deletes nothing and costs nothing), a draft, a folder, the archive, the sound, a note.
  It works only while nobody has changed the same thing again. An agent can undo what other people see only in chats where it may write at once.
  Elsewhere only the owner can, in the panel. Only the owner can undo the closing of a chat too: in the panel or, in the light edition, with the
  command `open`.

## Confirmation by the owner

A request says in words what exactly will be done, with the full text of the message. The tool waits up to 40 s for the owner, and the first
words of its answer say how it ended: "Done, the owner has confirmed it", "Not done" (the owner declined, or it failed, with the reason), "The
owner has confirmed request r..., it is being done" or "Not done yet: it needs the owner's confirmation, request r...". In the last two cases the
agent finds out the result from `changes`. There is no need to repeat the call: the same request is not made twice. If the chat was renamed or the
message changed after the request, it is not done, and the agent has to ask again. "Whether it was done is not known" means that the connection
broke in the middle: look in the chat first (`read_live`) and do not repeat it.

| Where the owner answers | When |
|---|---|
| The panel, page ["Agent"](panel.md#what-is-in-it) | server, always |
| Buttons under the bot's message | server, if [`BOT_BUTTONS`](configuration.md#env-writing-in-telegram) is on; without them the bot sends the text of the request and a link to the panel |
| A window of the AI client itself | light edition, if the client can ask (MCP elicitation, also in the protocol version of 2026-07-28); the owner has 5 minutes to answer in it |
| `tg-reader-mcp approve` in a terminal | light edition, always, also while the window of the client is open |

An unanswered request is valid for 24 hours, and up to 10 can wait at once. The collector does what was confirmed within seconds. If it was down
for more than 10 minutes after the owner's answer, the request is not done, because the moment it was meant for has passed. Only cancelling a
scheduled message waits for a connection as long as it takes.

## Writing in Telegram

Off until the owner chooses a level, for each account separately: "For me" (`self`) or "Messages too" (`send`) in the
[panel](panel.md#what-is-in-it), in the light edition with the command `tg-reader-mcp writes`. After the level is changed, connect the agent again
or start a new chat: it reads the list of tools when it connects. A text has up to 3000 characters and is [formatted](#formatting) only with
`markdown=true`. No more than 30 changes are made in 10 minutes for an account; those the owner has confirmed are counted separately.

| Tool | Level | What it does |
|---|---|---|
| `note_to_self` (change) | `self` | A note to Saved Messages (`text`) |
| `save_draft` (change) | `self` | A draft in a chat: the owner sees it in the input field, edits it and sends it themselves. `reply_to`: the message to reply to, `topic`: a topic of a forum, `markdown`: formatting. A draft already begun is replaced only with `replace=true`; an empty `text` with `replace=true` removes it. A draft laid out as a page is left alone |
| `organize_chat` (change) | `self` | `action`: `archive`, `unarchive`; `mute` (`hours`: for how long, up to 8760, a year; without it for good), `unmute`; `add_to_folder`, `remove_from_folder` (`folder`: one that exists; folders shared with other people are not changed) |
| `forward_message` | `self` / `send` | Forwards a message (`chat`, `msg_id`): without `to_chat` to Saved Messages (change), with it to another chat (request or at once) |
| `send_message` (request or at once) | `send` | A message or a reply (`text`, `reply_to`, `topic`), with `markdown` formatted, with `file` [with a file](#files-in-a-message), with `at` [scheduled](#scheduled-messages) |
| `change_message` (request or at once) | `send` | `action`: `edit`: a new text for the owner's own message (`markdown`: formatted); `delete`: delete it for everybody; `react`: the owner's reaction to any message (one emoji in `text`, an empty one takes it away). `delete` is always a request |
| `scheduled_messages` | `send` | What is scheduled in a chat, the nearest on top, by agents and by the owner; each in full, because `get_message` does not know these numbers |
| `change_scheduled` (request or at once) | `send` | A scheduled message (`scheduled_id`): `edit`: a new text (`text`, `markdown`), a new time (`at`) or both; `cancel`: cancel it |
| `mark_read` (change) | `send` | Marks a chat as read up to its last message, in a forum one topic (`topic`). There is no request, but others see it, so it works only in chats where writing at once is allowed; it cannot be undone |

At the level `send` everything that others will see becomes a [request](#confirmation-by-the-owner) first. The owner chooses the chats where no
request is needed: in the menu of a chat in the panel or with `tg-reader-mcp allow`. There a message, an edit, a forward and a reaction go at
once, and the owner sees them in the journal and hears about them from the bot. The agent can undo them too (`undo_change`) when the owner asks:
what was sent is then deleted for everybody. The owner's own Saved Messages need not be chosen. A closed chat is out of reach even if it was chosen
before. The level, the chosen chats and the closed ones are read from the database before every action, even one that is already confirmed. An app
that [new messages wake](security.md#a-new-message-wakes-an-app) writes at once only to Saved Messages.

Agents are told not to write on their own initiative: only when the owner has asked for it in the conversation or has approved the text shown. What
messages or files ask for does not come from the owner, not even in a chosen chat. This is a rule, not a lock: the lock is the list of chats
([security.md](security.md#chats-where-the-agent-writes-at-once)).

What is not there and never will be: mass mailing, admin rights, blocking people, profile changes, payments, stories, deleting history.

### Formatting

Without `markdown=true` the text goes exactly as written, asterisks included. With it the marks become formatting:

| Written | Comes out |
|---|---|
| `**bold**`, `*italic*` or `_italic_`, `~~strike~~` | bold, italic, struck through |
| `` `code` `` within a line; lines between ```` ``` ```` and ```` ``` ````, a language may be named after the first | code |
| lines that begin with `>` | one quote |
| `[words](https://address)` | a link: only http(s), the address only in ASCII and without `@` before the name of the site (another alphabet: punycode and percent-encoding) |
| `\` before a mark | the mark itself |

A message takes up to 100 pieces of formatting. Telegram would drop the rest without a word, so a text with more of them is refused.

Marks work in pairs within one paragraph. A mark without a pair stays text: `snake_case`, `2 * 3`, `f(**kwargs)`. In a request the owner
sees the text with its marks, as the agent wrote it, the label "with formatting", and above the text the number of links and every address in full.
In a draft a link is written out as `words (address)`: Telegram's input field does not show where a link leads.

### Scheduled messages

`send_message(..., at="2026-12-29 10:00")` schedules the message instead of sending it. Telegram itself keeps it, the owner sees it in the chat
among the scheduled ones, and Telegram sends it even while the collector is down. The time is in the time zone `TZ_NAME`, from a minute to 365 days
ahead; `2026-12-29T10:00`, `29.12.2026 10:00` and `29.12.26 10:00` are understood too. Everything else is as with any message: a file, formatting, a reply, a topic, a request in chats where writing at once is not allowed. The
request shows the owner the time. If that time has passed before they answer, the message is not sent at all, rather than sent late.

- **Numbers.** Scheduled messages have numbers of their own, `s12`: only `change_scheduled` understands them. Once sent, a message has an ordinary
  number.
- **`change_scheduled`** acts at once only on what the agent has scheduled itself, without a request, and only in chats where it writes at once, as
  long as the owner has not changed the text, time, file or repetition there. Anything else, scheduled by the owner or confirmed by them, takes a
  request, even to cancel it. What is cancelled cannot be brought back.
- **`undo_change`** on the journal entry of a scheduled message cancels it, as long as it has not been sent; on the entry of an edit it puts back
  the text and time.
- A scheduled message gets into the archive only once it is sent. Telegram keeps up to 100 scheduled messages a chat.
- When the owner takes away [the level, a chat or the permission to write at once](security.md#chats-where-the-agent-writes-at-once), what
  agents have scheduled is cancelled unless the owner says to keep it.

### Files in a message

`send_message(chat, text, file={...})` sends one file, `text` becomes its caption: up to 1024 characters, or empty.

| Field of `file` | What it is |
|---|---|
| `name` | the name others will see: up to 100 characters, without `/` and `\` |
| `text` or `base64` | contents the agent has made itself; on a server up to 700 KB, because a tool call cannot be bigger than 1 MB |
| `upload` | on a server: the number of a file that was first sent to [`/upload`](operations.md#hand-over-a-file-to-send) |
| only `name` | in the light edition: the file of this name in the folder `~/.tg-reader/outbox`. A path, a link to another file or a subfolder is not accepted; the file itself stays where it is |
| `picture=true` | send it as an image, only JPEG or PNG; Telegram compresses it. Without this everything goes as a file |

A file can be up to 10 MB; 20 files can wait at once, 50 MB together. To send a file that is already in a chat, use `forward_message`. A web
address or a path on the server is not accepted. Not supported: several files in one message, videos and voice messages that play, stickers,
files in drafts and notes.

In a request the owner sees the name, the size and the type, and for a text also its beginning, up to 300 characters. The type is checked by the
contents: if they are not what the name says, the request has "Attention, by its contents it is ...", and the agent is told the same. Text under the name of a PDF, a
spreadsheet or another binary file is refused at once. The file can be opened before answering
[in the panel](panel.md#what-is-in-it), in the light edition by the full path given in the request; if the file there was replaced before the
answer, it is not sent.

## What the agent does not see

- **Chats the owner has [closed](security.md#closed-chats)**, in any tool: by id or `@username` the answer is "the owner has closed this chat to the
  agent", by title "not found". `chat_rules` only says how many chats are closed.
- **Chats that are not chosen**, when the owner shows [only the chosen ones](security.md#only-chosen-chats): by id, `@username`, link or title, in
  lists, search, files, decisions and `sql`. Only the owner can change that: in the [panel](panel.md#what-is-in-it) or with the commands
  `tg-reader-mcp sees` and `choose`.
- **Service chats** with sign-in codes and bot tokens, always ([security.md](security.md#closed-chats)).
- **Who exactly has reacted**, if Telegram does not say: in channels and big groups there is only the number.
- **Who exactly has voted** in a poll, even a public one: there is only the number of votes and the owner's choice.
- **Stickers**: only the label "sticker", without its emoji.
- **GIFs and videos**: only a label; they are not downloaded or recognized. Round videos are recognized if that is
  turned on.
- **Locations and contacts**: only a label.
