# Recognition of voice messages and photos

[Українською](uk/recognition.md)

The service `recognizer` (`reader/recognizer.py`) turns voice messages, round videos and photos of saved chats into text. The text goes to
`messages.recognized`: `search_saved` finds it, `read_saved` and `get_message` show it ("recognized: ..."), and for `sql` it is in
`v_messages.recognized`.

**It is off** until the owner adds a key and turns recognition on in the panel. In the light edition it is turned on in a terminal and covers voice
messages and round videos only: see [below](#the-light-edition).

## What leaves the server

| What | Sent to | What is sent |
|---|---|---|
| Voice messages, round videos | ElevenLabs, OpenAI or Groq (your choice) | The audio / video file |
| Photos | Anthropic (Claude) | The image and an instruction: write down the text in the photo and say in one sentence what it is; do not recognize or describe people |

The addresses of the services are fixed in the code: a setting chooses the service but cannot send the key to another server. The database role
`recognizer_app` does not see the text of messages, their authors or the titles of chats, only media, folders, the ids of closed chats and where
to write the result. Nothing is sent from a chat closed to the agent. The mode "Only chosen" does not limit recognition: messages in chats the agent
does not see are recognized too.

Besides recognition, two more services send contents of chats out of the server on their own. `digest`, off by default, gives the texts of messages
to Claude. `notifier` writes to the owner through the Telegram bot: excerpts of urgent messages (up to 300 characters), the agent's requests with
their full text, and what the agent has changed. `courier` tells [connected apps](operations.md#a-new-message-wakes-an-app) in which chat and when
a message has appeared, without its text.

## Settings in the panel

What a setting is at first is in parentheses.

**Voice messages:** on or off (off); the model (ElevenLabs Scribe v3); round videos too (yes); the language (detected; it can be set to Ukrainian or
Russian); in which chats (all the saved ones; it can be only the work folders); the limit of hours a month (4; from 1 to 200); old voice messages too
(no): files the server has already removed are downloaded from Telegram again. The work folders are chosen in the setting "Work folders"; if none is
chosen, all the saved folders count as work folders.

**Photos:** on or off (off); the model (Claude Haiku 5.5); in which chats (only the work folders); the limit of dollars a month (2; from 1 to 100);
old photos too (no).

Prices in the panel (from the services' price lists on 18.12.2026):

| Model | Price |
|---|---|
| Groq Whisper large v3 turbo | $0.04 an hour of audio |
| Groq Whisper large v3 | $0.111 an hour |
| ElevenLabs Scribe v2 / v3 | $0.20 an hour |
| OpenAI gpt-transcribe | $0.27 an hour |
| Claude Haiku 5.5 | $0.10 / $0.50 a million tokens (in / out) |
| Claude Sonnet 5.5 | $2 / $10 a million tokens |
| Claude Opus 5.5 | $4 / $20 a million tokens |

Spending is counted in `recognition_usage` (by month and model); once the limit is used up, the queue waits for the next month. Groq bills at
least 10 seconds a recording. The length of a recording is taken from the file, but it is never taken to be longer than the size of the file allows,
so a forged length does not use up the limit. A model's refusal to describe a photo costs money too: it is counted, and the photo is not sent again.

An OpenAI or ElevenLabs key needs only the permission for speech to text: it works without access to the list of models too.

## How it works

- The queue takes the newest first, within the month's limit.
- A key that the service has refused, or that has run out of money, stops only its own queue. The panel shows the reason next to the
  key; the service is tried again every 30 min, or at once after the key, the model or the language is changed. A file the service
  has rejected is tried again no sooner than an hour later.
- When the service does not answer or rejects every file, the queue stops and tries one file no more than once in 30 min, a different
  one each time. Such failures do not count towards the three tries each file has. If there are no new files and old ones are turned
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
| `tg-reader-mcp voice elevenlabs`, `openai`, `groq` | this service does it, with your key; `--hours 10` sets the limit of hours a month (1-200, 4 by default) |
| `tg-reader-mcp voice off` | turns it off and erases the key; what has already become text stays |

Only a person at a terminal can turn it on: the command says where the audio will go and what it costs, and waits for "y". It covers voice messages
and round videos from all saved chats that are not closed to the agent: new ones and those whose files are still kept (`RETENTION_DAYS`, 90 days).
If you turn it on again, with the same service or another, the ones that have failed so far are tried once more.

**Telegram.** The program tells Telegram only which message it is: Telegram has the audio anyway. By its privacy policy, Telegram may pass
it to Google for transcription. With Telegram Premium there is no extra charge; without it you get a few short voice messages a week. When those
are used up or Telegram asks to wait, the queue stops until the time Telegram has named. To try sooner, run `voice telegram` again: the queue then
tries within half an hour. This has not been tried on the real Telegram yet ([roadmap.md](roadmap.md#what-the-agent-can-do)).

**Your own key.** The models are ElevenLabs Scribe v3, OpenAI gpt-transcribe and Groq Whisper large v3, with the prices in the table above. Type
the key when the command asks for it, not in the command line itself: it is not shown on the screen. The key is checked before it is saved, and a
refused one is not saved; if there is no connection, the program checks it later, while it runs. The key is stored unencrypted in
`~/.tg-reader/reader.db`. The old key is erased from the disk at once or, if something is reading the database at that moment, when the AI clients and
`serve` are closed: the command says so.

The agent sees the state and what was spent in `service_status` but cannot turn it on, choose the service or change the limit.

## Limits

- Recognized text comes from a model: names, numbers and terms may be wrong. The agent knows this from its instructions.
- Ordinary videos, GIFs, stickers, and photos and audio sent as files are not recognized.

## Test

```bash
DATABASE_URL=postgresql://reader:pw@localhost:5432/reader PYTHONPATH=. python tests/recognize.py
```

Local stand-ins replace the services: nothing is sent out. This test also checks `indexer`, with a database that has to be empty at the start.
