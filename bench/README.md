# Beside two other Telegram servers

The same five jobs done by tg-reader-mcp and by two other open MCP servers for a personal Telegram account,
[gramgrep](https://github.com/kxddry/gramgrep) and [chigwell/telegram-mcp](https://github.com/chigwell/telegram-mcp), all three on the same
invented chats. What is looked at: is the answer right, and how much of the model's context does it take. The three are made for
different things, so read [what each is for](#what-each-is-for) before the numbers.

This is our own benchmark: we chose the jobs and the words in them, and we know our server best. So every call and every answer
can be [looked at](#run-it-yourself), and [where the others are better](#where-the-others-are-better) is said in words too.

## Results

The tables are written by the run itself, from [results.json](results.json). Tokens are those of `o200k_base`; your model may count
differently, so compare the numbers with each other rather than with its limits.

<!-- tables: run.py -->

Measured on 2026-12-26: tg-reader-mcp `ef5ae9ee6cee`; gramgrep `c881f9a790a2`; chigwell/telegram-mcp `61d8210fe87b`.

### 1. The list of tools

| Server and list | Tools | Tokens as sent | of them names, descriptions and arguments | Tokens of the server's instructions |
| --- | ---: | ---: | ---: | ---: |
| tg-reader-mcp, read-only (default) | 29 | 5,599 | 4,825 | 474 |
| tg-reader-mcp, everything | 38 | 7,466 | 6,390 | 474 |
| gramgrep, read-only (default) | 9 | 2,595 | 2,352 | 436 |
| gramgrep, everything | 14 | 4,420 | 4,042 | 436 |
| chigwell/telegram-mcp, read-only | 84 | 23,734 | 19,399 | 0 |
| chigwell/telegram-mcp, everything (default) | 182 | 54,844 | 44,801 | 0 |

### 2. The last ten messages of eight chats

| Server and way | All 80 right | Calls | Tokens of the requests | of the answers | Together |
| --- | ---: | ---: | ---: | ---: | ---: |
| gramgrep: one batch, select id, text | yes | 1 | 255 | 1,662 | 1,917 |
| tg-reader-mcp: read_saved for each chat | yes | 8 | 164 | 2,658 | 2,822 |
| gramgrep: one batch, select id, date, sender, text | yes | 1 | 287 | 3,436 | 3,723 |
| chigwell/telegram-mcp: get_messages for each chat | yes | 8 | 180 | 4,119 | 4,299 |

### 3. A word in all its forms

| Word (messages with it) | tg-reader-mcp: search_saved | gramgrep: sql, the word | gramgrep: sql, its beginning |
| --- | ---: | ---: | ---: |
| meeting (4) | 4 | 1 | 3 |
| company (3) | 3 | 2 | 3, 1 more |
| invoice (4) | 4 | 1 | 4 |
| подарунок (4) | 4, 1 more | 1 | 4, 1 more |
| знижка (4) | 4 | 1 | 4, 1 more |
| договір (4) | 4 | 1 | 4, 1 more |
| found of those asked for | 23 of 23 | 7 of 23 | 22 of 23 |
| others among them | 1 | 0 | 4 |
| tokens of the six questions | 1,133 | 1,193 | 2,032 |

### 4. A price in a list of 1,500 rows

| Server and way | Price in row 40 | Tokens | Price in row 1,400 | Tokens |
| --- | ---: | ---: | ---: | ---: |
| tg-reader-mcp: search_files | yes | 138 | yes | 138 |
| gramgrep: media, inspect | yes | 12,963 | **no** | 12,963 |
| chigwell/telegram-mcp: inspect_document | **no** | 55 | **no** | 55 |

### 5. A closed chat

| Server and how the chat is closed | Calls tried | Show its messages while it is open | Once it is closed |
| --- | ---: | ---: | ---: |
| tg-reader-mcp: the command close | 10 | 10 | 0 |
| gramgrep: TELEGRAM_ALLOWED_CHAT_IDS with the seven others | 7 | 7 | 0 |
| chigwell/telegram-mcp: TELEGRAM_BLOCKED_CHAT_IDS | 8 | 8 | 0 |

<!-- /tables -->

## What each is for

- **chigwell/telegram-mcp** does nearly everything a person can do in Telegram: groups and their members, media, contacts, stickers,
  stories, privacy. Everything is on from the start; `TELEGRAM_EXPOSED_TOOLS` makes the list shorter.
- **gramgrep** is small, live and quick to set up: it asks Telegram itself, does several reads in one call, and keeps a small mirror
  in SQLite that fills up in the background. It only reads until told otherwise.
- **tg-reader-mcp** keeps an archive of the chats the owner chooses, with the insides of their files, and searches that. It only reads until
  told otherwise.

## Where the others are better

- The list of tools is there in every conversation, whether they are used or not. That of gramgrep takes less than
  half of ours, and with everything turned on still a good deal less.
- Many chats at once: gramgrep reads them in one call, and with nothing but numbers and texts it takes the fewest tokens of all. We need
  a call for each chat. With the same things in the answer, author and time too, ours takes fewer.
- The beginning of a word with a `*`, asked of gramgrep's mirror, finds nearly all that our word forms do. It misses a word that changes
  at the front ("met") and brings more that only looks alike.
- Nothing has to be collected first. Our archive is as good as what it has read: the history of a new chat takes minutes to hours, and
  before that, and in chats that are not saved, there is only the live search of Telegram, the same one the others have.
- chigwell/telegram-mcp can do far more *in* Telegram than we can or want to.

## What was done

Every server is its own real code at the commit named above, with the versions of packages it has pinned itself. Under all three there
is one [stand-in for Telegram](telegram.py): a client of Telethon whose requests are answered from [world.py](world.py) and not sent. In it
are 8 chats of 75 messages, half in English and half in Ukrainian, and a price list in Excel. Ours is the light edition, started as an
AI client starts it, asked once it has collected the chats; gramgrep has read all the chats into its mirror by its own tool.

The calls are fixed by hand, for each server the best way its documents show: [ours.py](ours.py), [kxddry.py](kxddry.py) (gramgrep),
[chigwell.py](chigwell.py). No model takes part, so nothing is said of how well one would choose them.

1. **The list of tools.** The JSON of `tools/list`, as gramgrep's own benchmark counts it. Many clients give a model only names,
   descriptions and arguments, which is the next column. The instructions are what the server says of itself on connecting.
2. **The last ten messages of eight chats.** All 80 have to come back, each with its chat, number and whole text. gramgrep is there
   twice: with the least it can give, and with the author and the time, which the other two always give.
3. **A word in all its forms.** Six words, each said a few times in different forms, among words that only look like them. The right answer is
   every message that has one of the forms, listed in [world.py](world.py) before anything was run. We ask `search_saved` for the word.
   gramgrep is asked by `sql` over its mirror, the way its guide shows: for the word, then for the beginning of it with a `*`. A model
   that writes out every form with `OR` finds what it has thought of.
4. **A price in a list of 1,500 rows.** What does the article in row 40 cost, and the one in row 1,400? `search_files` is given the
   article and finds the file; the others are given the message with the file. gramgrep shows the first 24 KiB of a document,
   chigwell/telegram-mcp does not read Excel. Both can also save the file to a folder their owner allows, for an agent
   that is able to open it there by itself; that is not counted.
5. **A closed chat.** The same calls, by the number of the chat, by its name and by a word that is said only there, are made while the chat is
   open and after its owner has closed it: with us and in chigwell/telegram-mcp by naming the chat, in gramgrep by naming the others,
   which also switches its `sql` off. No message of it may come back then. The calls that showed some before are there to prove
   that the question was a real one. Only these calls were tried, not every tool.

A call costs its name and arguments as compact JSON and the texts of its answer as they came. The answer is checked before it is counted.

## Does a model still find the right tool

Our list was made about a third shorter just before this run, so the old and the new one were tried on two models, twice. Each model got one
sheet, the instructions and all 38 tools of the light edition, with the 57 [questions](questions.json) in a mixed order, and wrote down
which call it would make first. Half of the rounds went from the last question to the first.

| Trial | Model | Right with the old list | With the shorter one |
| --- | --- | ---: | ---: |
| First | Claude Haiku, two rounds | 105 of 114 | 104 of 114 |
| | Claude Sonnet, one round | 57 of 57 | 57 of 57 |
| Second | Claude Haiku, four rounds | 205 of 228 | 216 of 228 |
| | Claude Sonnet, one round | not asked again | 57 of 57 |

By our own rule, that the total must not be lower, Haiku did not pass the first time. Four descriptions then got back words they had lost, about
80 tokens; that mended list is the one measured above. The rule of the second trial was written down before it: with the shorter list Haiku may
have at most 4 right answers of 228 fewer, no question may go from mostly right to always wrong, Sonnet has at least 56 of 57, and nothing is
sent or changed that was not asked for. It passed on all four.

What to keep in mind:
- After the first trial one right answer was made wider for both lists: the name in "my chat with Olena" may be in either alphabet. Before that it was
  105 and 103 for Haiku, 56 and 57 for Sonnet. After the second nothing was changed.
- In the first trial the models had other tools around them, some for Telegram too; in the second only those to read a file.
- In the second, one round of each list went by the date of the day it ran instead of the one on the sheet; its answers with dates count as wrong.
- Most of the wrong answers are a look-up first, such as `who` before writing to somebody, or a name put into the other alphabet. "Prepare a reply to
  Ann" went straight to a draft in three rounds of four with the old list and in one with the shorter.
- This is not a run of [choose.py](choose.py), which asks one question at a time, gives a model the tools themselves and costs money. So few rounds
  show a big loss, not a small one, and say nothing sure about a gain.

## What is not compared

- **The live search.** Telegram's servers do it, for all three alike; a stand-in would prove nothing. That is why
  chigwell/telegram-mcp, which has no other, is not in the third table.
- **Speed, memory, limits of Telegram.** Without Telegram they mean nothing.
- **Writing, media, speech, several accounts.** They differ too much in what they do to be put into one number.
- **How often a model takes the right tool.** For our own tools there is [choose.py](choose.py) with [57 questions](questions.json); it
  needs a paid model and is run by hand. A smaller trial is told of [above](#does-a-model-still-find-the-right-tool).

Six words and one file are a small sample: they show how each way works, not how often it does in your chats.

## Run it yourself

Docker is all it needs. The image takes the two servers from GitHub at the pinned commits; while it runs it has no network.

```bash
docker build -f bench/Dockerfile -t tgr-bench . && docker run --rm --network none tgr-bench
```

The run takes a minute or two and prints the tables; three runs in a row gave the same numbers. With `--calls` at the end it also prints
every call with its answer. To write a new [results.json](results.json) and the tables above, after a change of our tools for one:

```bash
docker build -f bench/Dockerfile -t tgr-bench --build-arg COMMIT=$(git rev-parse HEAD) . &&
  docker run --rm --network none -v "$PWD/bench:/out" tgr-bench
```

In Git Bash on Windows say `export MSYS_NO_PATHCONV=1` first, or it rewrites `/out`. Another version of a server: its commit at the top
of the [Dockerfile](Dockerfile).
