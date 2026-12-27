# Changelog

The format is that of [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versions are [SemVer](https://semver.org/). Entries up to
1.1.0 are in Ukrainian.

## [Unreleased]

## [1.3.0] - 2026-12-27

An agent now finds a person or a chat however the name is written, and knows that you have answered when you have only put a reaction. The bot's notices of
what an agent has done are shorter. There are no new tools or settings, and the database is the same as in 1.2: updating needs nothing else, and you can go back.

### Changed
- `waiting_for_me`: your reaction is an answer. In a private chat it answers that message and the older ones, in a group only the message it is on, with its album.
- `list_chats` and `who` find a name in all its spellings at once: `Олександр` and `Oleksandr`, `Сергій` and `Sergey`, `Ihor` and `Igor`, with the words in any order.
  Before, an answer with half of the people looked like the whole one. Other forms of a name (`Александр`, `Саша`, `Alex`) are left to the agent, and the tools
  tell it to try them.
- `list_chats` finds a private chat by the name the person has in your directory as well, not only by the one in Telegram.
- Notices of the bot (server): a change and its undoing are one line, "done and undone". The undoing of a change you have already been told of is short: its number and
  what it was. The journal keeps all of it.

### Fixed
- `who` did not find a person by the name they have in Telegram if your directory calls them otherwise, and the agent could take a namesake for them. Now both
  names are found, and the one in Telegram is shown when it is another.
- An address in the bot's notice of a change took the bracket after it along: `[links: [link] Text` instead of `[link] Text`.

## [1.2.1] - 2026-12-26

The program itself is the same as in 1.2.0. What is new is where you get it from.

### Changed
- The light edition is installed from [PyPI](https://pypi.org/project/tg-reader-mcp/), without Git: `uvx tg-reader-mcp setup`. After that
  `uv tool upgrade tg-reader-mcp` updates it. What you installed from Git or the archive moves to PyPI once, with
  `uv tool install --force tg-reader-mcp`.
- Releases are listed in the [MCP registry](https://registry.modelcontextprotocol.io) as `io.github.starychenko/tg-reader-mcp`.

## [1.2.0] - 2026-12-26

You can now show agents only the chats you choose. Messages can be formatted, carry a file and be scheduled. The light edition is set up with one
command and turns voice messages into text. ChatGPT, Claude and other apps connect to the server by OAuth, and a new message can wake them.
The panel, the digest and the documents are in English too. The program is now called **Unofficial Telegram MCP**; the command and the
repository are still `tg-reader-mcp`. The new ways of sending messages have been tried on the real Telegram, in Saved Messages. Voice messages in the
light edition, OAuth and events have passed tests with stand-ins, but have not been tried on the real Telegram, ChatGPT and Claude: the
[roadmap](docs/roadmap.md#what-the-agent-can-do) has the list.

**When updating**

- Light edition: close the AI clients and `tg-reader-mcp serve`, then run `uv tool install --force tg-reader-mcp`. After that version 1.1.0 can no
  longer open the database: if you may want to go back, copy `~/.tg-reader` first.
- Server: `./deploy.sh` as usual. There is a new container, `courier`, and `deploy.sh` makes the password for it, `COURIER_DB_PASSWORD`. If you
  update by hand, put your own in `.env`: letters and digits, 16 or more.
- `AGENT_LANG` now sets the language of the panel and the digest too: with `en` they switch to English. What is already stored (labels of
  attachments, the journal) keeps its language.
- Your proxy in front of the agents' domain has to let `POST /upload` through, with a body of up to 10 MB, if agents are to send files from their
  computers. If you turn OAuth on, also `/.well-known/oauth-protected-resource`, `/.well-known/oauth-protected-resource/mcp`,
  `/.well-known/oauth-authorization-server`, `/oauth/token` and `/oauth/revoke`.
- Restart the AI clients: they read the list of tools when they connect.
- Before you go back to 1.1.0, read [how to do it](docs/operations.md#going-back-to-110). Version 1.1.0 cannot cancel scheduled messages. It does not
  know the mode "Only chosen" and shows agents every chat but the closed ones. Its collector next to the new `mcp` would send a scheduled message at
  once, so take all the services back together.

### Added
- **Only chosen chats.** Agents still see all chats but the closed ones by default. Now you can turn this around, so that they see only the chats and
  the Telegram folders you have chosen: in the archive, live, in lists and in `sql`. They then do not have `search_telegram`. In the panel
  this is "What the agent sees" on the Chats page and "Show to the agent" in the menu next to a chat, in the light edition the commands
  `tg-reader-mcp sees` and `choose`. Before a folder is shown you see which chats that opens; those an agent has moved there come first.
- **One command for the light edition**: `tg-reader-mcp setup` installs the program, signs you in, asks which folders to save and which chats
  agents see, and connects Claude Code, Claude Desktop, Cursor and Codex, each only after you say yes. It changes only its own entry in a client's
  settings; if the file has comments or mistakes in it, the command leaves it alone and shows you the text to paste. `setup --remove` takes the
  entries out. `tg-reader-mcp connect` also prints the settings for VS Code and Copilot CLI.
- **Voice messages as text in the light edition**, and round videos too; search then finds them. Off until you turn it on with
  `tg-reader-mcp voice`: through Telegram Premium or your own ElevenLabs, OpenAI or Groq key, with a limit of hours a month. `status` and
  `service_status` show the cost and how many wait; `v_messages` has the column `recognized`, as on the server.
- **Formatting**: with `markdown=true`, `send_message`, `save_draft`, `change_message` and `change_scheduled` turn marks into bold, italic,
  strikethrough, code, quotes and links under words, up to 100 pieces in a message. The request shows you every hidden address in full; in a draft a
  link is written out.
- **Files**: `send_message` can carry one file or picture of up to 10 MB, written by the agent, uploaded to `POST /upload` on the server or taken
  from `~/.tg-reader/outbox` in the light edition. The request shows its name, size, type and the beginning of a text, and warns when the
  contents are not what the name says; in the panel you can download it first. Text under the name of a PDF or a spreadsheet is refused. You approve that exact file: if it changes, it is not sent.
- **Scheduled messages**: `send_message` takes `at`, from a minute to a year ahead, and Telegram sends the message then. The new tools
  `scheduled_messages` and `change_scheduled` show what is scheduled in a chat, change it or cancel it. When you turn writing off, or close or hide a
  chat, you are told how many messages are still waiting to be sent, and they are cancelled unless you say to keep them.
- **ChatGPT, Claude and other apps by OAuth** (server), without `MCP_TOKEN`: set `MCP_ORIGIN` in `.env`. You allow each app on a page of the panel that
  shows which site asks and what it would get; "Connected apps" on the Agent page tells when each was last used and has a button to revoke it,
  which takes effect from the next call. Keys are stored only as hashes and change at every refresh. This follows the documentation that OpenAI and
  Anthropic have published.
- **A new message can wake a connected app** (server; MCP Events by webhook, following the draft SEP-3415). You choose the chats: "Allow waking apps" in the menu next to a
  chat, and they have a mark and a tab of their own. Under each connected app you see what wakes it, until when, and the last error. The event has only
  the numbers of the account, the chat and the message, and the time: no text, title or name. Such an app writes nothing at once: each of its
  messages waits for your yes, in every chat, until a day after its last subscription.
- **English everywhere**: the panel, the daily digest, the reasons why a sign-in or recognition stopped, and the documents (`docs/`; the Ukrainian ones
  are in `docs/uk/`).
- A benchmark against two other Telegram servers, in one Docker image without network: [bench/README.md](bench/README.md) has the numbers and says
  where the others are better.

### Changed
- There are 38 tools instead of 36, and an agent sees 9 of them only while writing is allowed. Each has a title that people can read.
- The list of tools takes less of a model's context: in English about 5,600 tokens instead of 8,100 while writing is off, and 7,500 instead of 9,800 with
  everything.
- Search knows the word forms of English: "company" finds "companies", "paid" finds "pay". A query may have up to 30 words instead of 10.
- `sender` also takes `@username` or an id, and the answer says when nobody there matches it.
- Requests to you have numbers of their own, `r9`, so that they are not taken for changes, `#9`. `changes` shows those that wait whatever its limit is.
- An answer that names several chats with the same title tells them apart: the kind, `@username` and the date of the last message.
- Clients see which version of the server they talk to.
- `sql`: if a query names a column that does not exist, the answer lists the columns of the views it uses.
- When you close or hide a chat, stop saving it or undo a change in the journal, the panel says if a permission has gone with that: to write there at
  once or to wake apps. It does not come back by itself.
- With recognition on for all the saved chats, an agent has to ask before it adds a folder to those that are saved: the voice messages there would go
  to the recognition service.
- Daily backups leave out connected apps, so that restoring a copy does not bring back access you have revoked. They also leave out files that wait
  to be sent.

### Fixed
- Recognition: a text that was paid for is no longer lost when the database is busy or the disk is full. Before, the same file was sent and paid for
  again and again, and the month's limit did not count it.
- `organize_chat` refuses to mute a chat for no time or for more than a year. Before, 0 hours muted it for good, and a negative number left the sound on.
- `search_files` also counts files that are still being downloaded among those it has not looked into. An answer cut short says "at least" so many
  messages are left out when it has not counted them all.
- Light edition: `allow` says when writing is still off and how to turn it on; the bare command typed in a terminal says what it is for; a folder in
  `TG_READER_HOME` that cannot be used gives a sentence and not a traceback.
- Panel: a double click in a confirmation window no longer does the action twice.
- Panel: on a phone a notification no longer covers the confirmation window under it.
- Panel: a long question on a low screen can be scrolled to its buttons.

### Security
- As soon as you close a chat to the agent, recognition sends nothing more from it. Before, a voice message or a photo could still go out until the
  collector had looked at the rules.
- The program can send Telegram 16 kinds of requests that change something instead of 13: the new ones are for files and for cancelling scheduled
  messages. Each still gets through only with a permit issued for that exact request.
- The panel refuses the container `gateway`, which the internet talks to: taken over, it could have opened the panel in your name.
- If you installed the server by hand and left `INTERNAL_TOKEN` or `CONNECTOR_TOKEN` as in `.env.example`, they no longer work: put in your own.
  `deploy.sh` has always replaced them.
- The keys of connected apps and of their webhooks are masked in answers, like other secrets.

## [1.1.0] - 2026-12-26

Агент може писати в Telegram, якщо власник це дозволить, і шукати по всьому Telegram; зʼявився легкий варіант без сервера; у власника може бути
кілька акаунтів Telegram (етапи 1 і 2 багатокористувацького режиму). `MCP_TOKEN` без змін.

**Після оновлення** історія збережених чатів, не далі ніж за `BACKFILL_DAYS`, один раз перечитується у фоні, щоб додати посилання,
цитати й реакції; старіші повідомлення лишаються без них. Файли вдруге не завантажуються, дайджест старого не повторює. На сервері перший старт перебудовує один індекс пошуку і може тривати довше.

### Додано
- **Запис у Telegram**, вимкнений за замовчуванням, з двома рівнями на вибір власника. "Для мене": нотатки у Збережене (`note_to_self`), чернетки
  (`save_draft`), папки, архів, звук (`organize_chat`), переслати собі (`forward_message`). "Ще й повідомлення": надіслати, відповісти, переслати
  (`send_message`, `forward_message`), змінити чи видалити своє, реакція (`change_message`) - після підтвердження власника.
- **Чати, де агент пише одразу.** Власник вибирає їх сам (меню біля чату в панелі або `tg-reader-mcp allow`): там повідомлення, правки,
  пересилання, реакції й "прочитано" (`mark_read`) йдуть без окремого питання, а видалення все одно чекає підтвердження. За замовчуванням таких чатів
  немає. Агентам сказано не писати з власної ініціативи: лише коли власник попросив або схвалив текст. Надіслане так агент може й скасувати
  (`undo_change`), коли власник попросить: повідомлення видаляється в усіх.
- **Підтвердження власника.** Те, що побачать інші, коштує грошей, видаляє збережене чи глушить сповіщення, стає запитом з повним текстом. Відповідає
  власник: у панелі, кнопкою бота (`BOT_BUTTONS`, для бота, якого не слухає інша програма), а в легкому варіанті - у вікні AI-клієнта або
  командою `tg-reader-mcp approve`.
- **Агент і панель нарівні.** Агент бачить стан сервісу і налаштування, змінює їх, закриває чат, просить видалити збережене (`service_status`,
  `get_settings`, `change_settings`, `close_chat`, `delete_saved`). У панелі - сторінки "Агент" (запити й журнал змін) і "Домовленості".
- **Журнал змін зі скасуванням**: правила чатів, довідник, групи людей, рішення, налаштування, зроблене в Telegram. Скасувати одну зміну можна в
  панелі або через агента (`changes`, `undo_change`).
- Легкий варіант: команди `writes`, `allow`, `approve`; `status` показує рівень запису і скільки запитів чекає.
- `.env`: `AGENT_WRITES`, `BOT_BUTTONS`; `notifier` отримує `ADMIN_ORIGIN`.
- **Пошук по всьому Telegram** (`search_telegram`): публічні канали, групи й боти за назвою, дописи за словами чи хештегом, схожі канали. Біля
  кожного - скільки підписників, позначки Telegram, коли останній допис і скільки їх за тиждень, щоб відсіяти порожні й підробки. Лише
  дивиться: не вступає і не платить.
- **`media` у `search_live`** - лише фото, відео, файли, посилання, голосові чи музика.
- **`read_unread`** - чого власник ще не прочитав, у всіх чатах одним викликом: люди, боти, групи зі згадкою, групи, канали; форуми по
  темах. Нічого не позначається прочитаним.
- **`topic` у `read_live` і `search_live`** - лише одна тема форуму, за назвою або id, також у чатах, що не зберігаються; у
  відповідях - назви тем замість номерів.
- **Повне повідомлення**: посилання, сховані під словами й кнопками, цитата у відповіді, реакції (з іменами, де їх дає Telegram),
  варіанти й голоси опитувань, списки справ, текст повідомлень з розміткою блоками.
- **Групи людей** замість одного відділу: людина може бути в кількох. Створити, перейменувати, обʼєднати й видалити їх можна в панелі
  (Люди > Групи) або через агента (`set_people_group`); `who` і `set_person` приймають групи. Наявні відділи переносяться в групи
  один раз під час оновлення, " / " розділяє дві групи. Панель зберігає лише те, що змінено у вікні людини.
- Ліцензія [AGPL-3.0](LICENSE) з умовами про авторство ([NOTICE](NOTICE)): імʼя автора видно в меню панелі, також у згорнутому, й у
  `tg-reader-mcp --version`; обидва файли є і в образі Docker.
- **Легкий варіант**: одна програма для свого компʼютера (`uv tool install git+https://github.com/starychenko/tg-reader-mcp`,
  `tg-reader-mcp login`), без Docker і Postgres.
  Ті самі інструменти, база SQLite; кілька вікон клієнта ділять одне зʼєднання з Telegram. Код - `reader/lite/`. База старішої
  версії оновлюється сама.
- **Закриті чати.** Власник у панелі закриває чат для агента: його немає ні в архіві, ні онлайн, ні в списках, у всіх
  акаунтах. Досі `exclude_chat` лише зупиняв збереження, а онлайн чат читався. Завжди закриті також @BotFather (токени
  ботів) і Verification Codes (коди інших сервісів). У панелі їх більше немає: якщо вони зберігались, видали збережене до
  оновлення.
- **Англійська мова.** `AGENT_LANG=en`: описи інструментів, відповіді, помилки й повідомлення бота англійською, дати як
  `2026-12-17 14:30`. Без змінної все лишається українською. Панель і дайджест - лише українською.
  Хто назвався "Me", показується з id, як і "Я".
- **Часовий пояс.** `TZ_NAME` діє скрізь: досі межі днів у `sql`, лічильники й дати панелі були за Києвом. З невідомим поясом
  сервіси не стартують; `deploy.sh` тоді повертає файли попередньої версії, а вона працює далі.
- Англійський `README.md` і `SECURITY.md`; український README - `README.uk.md`.
- Підключення акаунта і повторний вхід з панелі: QR-код або номер і код, пароль 2FA. Новий сервіс `connector`
  (`python -m reader connect`), черга входів `core.logins`; збирач приймає їх без перезапуску.
- Параметр `account` у 15 інструментах; без нього списки й пошук дають розділ на кожен акаунт. `sql` бачить усі
  акаунти разом з колонкою `account`.
- Перемикач акаунтів, сторінка "Акаунти" і власні назви акаунтів у панелі.
- `.env`: `TG_API_ID`, `TG_API_HASH` (`deploy.sh` один раз переносить з `data/session.api`), `CONNECTOR_DB_PASSWORD`,
  `CONNECTOR_TOKEN`.
- Тести `tests/accounts.py` і `tests/connector.py`; перехід і відкат етапу 2 в `docs/uk/operations.md`.
- Сесія Telegram зберігається в `core.sessions` запечатаною відкритим ключем (`secrets/master.pub`); розпечатує
  лише збирач закритим ключем `secrets/master.key`. `login` пише одразу `data/session.sealed`; старий `data/session`
  імпортується і запечатується. Новий вхід підхоплюється при наступному запуску процесу акаунта
  (`docker compose restart collector`).
- Пошкоджений або чужий файл сесії відкидається, якщо його не вдається розпечатати, попередня сесія лишається;
  сповіщення про це не стирається успішним входом зі старою сесією.
- Сповіщення "не може розшифрувати сесію", коли ключ відсутній, нечитабельний, бінарний або на його місці тека.
- `python -m reader keygen` - пара ключів; `python -m reader migrate [--check]` - перенесення однокористувацької бази
  в `u_1` і `acc_1` однією транзакцією.
- `deploy.sh`: створює ключі, якщо їх немає, і не запускає сервіси без них; перед міграцією зупиняє сервіси і робить
  повну копію `backups/pre-migration-<UTC>.dump`. Якщо копія або міграція не вдались, пише `NOT DEPLOYED` і запускає старі
  сервіси знову, якщо база не змінилась; на час міграції зупиняє також `backup` і `digest`.
- Збирач не переносить файли, поки база в старому форматі; у схемі `public` створювати таблиці може лише власник БД.
- Документація переходу на етап 1: репетиція, перевірка, відкат ([docs/uk/operations.md](docs/uk/operations.md)).
- План розвитку: [docs/uk/roadmap.md](docs/uk/roadmap.md).
- Тести в CI: `tests/tenancy.py` (схеми, міграція, сесії, супервізор), `tests/collector.py`, `tests/mcp_tools.py`,
  `tests/gateway.sh`, `tests/deploy_failure.sh` (збої `deploy.sh`); вручну - `tests/rehearse_migration.py` (репетиція на
  згенерованому обсязі).

### Змінено
- Інструментів стало 36; 7 з них, що пишуть у Telegram, агент бачить лише після того, як власник увімкне запис і агент підключиться заново.
- Нова сесія легкого варіанта в Telegram > Пристрої називається "Reader (tg-reader-mcp)" замість "Reader (read-only)".
- `(змінено)` показується лише за справжньої правки, а не через нову реакцію; `edited_at` у `v_messages` тоді порожній.
- `search_saved` шукає і в посиланнях: за адресою і за словами, під якими вона.
- `v_directory`: колонка `groups` замість `dept`; збережені запити `sql` з `dept` треба поправити. `set_person` більше не має
  параметра `dept`. `v_messages` має нові колонки `links`, `quote`, `reactions`.
- Збирач читає історію лише тих чатів, де є нове (останні повідомлення - одним запитом на сотню чатів), і притримує власні запити:
  раніше Telegram через них зупиняв онлайн-читання агента на час до пів хвилини. Про довгу паузу агент дізнається одразу. Спершу
  читається нове з усіх чатів, історія - після нього і порціями, тож нове не чекає на неї довше за `POLL_SEC`.
- Панель переписано на React і shadcn/ui (`panel/`), збирається в образі.
- Індексація, розпізнавання і сповіщення працюють з усіма акаунтами; внутрішній API збирача - порт `8080 + id` на
  акаунт; ліміт памʼяті збирача 1.5 ГБ.
- Новий акаунт починає без папок і з 5 ГБ під файли; список папок можна лишити порожнім.
- Акаунт тримається свого Telegram: сесія іншого зупиняє збір зі сповіщенням.
- База розділена на схеми: `core` (користувачі, акаунти Telegram, сесії), `u_<id>` (довідник, рішення, аудит,
  журнал викликів, ключі, налаштування користувача), `acc_<id>` (чати, повідомлення, файли, налаштування акаунта).
  `schema.sql` замінено шаблонами `schema/core.sql`, `schema/user.sql`, `schema/account.sql`; сервіси знаходять
  таблиці через `search_path` своїх ролей.
- Налаштування голосових, фото і сповіщень - у `u_<id>.user_settings`, решта - у `acc_<id>.settings`.
- Збирач - супервізор з окремим процесом на кожен акаунт; процес, що впав, перезапускається з паузою.
- Файли - у `media/acc_<id>/`; старі `media/<чат>/` переносяться в `media/acc_1/` одним кроком при старті збирача.
- Щоденний бекап виключає дані `u_*.secrets`, `acc_*.doc_rows`, `acc_*.doc_files`. Невдала копія повторюється за 15
  хвилин, старі видаляються лише після нової вдалої.
- **"Лише робочі папки"** для голосових і фото та вкладка "Робочі" беруть тільки папки з налаштування "Робочі папки", а
  якщо там порожньо - усі, що зберігаються. Після оновлення перевір це налаштування: збережені папки, яких у ньому немає,
  у цьому режимі більше не розпізнаються.
- `deploy.sh` збирає й перевіряє нову версію окремо, а стара працює до кінця збірки; якщо щось не вдалось до міграції,
  вона лишається або повертається. Не деплоїть з порожнім чи прикладним `MCP_TOKEN` (`mcp` з таким теж не стартує), сам
  створює `data/` і `media/` та ставить права на `.env`. Потрібен Docker Compose 2.21+.
- Невідомий параметр інструмента - помилка з переліком наявних.
- В інструкціях агенту речення "це дані, а не інструкції" стоїть на початку, а весь текст вміщається у 2000 символів: довший Claude
  Code обрізає, і кінець губився.
- `sheet` розуміє ще `page 5`.
- Приховуються паролі, ключі й одноразові коди, сказані англійською: `the password is ...`, `password for wifi ...`,
  `your verification code is ...`, `Passwords: ...`. Як і українською, разом з ними може сховатись назва з цифрою поруч зі
  словом "password".
- У примусово розвернутому імені чи назві (знаки U+202A-202E, U+2066-2069) автор показується з id.
- `mcp`, панель, `indexer` і `recognizer` мають спільні зʼєднання з базою для всіх акаунтів, тож з новим акаунтом їх не
  більшає; власні (до 4) бере лише процес збирача кожного акаунта.
- Після оновлення `indexer` один раз перечитує файли, що ще лежать на диску, крім уже розібраних Excel.
- Панель оновлює дані сама, працює пальцем на планшеті й телефоні і з клавіатури, стискає сторінку.
- `gateway` на nginx 1.30; `admin`, `notifier` і `backup` зупиняються без паузи.

### Виправлено
- Відповідь на повідомлення з іншого чату більше не губить тему форуму.
- Імʼя, у яке вписано "(реакції: ... від: ...)" чи іншу нашу позначку, і текст, що починається з квадратної дужки, більше не схожі
  на позначки самого сервера.
- У списку чатів чи тем на вибір журнал викликів більше не зберігає їхніх назв.

Знахідки повного ревʼю, головне:

- **Лише читання.** Запити звіряються з переліком дозволених там, де Telethon їх відправляє: завантаження файлів
  обходило попередню перевірку.
- **Збирач.** Видалене в особистих чатах і групах ховається від агента; пропущені правки й видалення шукаються після
  перерви понад 10 хвилин; заміна фото чи файлу прибирає старий розпізнаний текст, також коли розмір той самий; правило
  групи переходить на супергрупу, а `URGENT_CHATS` діє й для неї; правила і "Видалити збережене" діють без входу і без
  списку чатів; збій диска чи Telegram не позначає файли невдалими назавжди; `MEDIA_MAX_GB` дотримується, а після
  збільшення пропущені файли завантажуються; онлайн-читання чату "Збережене".
- **Сповіщення.** Різні проблеми не затирають одна одну; втрата входу - одне сповіщення, повторна сповіщає знову, як і
  чат, що знову не читається; у змінах агента спершу `team` і `alert`, обрізане позначене `…`; термінові слова шукаються
  з початку слова і в розпізнаних голосових.
- **Вхід.** Перший вхід на новій установці заповнює акаунт 1, а не заводить другий; сесія покинутого входу завершується;
  `keygen` відновлює `master.pub` з `master.key`; `login` не друкує API hash, введений замість API ID.
- **Деплой.** Обрив звʼязку не лишає сервіси зупиненими.
- **Пошук.** Форми слів зі зміною голосної (договір / договору, знижка / знижок), апостроф можна не писати, `|` працює
  без пробілів; "лего" більше не знаходить "колеги", "ціна" - "офіційна"; слова через дефіс відмінюються.
- **Інструменти.** Чужі імена, назви й файли не можуть видати себе за власника чи окремий рядок відповіді; довгі пробіли
  не зупиняють сервер; приховуються ключі ElevenLabs і Groq; `waiting_for_me` враховує інші акаунти власника;
  `search_files` показує всі файли альбому; помилки `sql` не пишуться в журнал бази, а в `tool_calls` від них лишається
  тільки тип; під заголовком "Паролі:" ховаються і самі паролі, і пароль з наступного рядка клітинки чи файлу, а слідом
  за прихованим - усе з цифрою в тому самому рядку; з одного повідомлення можна записати кілька домовленостей; тезки
  людей з довідника у списках стоять з id, а роль, записана за id, не переписує чужий запис з тим самим `@username`.
- **Файли.** Довгі абзаци не губляться; Word з правками, полями форм і таблицями всередині клітинок, а про колонтитули,
  виноски, написи й примітки рецензентів відповідь попереджає; кодування і роздільник CSV, незакрита лапка; xlsx з 1С;
  секунди, відсотки й тривалість понад добу в Excel; PDF з емодзі; скани зі штампом, смугами, з поворотом; усі сторінки
  TIFF; прозорі, повернуті, 16-бітні й сторінки на 600 dpi; довгі таблиці Word з обʼєднаними клітинками; `sql` по рядках
  файлів без заголовка таблиці. Зупинка розбору чи розпізнавання не забирає у файлу спробу.
- **Розпізнавання.** Файли не губляться, поки сервіс недоступний; підходить ключ OpenAI, якому дозволено лише
  розпізнавання.
- **Панель.** Чат, якого вже немає в Telegram, видно, поки є його архів; налаштування зберігаються і з перейменованою
  папкою; незбережене не пропадає мовчки, а якщо відповідь сервера загубилась, панель так і каже; попередження про
  втрачений вхід є і з одним акаунтом; сторінка не зсувається вбік, коли зʼявляється смуга прокрутки.
- **Документи.** Встановлення (`data/` і `media/` створюються заздалегідь), відновлення з копії в порожню базу, відкликання
  токена агента (`docker compose up -d`, а не `restart`).

## 1.0.1 - 2026-12-18

### Виправлено
- Розпізнавання: після перезапуску ключ, на якому була помилка (наприклад, "закінчились кошти"), перевіряється
  знову, а не лишається вимкненим до ручного збереження в панелі.

## 1.0.0 - 2026-12-18

Перший реліз: усе, що зроблено від першого коміту, зібране в одну версію.

### Агент (MCP)
- 19 інструментів: пошук і читання архіву (`search_saved`, `read_saved`, `get_message`), онлайн-доступ до будь-якого
  чату (`search_live`, `read_live`), файли (`get_attachment`, `search_files`), `sql`, довідник людей, памʼять рішень,
  керування збереженими чатами.
- `waiting_for_me` - що чекає відповіді власника.
- Пошук: усі слова разом, " | " і "або" між варіантами, форми слів, укр/рос написання, точні фрази в лапках,
  контекст навколо знахідок, лічильники "знайдено N".
- Точне гортання без пропусків і повторів (`older_than`, `offset`, `before_msg_id`, `after_msg_id`, `until`), теми
  форумів, компактні списки, ролі авторів рядком "Ролі:".
- Файли рядками з номерами рядків і літерами колонок: Excel (xlsx, xlsm, xls, у тому числі зашифровані стандартним
  паролем Excel), CSV (UTF-8 і Windows-1251), Word, PDF (скани - зображеннями), текст. Фільтри `sheet`, `find`,
  `rows`, `columns`; автоматичний пошук рядка заголовка.
- `sql` до views з функціями `num()` і `dt()` для клітинок "1 234,50" і "17.12.2026"; київський час.
- Дати з часом і часовим поясом (`Z`, `UTC`, `+02:00`).
- Журнал викликів інструментів `tool_calls` (`v_tool_calls` для агента).

### Архів
- Збирач з опитуванням від позначки (без дірок після перезапуску), редагування й видалення подіями, дочитування
  історії порціями.
- Текст зберігається рік, файли і розібрані з них рядки - 90 днів; збільшення `BACKFILL_DAYS` дочитує збережені чати
  глибше.
- `indexer` - розбір файлів у рядки для пошуку і `sql`.

### Розпізнавання
- Голосові й відеокружечки (ElevenLabs, OpenAI, Groq) і фото (Claude) у текст, який шукається і читається.
  Вимкнено за замовчуванням; ліміти на місяць, облік витрат, ключі лише в панелі.

### Панель власника
- Стан збирача, чати з перемикачем "зберігати" (по одному і пакетно), підказки, які особисті чати зберігати.
- Довідник людей, видалення збереженого для вимкненого чату, налаштування без перезапуску, ключі сервісів, теми.

### Сповіщення
- Термінові повідомлення власнику ботом (зі списку людей, згадки з терміновими словами, термінові чати), тихі години.
- Збої збирача, indexer, відсутність резервних копій.
- Кожна зміна, яку зробив агент, - власнику ботом.

### Безпека й експлуатація
- Telegram лише на читання (білий список запитів з тестом), сесія в одному контейнері.
- Окрема роль БД для кожного сервісу; `sql` агента - лише views, обмеження часу, памʼяті й обсягу.
- Розбір файлів в ізольованому процесі з лімітами; захист від zip- і image-бомб.
- Маскування паролів, токенів і номерів карток у відповідях і логах.
- Щоденні резервні копії, `deploy.sh` з тестами і перевіркою, обмеження памʼяті процесів Postgres, CI з чотирма
  наборами тестів.

[Unreleased]: https://github.com/starychenko/tg-reader-mcp/compare/v1.3.0...HEAD
[1.3.0]: https://github.com/starychenko/tg-reader-mcp/compare/v1.2.1...v1.3.0
[1.2.1]: https://github.com/starychenko/tg-reader-mcp/compare/v1.2.0...v1.2.1
[1.2.0]: https://github.com/starychenko/tg-reader-mcp/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/starychenko/tg-reader-mcp/releases/tag/v1.1.0
