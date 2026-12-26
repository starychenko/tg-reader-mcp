# Recognition of voice messages and photos

[Українською](uk/recognition.md)

The service `recognizer` (`reader/recognizer.py`) turns voice messages, round videos and photos of saved chats into text. The text goes to
`messages.recognized`: `search_saved` finds it, `read_saved` and `get_message` show it ("recognized: ..."), and for `sql` it is in
`v_messages.recognized`.

**It is off** until the owner adds a key and turns recognition on in the panel. In the light edition it is turned on in a terminal, for voice
messages and round videos only: [below](#the-light-edition).

## What leaves the server

| What | Where to | What is sent |
|---|---|---|
| Voice messages, round videos | ElevenLabs, OpenAI or Groq (your choice) | The audio / video file |
| Photos | Anthropic (Claude) | The image and an instruction: write down the text in the photo and say in one sentence what it is; do not recognize or describe people |

The addresses of the services are fixed in the code: a setting chooses the service but cannot send the key to another server. The database role
`recognizer_app` does not see the text of messages, their authors or the titles of chats, only media, folders, the ids of closed chats and where
to write the result. Nothing is sent from a chat closed to the agent. The mode "Only chosen" does not limit this: chats the agent does not see are
recognized too.

Besides recognition, two more services send contents of chats out of the server on their own. `digest`, off by default, gives the texts of messages
to Claude. `notifier` writes to the owner through the Telegram bot: pieces of urgent messages (up to 300 characters), requests of the agent with
their full text, and what the agent has changed. `courier` tells [connected apps](operations.md#a-new-message-wakes-an-app) in which chat and when
a message has appeared, without its text.

## Settings in the panel

**Voice messages:** turn on; the model (ElevenLabs Scribe v3 until another is chosen); round videos too (yes); the language (detect it, Ukrainian,
Russian); in which chats (all the saved ones or only the work folders); the limit of hours a month (4; from 1 to 200); old voice messages too
(files removed from the server when their time was up are downloaded from Telegram again). The work folders are chosen in the setting "Work
folders"; with none chosen, they are all the folders that are saved.

**Photos:** turn on; the model (Claude Haiku 5.5); in which chats (only the work folders); the limit of dollars a month (2; from 1 to 100); old photos
too.

Prices in the panel (from the price lists of the services on 18.12.2026):

| Model | Price |
|---|---|
| Groq Whisper large v3 turbo | $0.04 an hour of audio |
| Groq Whisper large v3 | $0.111 an hour |
| ElevenLabs Scribe v2 / v3 | $0.20 an hour |
| OpenAI gpt-transcribe | $0.27 an hour |
| Claude Haiku 5.5 | $0.10 / $0.50 a million tokens (in / out) |
| Claude Sonnet 5.5 | $2 / $10 a million tokens |
| Claude Opus 5.5 | $4 / $20 a million tokens |

What is spent is counted in `recognition_usage` (by month and model); once the limit is used up, the queue waits for the next month. Groq bills at
least 10 seconds a recording. The length of a recording is taken from the file, but it is never more than the size of the file allows, so a forged
length does not use up the limit. A model that refuses to describe a photo costs money too: the refusal is counted and not repeated.

For a key of OpenAI or ElevenLabs the permission for speech to text is enough: it works without access to the list of models too.

## How it works

- The queue takes the newest first, within the limit of the month.
- A key that the service has refused, or that has run out of money, stops only its own queue. The panel shows the reason beside the
  key; the service is tried again every 30 min, or at once after the key, the model or the language is changed. A file the service
  did not take less than an hour ago waits for the end of that hour.
- When the service does not answer or rejects every file, the queue stops and tries one file no more than once in 30 min, another
  one each time. Such failures do not count as tries of the file (it has three). If there are no new files and old ones are turned
  on, one old file is downloaded for the test. The same file is tried less and less often: after an hour, two, four, at most once
  a day. After the first good answer the queue works as usual.
- The result for each file is in `recognition` (`done`, `empty`, `error`), so no file is recognized twice. If the message was
  deleted or its file replaced while the service was looking at it, the result is not written (the money is counted), and the new
  file joins the queue.
- Keys are kept in the table `secrets`, do not get into the daily backups, and have to be typed in again after a restore.

## The light edition

The same queue works in the program itself while an AI client or `tg-reader-mcp serve` is open. Photos are not recognized in it.

| Command | What it does |
|---|---|
| `tg-reader-mcp voice` | shows whether it is on, how much was done this month, how many wait and why it has stopped |
| `tg-reader-mcp voice telegram` | Telegram itself does the transcribing |
| `tg-reader-mcp voice elevenlabs`, `openai`, `groq` | this service does it, with your key; `--hours 10` is the limit of hours a month (1-200, 4 at first) |
| `tg-reader-mcp voice off` | turns it off and erases the key; what has already become text stays |

Only a person at a terminal can turn it on: the command says where the sound will go and what it costs, and waits for "y". It takes voice messages
and round videos of all saved chats that are not closed to the agent: new ones and those whose files are still kept (`RETENTION_DAYS`, 90 days).
Turning it on again, with the same service or another, tries once more those that have failed so far.

**Telegram.** The program only tells it which message it is: Telegram has the sound anyway. By its privacy policy, Telegram may pass
it to Google for transcription. With Telegram Premium this costs nothing more, without it there are a few short voice messages a week. When those
are used up or Telegram asks to wait, the queue stands until the time it has named; `voice telegram` once more tries earlier, within half an hour.
It has not been tried on the real Telegram yet ([roadmap.md](roadmap.md#what-the-agent-can-do)).

**Your own key.** The models are ElevenLabs Scribe v3, OpenAI gpt-transcribe and Groq Whisper large v3, with the prices in the table above. The key
is typed when the command asks for it and not in the command line itself: it does not show on the screen. It is checked before it is saved, and one
that is refused is not saved; if there is no connection, the program checks it itself once it works. It lies in `~/.tg-reader/reader.db` in the
open. The old key is erased from the disk at once or, if something is reading the database just then, when the AI clients and `serve` are closed: the
command says so.

The agent sees the state and what was spent in `service_status` but cannot turn it on, choose the service or change the limit.

## Limits

- What is recognized is a text from a model: names, numbers and terms may be wrong. The agent knows this from its instructions.
- Ordinary videos, gifs, stickers, and photos and audio sent as a file are not recognized.

## Test

```bash
DATABASE_URL=postgresql://reader:pw@localhost:5432/reader PYTHONPATH=. python tests/recognize.py
```

The services are replaced by local stand-ins: nothing goes out. This test also checks `indexer`, with a database that has to be empty at the start.
