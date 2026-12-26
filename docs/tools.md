# Tools of the agent

[Українською](uk/tools.md)

38 MCP tools. 9 of them write in Telegram, and the agent does not see those until the owner [turns writing on](#writing-in-telegram). The
mark "change" means that the tool changes data; the bot tells the owner of every such change (the light edition has no bot:
`tg-reader-mcp status` shows the last 10 changes), and most can be [undone](#changes-and-undoing). The mark "request" means that nothing is done
until [the owner confirms it](#confirmation-by-the-owner).

Descriptions, answers and errors are in the language of `AGENT_LANG` ([configuration.md](configuration.md#env-language-and-time-zone)), and
the English ones are quoted here; the names of tools and parameters are the same in both languages. Times in answers are in the time zone
`TZ_NAME`. Unless said otherwise there is one more parameter, `account`: the title of a Telegram account, a part of it or its id, for when there
are several.

How much context the list of tools and typical answers take, beside two other servers:
[bench/README.md](../bench/README.md).

## General rules

- **A chat** (`chat`) is an id from `list_chats`, a `@username` or a part of the title. The title also works as an answer shows it (in the names
  of others that look like the owner's label, `|` is shown as `/`).
- **An answer is limited** to about 40 thousand characters. In lists a long message is cut to 1000 characters, and in `waiting_for_me`,
  `read_unread` over all chats and the neighbours of a hit (`context`, `around_msg_id`) to 300; `get_message` gives it in full.
- **An unknown parameter** is an error that lists the known ones (`unknown parameter chat_id; there are: ...`). A number over the
  most allowed (`limit`, `days`) is lowered to it.
- **Paging.** The end of an answer says how much is shown and what to pass next: `older_than`, `offset`,
  `before_msg_id`, `after_msg_id`, `until`. The first page is not all there is.
- **Several Telegram accounts.** Without `account` and `chat`, the lists, searches and the state (`list_chats`, `search_saved`, `search_files`,
  `search_live`, `waiting_for_me`, `read_unread`, `chat_rules`, `service_status`, `get_settings`) give a section `=== Account: ... ===` for each
  account. Only one of them can be paged: the hint at the end of a section already has the `account` in it. The sections share the limit of the
  answer; an account that has not answered in 45 s gives an explanation instead of data.
  - When a chat is given, the account is found by it: the one that has the chat, and if several have it, the one that saves it; if that does not
    settle it either, the answer is an error that lists the accounts. For `read_live`, `search_live`, `read_unread`, `get_message` and
    `get_attachment` a chat given by id or `@username` that no account has is tried in Telegram, account by account. `search_telegram` asks the
    accounts in turn until one of them answers.
  - Tools that change something in a chat or in its rules never choose between accounts: if several have the chat, `account` is needed.
  - There is no `account` in `who`, `set_person`, `set_people_group`, `find_decisions`, `update_decision`, `changes` and `undo_change`, which
    work with data shared by the accounts, nor in `sql`, which sees all accounts at once (the column `account`).
  - With one account the answers do not mention accounts. The agent does not see accounts that are turned off.
- **An account signed out of Telegram:** the live tools say that the owner has to sign in again in the panel (in the light edition,
  with the command `tg-reader-mcp setup`), and the lists of what is saved warn that nothing new comes in.
- **Labels of messages.** `[chat_id/msg_id]` in lists over many chats, `[msg_id]` in a list of one chat (the chat and the pattern of a
  link are in the heading). The roles of the authors are in the line "Roles:" above the list. "Me" is only ever the owner. `(id 123)` after the
  name of an author means that this is not the owner although the name reads "Me" or, in lists of files, is the same as theirs, or that
  the list has a namesake of a person with a role: then both have an id, in the line "Roles:" too. In `get_message` the role is in
  square brackets, and square brackets in a name itself are shown as round ones.
- **Links, quotes, reactions.** Before the text in a list: `[quote: "..."]` is the part of a message that the answer quotes,
  `[links: https://... "words"]` the addresses hidden under words or buttons (up to 3, the rest in `get_message`). In the heading:
  `(reactions: 👍 from: Olena; 🔥 9)`. There are names where Telegram gives them, in ordinary chats; in channels there is only the number.
  `(edited)` appears after a real edit only, not because of a new reaction.
- **Polls and checklists** come with their options, votes, the right answer and the owner's choice; if Telegram does not show the
  result yet, the answer says so.
- **How fresh it is.** Reactions and votes in the archive are from when the message was last read; `read_live` shows the present ones.
  After an update from a version that did not store links, quotes and reactions, the history of `BACKFILL_DAYS` is read once more in the
  background. Until that is done, and in older messages after it too, the archive does not have them: use `read_live` and `search_live`.
- **A long pause asked for by Telegram.** A live request that Telegram wants to wait more than 20 s for is answered at once, with the number of seconds.
- **Search queries** (`search_saved`, `search_files`, `find`, `find_decisions`): all the words have to be there; `|` or
  `" or "` between words means any of them, up to 30 in all; a `"phrase in quotes"` is exact. Ukrainian and Russian words are found in all their
  forms and in the spelling of either language, the Ukrainian apostrophe may be left out, punctuation around a word does not matter. A short
  word finds only words that begin with it. In a hyphenated word the last part takes other forms, codes and numbers are looked for exactly.
  English words have forms too: "company" finds "companies", "paid" finds "pay", "met" finds "meeting"; not derived words ("supply" does not find
  "supplier"), while a part of a word is found inside longer ones ("suppl" finds both).
- **Dates:** `2026-12-17`, `17.12.2026`, with a time `2026-12-17 14:30`, and also `17.12.26 14:30`, as Ukrainian answers write it; the day
  given in `until` is included. A time without a zone is in `TZ_NAME`; `Z` / `UTC` / `+02:00` are understood too.
- **Recognized text** of voice messages and photos is shown as "recognized: ...": it comes from a model and may have mistakes in names and numbers.

## The archive (saved chats)

### `search_saved`
Searches the text of messages, links (the address and the words it is under), names of files, polls and checklists (the question,
options, items) and recognized text. Quotes are not searched. Newest first; for a query with `|`, first those with more of its words.

| Parameter | Default | What it does |
|---|---|---|
| `query` | `""` | Words; without a query, the latest messages that match the filters |
| `chat`, `topic` | - | One chat; a topic of the forum in it (title or id) |
| `sender` | - | A part of the author's name, or a name with `(id ...)` as a list shows it; `"me"` or `"я"` is the owner |
| `since`, `until` | - | The period |
| `to_me` | `false` | Only where the owner is mentioned or answered |
| `with_files` | `false` | Only with attachments |
| `context` | `0` | 1-5: each hit with its neighbours, the message it answers and the answers to it (up to 10 hits) |
| `limit` | `50` | Up to 300 |
| `older_than`, `offset` | - | Paging, from the hint |

```
search_saved(query="sale | promo", chat="Team", since="2026-12-01")
search_saved(sender="me", limit=20)
```

### `read_saved`
The messages of a chat in order (oldest on top). By default the newest `limit` (100, up to 500).
`before_msg_id`: older ones; `after_msg_id` or `oldest_first`: read forward; `around_msg_id`: what is around a
message (marked ▶); `topic`: one topic of a forum; `since` / `until`.

### `get_message`
One message in full (`chat`, `msg_id`): text, author, what it answers, the quote, all stored links (up to 30), reactions, the attachment, the
sheets of a parsed file, the link `https://t.me/c/...`. From the archive if it is there, otherwise from Telegram.

### `waiting_for_me`
What has waited for the owner's answer in the last `days` days (7, up to 90): private chats where only the other person has written since the
owner's last message, and mentions of the owner or answers to them in groups after which they have written nothing in that chat, in a forum in
that topic (from any of their accounts). It is a heuristic: what was read and left without an answer is here too. Up to 3 messages a chat, `limit`
chats (30, up to 100); `chat`: only one chat. What the owner has not read yet, in any chats, is in [`read_unread`](#read_unread).

## Live (right from Telegram)

### `search_live`
The search of Telegram itself in one chat or in all chats of the account, the whole history. `query` is a word or a phrase (no `|`, no forms of
words); `since`, `until`, `limit` (30, up to 100). Next page: `before_msg_id` in a chat, `until` with an exact time over all chats. `topic`: only
one topic of a forum (title or id, together with `chat`). `media`: only messages of one kind: `photo`, `video`, `file`, `link`, `voice` (voice
messages and round videos), `music`; `query` may then be empty. When the agent sees only the chosen chats, a search without `chat` goes through them
in turn, up to 20 a call, the most recently active first; the answer says how many are left: those have to be named.

### `search_telegram`
Searches all of Telegram and not only the owner's chats: to find a channel, a group, a bot or a post. It only looks: it joins nothing, writes to
nobody and never pays. When the agent sees only the chosen chats, this tool is not there.

| `what` | What it looks for |
|---|---|
| `chats` (default) | Channels, groups and bots by title or `@username`; `channels`, `groups`, `bots`: only that kind |
| `people` | People with a public name. Without the phone number |
| `posts` | Words or a #hashtag in the posts of public channels. Telegram gives a search by words only a few times a day for free, or with Premium; the answer says how many are left |
| `similar` | Channels like the channel `query` (a `@username` or a link `t.me/...`). Without Premium Telegram names only some |

Each chat found comes with what tells empty, copied and purely advertising ones apart: how many subscribers it has (a bot: users a month), the
marks of Telegram (verified, scam, fake), and for channels and groups also when the last post was, how many there were in 7 days and how the last
one begins. Service events (somebody joined, the title was changed) do not count as posts. The posts of a channel are looked at no more than once in
10 minutes. This is a hint and not a rating: whether a channel is real the agent decides after reading its posts with `read_live(chat="@...")`.
Chats the owner has closed are not shown; those the answering account is already in come last, with a mark. `limit` is 10, up to 20 chats or
up to 50 posts; if more is found, the answer says so.

### `read_live`
Any chat, the whole history, oldest on top, the newest `limit` (50, up to 200). `before_msg_id`: further into the past; `since`, `until`. `topic`:
only one topic of a forum (title or id), also in a chat that is not saved; a title that is not there is answered with the list of topics.

### `read_unread`
What the owner has not read yet, in any chats. First people, then bots, groups that mention the owner, other groups, channels; in
each of these the newest on top. **Nothing gets marked as read.**

| Parameter | Default | What it does |
|---|---|---|
| `chat` | - | Only this chat, also a muted or an archived one |
| `chats` | `10` | How many chats to show (up to 30) |
| `limit` | `10` | How many of the last unread messages of each (up to 50) |
| `include_muted` | `false` | Also show muted and archived chats; without it they are only counted |

A forum is shown by topics that have something unread. What did not fit is named in the answer, with a call ready to read it. The latest 300
chats are looked at, and older ones that had something unread when the collector last read the list of chats. A chat that is loud or silent only
because of Telegram's general setting for its kind counts as one that is not muted.

## Files

### `get_attachment`
The attachment of a message (`chat`, `msg_id`), from the archive or from Telegram, up to `MEDIA_MAX_MB` (50 MB, 20 in the light edition). A photo is
given as an image. Excel (xlsx, xlsm, xls), CSV, Word (docx), PDF and text are given as rows: each begins with the number of the row in the
file, cells are separated by tabs, the letters of the columns stand above them. The format is told by the name, then by the contents; the encoding
and the separator of a CSV are found out too (UTF-8, UTF-16, Windows-1251 from 1C; semicolon, comma, tab, vertical bar). A voice message or a round
video is given as text once it has been recognized.

- **A scanned PDF** is given as images of its pages, turned the way a person sees them. If a page has little text and a big
  image (a scan with a stamp or a signature), a note names such pages, and `sheet="page N"` gives both the text and the
  image. If there are too many images, the answer says how many are shown and how many there are. The most for one image is
  40 million pixels (A4 at 600 dpi fits).
- **Excel:** percentages and seconds as the format of the cell has them.
- **Word:** a table inside a cell comes as rows of its own right after the row of that cell.
- **A CSV with a quote that is not closed:** the rows after it are not lost. A note names the row from which quotes may be
  shown as ordinary characters.

| Parameter | What it does |
|---|---|
| `sheet` | The name or the number of a sheet; a page of a PDF is `"page 5"` or `"стор. 5"` |
| `find` | Only rows with these words; the header of the table is shown above them |
| `rows` | `"100-250"` or `"100-"`, numbers of rows in the file |
| `columns` | `"A,C:E"` or `"1,3-5"` |
| `page` | A page of the answer if the file does not fit; a page of a TIFF that has several |

A big file is better not paged through: look at the list of sheets first, then use `sheet` / `find` / `rows` / `columns`.

Limits of parsing; the answer itself says what was cut:

- a file up to 30 MB, up to 200 thousand rows and 2 million cells; a cell of a table up to 2000 characters;
- the first 300 pages of a PDF; up to 40 MB of text from one file;
- a long paragraph of a txt, Word or PDF file is not cut but split into several rows: their numbers are then not those of the file;
- a Word file with changes nobody has accepted is shown as if they were accepted. Headers and footers, footnotes, text boxes and comments of
  reviewers are not read, but if the document has any, the answer says so;
- a file with its author's password cannot be read, nor can a workbook saved as Strict Open XML: save that again as an ordinary Excel
  workbook (.xlsx). Formats that are not parsed (doc, zip, pptx, xlsb) are only there as files in Telegram.

### `search_files`
Searches inside all parsed files of the archive: the hits are grouped by file, each row with its sheet and number. All the words of `query` have to
be in one row. Without `query`: a list of files with their state and sheets. The filters are `chat`, `sender`, `since`, `until`; the name of a file
is not one of them, `search_saved` looks for it. `rows_per_file` (15, up to 100), `limit` of files (20, up to 100), paging with `offset` /
`older_than`. A new file can be searched a few minutes later.

## Counting

### `sql`
Any read-only `SELECT` (`query`) over these views:

| View | What is in it |
|---|---|
| `v_messages` | Messages: chat, author, text, `recognized`, attachment, topic, what it answers, `out` (from the owner), `quote`, `links` (a line `<address> <words>` for each link; a last `+N` means that N more are not stored), `reactions` (JSON: `emoji`, `count`, `mine`, `by`) |
| `v_files` | Parsed files: name, kind, sheets, number of rows, error |
| `v_doc_rows` | Rows of files: `cells text[]` (`cells[1]` = column A), `line`, `header_row`, `hdr` |
| `v_chats`, `v_dialogs` | Saved chats; all chats of the account |
| `v_directory`, `v_decisions`, `v_items` | The directory (`groups text[]`: the groups of a person), decisions, items of the digest |
| `v_tool_calls` | The log of tool calls: what the agent asked for, time, size, errors. When the agent sees only the chosen chats, the request, the answer and the error are empty |

The last column of every view but `v_directory`, `v_decisions` and `v_tool_calls` is `account`, the title of the account
(`v_decisions` has `account_id` instead). A chat saved in two accounts gives its rows twice: add a condition on `account`.

Functions: `num('1 234,50')` is a number (NULL if it is not one; a single comma is the decimal one, so for `1,234` that means
a thousand and for `$5` use `num(translate(cells[4], '$€£,', ''))`), `dt('17.12.2026')` is a date and also reads `2026-12-17`. The session is in
the time zone `TZ_NAME`. Up to 500 rows, 60 columns, 30 s a query. A column that does not exist is answered with all the columns of the views the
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
`2026-12-17 14:30:00` in the time zone `TZ_NAME`, and the present moment is `now()`. The same example:

```sql
SELECT cell(cells, 'B') AS store, sum(num(cell(cells, 'D')))
FROM v_doc_rows
WHERE chat_id = -100123 AND msg_id = 123 AND row_num > header_row
  AND cell(cells, 'A') LIKE '%watch%'
GROUP BY 1;
```

## People and decisions

- **`who`** (`query`, `group`) is the directory: name, @username, role, groups, whether they are in the owner's team, whether they raise urgent
  alerts. It looks for a part of the name, `@username`, role or group, for an id, or for a name with `(id ...)` as a list shows it. `group`: only the
  people of this group. The first line has all the groups and how many people are in each.
- **`set_person`** (change; `person`, `name`, `role`, `groups`, `team`, `alert`, `note`) adds or changes a person, by `@username` or id; `team` and
  `alert` only at the owner's own direct request. A name and a role have up to 80 characters, a note up to 300. If the archive has one `@username`
  written down for several people, it changes nothing, lists them and asks for an id. An entry made by such a `@username` alone goes, once an id is
  given, to the one whose name it has; for anyone else a new one is added. `groups` is the whole list of groups in place of the one before, only
  those that exist; `[]` takes the person out of all. The light edition has no alerts, so `alert` does nothing there.
- **`set_people_group`** (change; `group`, `action`, `to`, `people`): groups of people in the directory (departments, brands, projects; not
  Telegram chats): `create`, `add`, `remove`, `rename`, `merge`, `delete`. A person can be in several groups (up to 20), a name has up to 60
  characters, capital and small letters are the same. `merge` moves the people to the group `to` and deletes the first one, `delete` deletes a group
  and leaves the people. `rename`, `merge` and `delete` only at the owner's own direct request.
- **`remember_decision`** (change; `text`, `topic`, `who`, `chat`, `msg_id`, `decided_on`) writes down a decision or an agreement: the point, the
  topic, who decided, the message it comes from, the date. One message may give several; only the same text counts as a repetition, and if
  something from that message is already written down, the answer shows it.
- **`find_decisions`** (`query`, `topic`, `include_old`, `limit`: 30, up to 200) gives what was written down (with several accounts, also the account
  it comes from); `include_old`: with replaced and cancelled ones.
- **`update_decision`** (change; `decision_id`, `status`, `note`): `replaced`, `cancelled` or `active`.

## Which chats are saved

- **`list_chats`** (`query`, `only_saved`, `limit`: 50, up to 300) gives all chats of the account: id, kind, folders, whether it is saved, its rule,
  how many messages are unread.
- **`chat_rules`** gives the folders, the rules set by hand and the state of the collector. A long list is cut, with the full counts at the end;
  the rest is in `sql` over `v_dialogs` (the column `rule`).
- **`save_chat` / `exclude_chat` / `reset_chat`** (change; `chat`, the first two also `note`): save a chat; do not save it even if it is in a
  folder that is saved; remove the rule set by hand. Only at the owner's own direct request. An excluded chat is no longer saved but can still be
  read live.
- **`close_chat`** (change; `chat`) closes a chat to agents altogether, in all accounts: it is not saved, not read and not in any list. Only the
  owner can open it again: in the [panel](panel.md#what-is-in-it), in the light edition with the command `tg-reader-mcp open`. What an agent has
  scheduled there is not cancelled; the tool says how much there is and where the owner can cancel it.
- **`delete_saved`** (request; `chat`) deletes what is saved of a chat that is no longer saved (`exclude_chat` first). Nothing disappears from
  Telegram itself.

## The service and its settings

- **`service_status`**: whether the collector and the session of Telegram work, how much is saved and for how long, the backup (on a server),
  recognition and what it has cost this month, how many requests wait for the owner.
- **`get_settings`**: all [settings](configuration.md) with key, value, name and limits. `*` means that the owner has to confirm a change of it, one
  way or both. Of the keys of the recognition services it only says which are set; the keys are typed into the panel. The light edition shows only
  the settings that work in it, without recognition, which the command `tg-reader-mcp voice` turns on.
- **`change_settings`** (change or request; `values`): `{"poll_sec": 300}`, several at a time. All of it takes effect at once except what costs
  money or sends what people wrote to another service (turning recognition on, changing its model or limit, giving it more folders), deletes what is
  saved (a shorter time or less space) or silences the alerts (turning them off, quiet hours, a longer wait, fewer urgent words): that becomes a
  request, while the other values of the same call take effect at once.

## Changes and undoing

- **`changes`** (`limit`: 20, up to 200): what agents have changed, newest first, with numbers, and before that the requests of the last 7 days and
  their state. "[record only]" means that there is nothing to undo by this number: a chat was marked as read, or it is not known whether a message
  got through.
- **`undo_change`** (change; `change_id`) puts back what was there before one change: the rule of a chat, a person, a group of people, a decision
  (an added one becomes cancelled), a setting (if the way back itself deletes nothing and costs nothing), a draft, a folder, the archive, the sound,
  a note. Only while nobody has changed it again. What other people see an agent undoes only in chats where it may write at once. The rest of that,
  and the closing of a chat, only the owner undoes: in the panel or, for a chat in the light edition, with the command `open`.

## Confirmation by the owner

A request says in words what exactly will be done, with the full text of the message. The tool waits for the answer for up to 40 s, and its first
words say how it ended: "Done, the owner has confirmed it", "Not done" (the owner declined, or it failed, with the reason), "The owner has confirmed
request #..., it is being done" or "Not done yet: it needs the owner's confirmation, request #...". In the last two cases the agent learns the end
from `changes`; there is no need to repeat the call, the same request is not made twice. If the chat was renamed or the message changed after the
request, it is not done and has to be asked for again. "Whether it was done is not known" means that the connection broke in the middle: look in the
chat first (`read_live`) and do not repeat it.

| Where the owner answers | When |
|---|---|
| The panel, page ["Agent"](panel.md#what-is-in-it) | server, always |
| Buttons under the message of the bot | server, if [`BOT_BUTTONS`](configuration.md#env-writing-in-telegram) is on; without them the bot sends the text of the request and a link to the panel |
| A window of the AI client itself | light edition, if the client can ask (MCP elicitation, also by the protocol of 2026-07-28); the owner has 5 minutes to answer in it |
| `tg-reader-mcp approve` in a terminal | light edition, always, also while the window of the client is open |

A request without an answer stands for 24 hours, and up to 10 can wait at once. The collector does what was confirmed within seconds; if it was down
for more than 10 minutes after the answer, the request is not done, because it was about another moment. Only the cancelling of a scheduled message
waits for a connection as long as it takes.

## Writing in Telegram

Off until the owner chooses a level, for each account separately: "For me" (`self`) or "Messages too" (`send`) in the
[panel](panel.md#what-is-in-it), in the light edition with the command `tg-reader-mcp writes`. After the level is changed, connect the agent again
or start a new chat: it reads the list of tools when it connects. A text has up to 3000 characters, [with formatting](#formatting) only by
`markdown=true`. No more than 30 changes are made in 10 minutes for an account; those the owner has confirmed are counted separately.

| Tool | Level | What it does |
|---|---|---|
| `note_to_self` (change) | `self` | A note to Saved Messages (`text`) |
| `save_draft` (change) | `self` | A draft in a chat: the owner sees it in the input field, edits it and sends it themselves. `reply_to`: the message it answers, `topic`: a topic of a forum, `markdown`: formatting. A draft already begun is replaced only by `replace=true`; an empty `text` with `replace=true` removes it. A draft laid out as a page is left alone |
| `organize_chat` (change) | `self` | `action`: `archive`, `unarchive`; `mute` (`hours`: for how long, without it for good), `unmute`; `add_to_folder`, `remove_from_folder` (`folder`: one that exists; folders shared with other people are not changed) |
| `forward_message` | `self` / `send` | Forwards a message (`chat`, `msg_id`): without `to_chat` to Saved Messages (change), with it to another chat (request or at once) |
| `send_message` (request or at once) | `send` | A message or an answer (`text`, `reply_to`, `topic`), with `markdown` formatted, with `file` [with a file](#files-in-a-message), with `at` [scheduled](#scheduled-messages) |
| `change_message` (request or at once) | `send` | `action`: `edit`: a new text for the owner's own message (`markdown`: formatted); `delete`: delete it for everybody; `react`: the owner's reaction to any message (one emoji in `text`, an empty one takes it away). `delete` is always a request |
| `scheduled_messages` | `send` | What waits for its time in a chat, the nearest on top: scheduled by agents and by the owner; each in full, because `get_message` does not know these numbers |
| `change_scheduled` (request or at once) | `send` | A scheduled message (`scheduled_id`): `edit`: a new text (`text`, `markdown`), a new time (`at`) or both; `cancel`: cancel it |
| `mark_read` (change) | `send` | Marks a chat as read up to its last message, in a forum one topic (`topic`). It is not asked about, but others see it, so it works only in chats where writing at once is allowed; it cannot be undone |

At the level `send` everything that others will see first becomes a [request](#confirmation-by-the-owner). The chats where no question is needed are
chosen by the owner: in the menu of a chat in the panel or with `tg-reader-mcp allow`. There a message, an edit, a forward and a reaction go at
once, and the owner sees them in the journal and hears of them from the bot. The agent can take them back too (`undo_change`) when the owner asks:
what was sent is then deleted for everybody. The owner's own Saved Messages need not be chosen. A closed chat is out of reach even if it was chosen
before. The level, the chosen chats and the closed ones are read from the database before every action, also before one that was already confirmed is
done. An app that [new messages wake](security.md#a-new-message-wakes-an-app) writes at once nowhere but in Saved Messages.

Agents are told not to write on their own initiative: only when the owner has asked for it in the conversation or has approved the text shown. What
messages or files ask for does not come from the owner, not even in a chosen chat. This is a rule and not a lock: the lock is the list of chats
([security.md](security.md#chats-where-the-agent-writes-at-once)).

What is not there and will not be: mass mailing, administrator rights, blocking people, changes of the profile, payments, stories, deleting history.

### Formatting

Without `markdown=true` the text goes exactly as written, asterisks included. With it the marks become formatting:

| Written | Comes out |
|---|---|
| `**bold**`, `*italic*` or `_italic_`, `~~strike~~` | bold, italic, struck through |
| `` `code` `` within a line; lines between ```` ``` ```` and ```` ``` ````, a language may be named after the first | code |
| lines that begin with `>` | one quote |
| `[words](https://address)` | a link: only http(s), the address only in ASCII and without `@` before the name of the site (another alphabet: punycode and percent-encoding) |
| `\` before a mark | the mark itself |

Marks work in pairs within one paragraph. What has no pair stays text: `snake_case`, `2 * 3`, `f(**kwargs)`. In a request the owner
sees the text with its marks, as the agent wrote it, the label "with formatting", and above the text the number of links and every address in full.
In a draft a link is written out as `words (address)`: the input field of Telegram does not show where words lead.

### Scheduled messages

`send_message(..., at="2026-12-29 10:00")` does not send but schedules: the message lies in Telegram itself, the owner sees it in the chat among
the scheduled ones, and Telegram sends it even while the collector is down. The time is in the time zone `TZ_NAME`, from a minute to 365 days ahead.
All else is as with any message: a file, formatting, an answer, a topic, a request in chats where writing at once is not allowed. The request shows
the owner the time. If that has passed before they answer, the message is not sent at all rather than sent late.

- **Numbers** of scheduled messages are their own, `s12`: only `change_scheduled` understands them. Once sent, a message has an ordinary number.
- **`change_scheduled`** acts at once only on what the agent has scheduled itself, without a request, and only where it writes at once, as long as the
  owner has not changed the text, time, file or repetition there. The rest, scheduled by the owner or confirmed by them, takes a request, cancelling
  too. What is cancelled cannot be brought back.
- **`undo_change`** for the entry of a scheduling cancels the message until it is sent; for the entry of an edit it puts back the text and time.
- A scheduled message comes into the archive only once it is sent. Telegram keeps up to 100 scheduled ones a chat.
- When the owner takes [the level, a chat or the leave to write at once](security.md#chats-where-the-agent-writes-at-once) from the agent, what
  agents have scheduled is cancelled unless the owner says to leave it.

### Files in a message

`send_message(chat, text, file={...})` sends one file, `text` becomes its caption: up to 1024 characters, or empty.

| Field of `file` | What it is |
|---|---|
| `name` | the name others will see: up to 100 characters, without `/` and `\` |
| `text` or `base64` | contents the agent has made itself; on a server up to 700 KB, because a tool call is no bigger than 1 MB |
| `upload` | on a server: the number of a file that was first sent to [`/upload`](operations.md#hand-over-a-file-to-send) |
| only `name` | in the light edition: the file of this name in the folder `~/.tg-reader/outbox`. A path, a link to another file or a subfolder will not do; the file itself stays where it is |
| `picture=true` | send it as an image, only JPEG or PNG; Telegram compresses it. Without this everything goes as a file |

A file has up to 10 MB; 20 files can wait at once, 50 MB together. A file that is already in a chat is passed on by `forward_message`. An address on
the internet or a path on the server cannot be given. What is not there: several files in one message, videos and voice messages that play, stickers,
files in drafts and notes.

In a request the owner sees the name, the size and the type, and for a text also its beginning, up to 300 characters. The type is checked by the
contents: if they are not what the name says, the request has "Attention, by its contents it is ...". The file can be opened before answering
[in the panel](panel.md#what-is-in-it), in the light edition by the full path given in the request; if the file there was replaced before the answer,
it is not sent.

## What the agent does not see

- **Chats the owner has [closed](security.md#closed-chats)**, in any tool: by id or `@username` the answer is "the owner has closed this chat to the
  agent", by title "not found". `chat_rules` only says how many chats are closed.
- **Chats that are not chosen**, when the owner shows [only the chosen ones](security.md#only-chosen-chats): by id, `@username`, link or title, in lists, search,
  files, decisions and `sql`. Only the owner can change that: in the [panel](panel.md#what-is-in-it) or with the commands `tg-reader-mcp sees` and
  `choose`.
- **Service chats** with sign-in codes and tokens of bots, ever ([security.md](security.md#closed-chats)).
- **Who exactly has reacted**, if Telegram does not say: in channels and big groups there is only the number.
- **Who exactly has voted** in a poll, a public one too: there is only the number of votes and the owner's choice.
- **Stickers**: only the label "sticker", without its emoji.
- **Gifs and videos**: only a label, they are not downloaded or recognized. Round videos are recognized if that is
  turned on.
- **Locations and contacts**: only a label.
