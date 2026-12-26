# Експлуатація

## Встановлення

Потрібно: Linux-сервер з Docker і Docker Compose 2.21+, reverse proxy з TLS (Pangolin, Traefik, Caddy тощо),
API id і hash з [my.telegram.org](https://my.telegram.org) і бот від @BotFather.

1. Склади код у `/opt/stacks/tg-reader` (або будь-куди), `cp .env.example .env && chmod 600 .env` (у файлі всі паролі)
   і заповни: див. [configuration.md](configuration.md). Паролі й токени - кожен свій `openssl rand -hex 24`.
2. Папки: бекапи належать uid 70 (postgres), `data` і `media` - uid 10002 (застосунок). Інакше docker створить їх від
   root, і вхід та збирач не зможуть у них писати:
   ```bash
   mkdir -p backups data media
   chown 70:70 backups && chown 10002:10002 data media && chmod 700 backups data media
   ```
3. Мережа reverse proxy (або своя, тоді `EDGE_NETWORK` у `.env`):
   ```bash
   docker network create --subnet 10.203.14.0/24 tgmcp_edge
   ```
   Без неї `deploy.sh` зупиниться з рядком `network ... declared as external, but could not be found`.
4. Ключі запечатування сесії - до входу і до першого `docker compose up` (інакше docker створить на місці файлів
   ключів порожні каталоги, див. "Типові проблеми"):
   ```bash
   docker compose build
   mkdir -p secrets && chown 10002:10002 secrets && chmod 700 secrets
   docker run --rm --network none -v "$PWD/secrets:/secrets" --entrypoint python local/tg-reader:latest -m reader keygen
   ```
   Скопіюй `secrets/master.key` у безпечне місце офлайн: без нього сесію не розпечатати (див. [security.md](security.md)).
   Другий файл копіювати не треба: якщо є лише `master.key`, та сама команда допише `master.pub` з нього.
5. Вхід у Telegram для першого акаунта. Можна пропустити й увійти з панелі після запуску: "Акаунти" -> "Підключити
   акаунт" або "Увійти знову", обидва заповнюють акаунт 1; до того в журналі збирача буде `not logged in`. API id/hash,
   телефон, код і пароль 2FA вводиш сам; сесія лягає в `data/session.sealed` (запечатана відкритим ключем), збирач
   переносить її в базу перед кожним запуском процесу акаунта:
   ```bash
   docker compose run --rm login
   ```
6. Запуск:
   ```bash
   docker compose up -d
   ```
7. Reverse proxy: домен агента на `gateway:8080` (бажано з IP allowlist), домен панелі на `admin:8080` (адреса `EDGE_ADMIN_IP`) через
   Pangolin або інший проксі, що сам авторизує людину і **перезаписує** заголовок `Remote-Email`.
8. Бот сповіщень: власник натискає в ньому Start.
9. Підключення в Claude: URL `https://<домен>/mcp`, заголовок `Authorization: Bearer <MCP_TOKEN>`.
   Замість цього заголовка ChatGPT, Claude та інші можуть [підключитись через OAuth](#підключити-chatgpt-чи-claude-через-oauth).
10. Довідник людей - у панелі або попроси агента (`set_person`); розпізнавання - у панелі.

Кроки 2 і 4 на наявному сервері робить `deploy.sh`.

### Передати файл для надсилання

Файл, завеликий для виклику інструмента, агент з терміналом спершу передає сам, з ключем `MCP_TOKEN` (ключ [підключеного застосунку](#підключити-chatgpt-чи-claude-через-oauth) тут не діє):

```bash
curl --fail-with-body --data-binary @report.pdf -H "Authorization: Bearer $MCP_TOKEN" https://<домен>/upload
# {"upload": "<номер>", "size": 48213}
```

Номер іде в `send_message`: `file={"name": "report.pdf", "upload": "<номер>"}`. Він діє годину, а коли інших файлів
забагато - від двох хвилин. Відмови: 400 - файл порожній, 401 - не той ключ, 403 - немає акаунта з рівнем `send`, 408 - передавався довше 5 хвилин,
409 - забагато файлів чекають, 413 - більший за 10 МБ. Одночасно приймаються два файли, решта чекає. Якщо перед `gateway` стоїть proxy з меншим лімітом тіла запиту, підніми його для `/upload`.

## Підключити ChatGPT чи Claude через OAuth

Зроблено за опублікованими сторінками OpenAI, Anthropic і специфікацією MCP від 2026-07-28; зі справжніми ChatGPT і Claude ще не перевірено.

1. У `.env`: `MCP_ORIGIN=https://<домен агента>`, а `ADMIN_ORIGIN` - адреса панелі, теж `https`. Далі `docker compose up -d`. `MCP_TOKEN` діє, як і раніше.
2. Проксі на домені агента має пропускати до `gateway:8080` не лише `/mcp`, а й `/.well-known/oauth-protected-resource`, `/.well-known/oauth-protected-resource/mcp`,
   `/.well-known/oauth-authorization-server`, `/oauth/token` і `/oauth/revoke`, без власної сторінки входу. Якщо там IP allowlist, додай опубліковані адреси:
   [OpenAI](https://developers.openai.com/api/docs/guides/ip-addresses) (рядок про ChatGPT) і [Anthropic](https://platform.claude.com/docs/en/api/ip-addresses) (Outbound).
   Вони інколи змінюються. Домен панелі для них не відкривай: туди приходить лише твій браузер.
3. Проксі на домені панелі після входу має повернути на ту саму адресу `/oauth/authorize` разом з усім, що стоїть після `?`. Якщо не зберіг, панель скаже, що застосунок
   просить не так: увійди в панель заздалегідь і почни в застосунку ще раз.
4. Перевір. Перша команда має показати адресу з `/mcp` у `resource`, друга - рядок `WWW-Authenticate` з `resource_metadata`:
   ```bash
   curl -s https://<домен агента>/.well-known/oauth-protected-resource/mcp
   curl -si https://<домен агента>/mcp | grep -i www-authenticate
   ```
5. У застосунку додай конектор з адресою `https://<домен агента>/mcp`, саме такою: її можна скопіювати в панелі, "Агент" > "Підключені застосунки". Відкриється панель:
   перевір сайт і натисни "Підключити".

Підключення того самого застосунку вдруге замінює попереднє. Тому одна й та сама програма на двох компʼютерах (наприклад, Claude Code) витіснятиме сама себе: на другому
лиши `MCP_TOKEN`.

Застосунок, який не звертався 60 днів, треба підключити заново. Після зміни `MCP_ORIGIN` - кожен.

### Нове повідомлення будить застосунок

Підключений застосунок може сам дізнаватись, що в чаті написали: ChatGPT, наприклад, підписується на події MCP-сервера. Зроблено за сторінкою OpenAI й розширенням MCP Events
(SEP-3415, ще в Beta); де вони розходяться - за OpenAI. Зі справжнім ChatGPT ще не перевірено.

1. У панелі, в меню чату, дозволь будити застосунки. Чат має бути збережений, відкритий і видимий агентам. Доки не вибрано жодного, застосунок подій не бачить.
   Підключений раніше міг запамʼятати, що їх немає: після першого вибраного чату онови в ньому перелік інструментів сервера.
2. У застосунку попроси стежити за новими повідомленнями. Підписується він сам і щодоби її подовжує.
3. Подивись у панелі, "Агент" > "Підключені застосунки", на що він підписаний і чи не було помилки.

`courier` має діставатись до сайту застосунку, `https` і порт 443; відкривати щось на своєму боці не треба. Доки застосунок підписаний, він
[нічого не пише одразу](security.md#нове-повідомлення-будить-застосунок).

## Акаунти

**Підключити ще один** - у панелі, "Акаунти" -> "Підключити акаунт" ([panel.md](panel.md)). Команд на сервері не
треба: збирач прийме вхід за кілька секунд.

**Увійти знову** (сесію завершено, ключ замінено) - "Увійти знову" на картці акаунта. Приймається лише той самий
Telegram, докладніше - [panel.md](panel.md#підключення-акаунта).

`docker compose run --rm login` - запасний шлях лише для акаунта 1, коли панель недоступна. Сесію іншого Telegram
таким чином не підставити: файл замінить запечатану сесію в базі, але збір акаунта зупиниться зі сповіщенням. Виправити -
увійти знову тим самим акаунтом (з панелі або `login`).

**Вимкнути акаунт** (кнопки в панелі немає):

```bash
docker compose exec -T db psql -U reader -d reader -c "SELECT id, title, enabled FROM core.account_titles"
docker compose exec -T db psql -U reader -d reader -c "UPDATE core.accounts SET enabled = false WHERE id = 2"
```

Відкладене в ньому агентами Telegram надішле й так, а скасувати його вже нікому, тож спершу вибери для цього акаунта "Лише читати" і дочекайся в журналі,
доки скасується. Збирач зупиняє процес акаунта за кілька секунд; агент, панель, розбір, розпізнавання і сповіщення перестають його бачити
приблизно за 15 с. Дані й запечатана сесія лишаються, строки зберігання до вимкненого акаунта не застосовуються, а
сесію в Telegram треба завершити самому (Налаштування -> Пристрої). Увімкнути назад - `enabled = true` або знову
підключити той самий Telegram з панелі.

**Скільки акаунтів.** Жорсткої межі немає, але кожен акаунт - це ще один процес збирача, і вони ділять:

- 1.5 ГБ памʼяті контейнера: після кожного нового акаунта глянь `docker stats`;
- 100 зʼєднань, які дозволяє Postgres: процес акаунта бере до 4 своїх. Решта сервісів разом може взяти близько 60,
  скільки б не було акаунтів (у `mcp`, панелі, `indexer` і `recognizer` зʼєднання спільні). Тож на 9 акаунтів вистачає
  навіть у найгіршому разі.

## Оновлення (deploy.sh)

З робочої машини, де є ssh-доступ до сервера:

```bash
git pull && DEPLOY_HOST=<ssh-alias> ./deploy.sh
```

`DEPLOY_DIR` - якщо стек не в `/opt/stacks/tg-reader`. Скрипт:

1. перевіряє Docker Compose (2.21+) і `MCP_TOKEN` (свій, не з прикладу), дає `.env` права 600;
2. розпаковує нову версію поруч, у `.next/`, збирає образ (разом з панеллю, тому серверу потрібен доступ до реєстру npm;
   на 2 ядрах це близько пів хвилини) і проганяє в ньому офлайн-тести;
3. генерує в `.env` відсутні або слабкі паролі ролей, `CONNECTOR_TOKEN` і `INTERNAL_TOKEN`; якщо там немає `TG_API_ID` і
   `TG_API_HASH`, один раз переносить їх з `data/session.api` (значення не друкуються);
4. створює теки `backups`, `data`, `media`, `secrets` з потрібними власниками, вмісту не чіпає. Ключі: немає жодного -
   створює пару і пише `WARNING: copy secrets/master.key offline`; є лише `master.key` - дописує `master.pub`; немає
   `master.key` або на місці файлу каталог - зупиняється;
5. ставить нові файли й образ на місце старих, старі до кінця кроку 6 чекають у `.prev/`;
6. запускає базу (перестворює, лише якщо змінились її налаштування). Базу в старому форматі переносить: див.
   [перехід на етап 1](#перехід-на-етап-1);
7. перестворює решту сервісів, а також `digest`, якщо він працює;
8. чекає 20 с, перевіряє, що всі сервіси працюють і в журналі від старту немає помилок. Успіх - `deploy ok`.

| Чим закінчився деплой | Що це означає |
|---|---|
| `NOT DEPLOYED`, далі `the version in use ... keeps running` або `the old version are in place again` | Файли й образ старої версії на місці. Причина - у виводі вище. Якщо якийсь сервіс стоїть: `docker compose up -d` |
| `NOT DEPLOYED: the database is already moved or does not answer` | Звʼязок обірвався під час перенесення бази. Нова версія лишилась на місці, сервіси можуть стояти: задеплой ще раз, старої версії не запускай |
| `NOT DEPLOYED: there was no version here before` | Перша установка, база не запустилась. Усунь причину з виводу і задеплой ще раз |
| `NOT DEPLOYED: starting ... failed` без жодного з рядків вище | Нові файли вже на місці, але не всі сервіси запустились. Усунь причину і задеплой ще раз |
| `NOT RUNNING: ...` або `The new version is running, but with the errors above` | Нова версія вже працює, розбирайся з помилкою у виводі |

Якщо звʼязок із сервером обірвався до перенесення бази, на сервері самі запускаються старі сервіси, а якщо після - деплой
там доходить до кінця. Повідомлення тоді не видно: перевір `docker compose ps` на сервері.

Вже розібрані файли Excel після оновлення не перечитуються: `search_files` і `sql` показують їх значення так, як їх було
прочитано раніше, а `get_attachment` читає файл наново. Перечитати всі, що ще лежать на диску (для кожного акаунта свій
`acc_<id>`, у команді він двічі):

```bash
docker compose exec -T db psql -U reader -d reader -c "DELETE FROM acc_1.doc_files f USING acc_1.messages m
  WHERE m.chat_id = f.chat_id AND m.msg_id = f.msg_id AND m.media_status = 'stored' AND f.kind = 'excel'"
```

Після оновлення з версії, яка ще не знала посилань, цитат і реакцій, збирач один раз перечитує у фоні історію збережених чатів,
не далі ніж за `BACKFILL_DAYS`, щоб їх додати; старіші повідомлення лишаються без них. Нове читається першим, файли вдруге не
завантажуються. Перший старт перебудовує індекс пошуку і може тривати довше, а відділи з довідника один раз переносяться в
групи людей.

Шаблони БД (`schema/*.sql`) застосовуються самі при старті збирача й ідемпотентні. Відкат - деплой попередньої
версії; для переходу на етапи 1 і 2 - див. нижче. Перед поверненням на версію, яка ще не знала груп людей і реакцій, прибери
views з новими колонками, інакше ні старий збирач, ні `notifier` не запустяться, тож і сповістити про це буде нікому. Дані
лишаються, views стара версія створить сама. Решта рядків зупиняє повторне читання історії: стара версія читала б її без пауз, а
після наступного оновлення воно почнеться спочатку:

```bash
docker compose stop collector notifier
docker compose exec -T db psql -U reader -d reader -v ON_ERROR_STOP=1 <<'SQL'
DO $$ DECLARE v record; BEGIN
  FOR v IN SELECT schemaname, viewname FROM pg_views WHERE schemaname ~ '^acc_[0-9]+$' AND viewname IN ('v_messages', 'v_directory')
  LOOP EXECUTE format('DROP VIEW %I.%I CASCADE', v.schemaname, v.viewname); END LOOP;
  FOR v IN SELECT nspname FROM pg_namespace WHERE nspname ~ '^acc_[0-9]+$' LOOP
    EXECUTE format('UPDATE %I.chats SET backfill_done = true WHERE enabled AND NOT backfill_done', v.nspname);
    EXECUTE format('DELETE FROM %I.state WHERE key = ''backfill:content''', v.nspname);
  END LOOP;
END $$;
SQL
```

Одразу після цього деплой стару версію.

Нові таблиці (`requests`, `owner_settings`, `direct_chats`) і колонки журналу змін старій версії не заважають: вона їх не бачить. Записувати в
Telegram вона не вміє, тож дозволи просто не діють, а запити, що чекали, лишаються без відповіді.

Чатів, закритих для агента (`SELECT chat_id, title FROM u_1.closed_chats`), стара версія не знає: агент знову побачить збережене з них і
зможе читати їх онлайн, а чати з вибраних папок знову зберігатимуться. Якщо список не порожній, спершу виріши, що з ними робити.

**Режиму "Лише вибрані" не знає і версія 1.1.0:** на старті вона створює views без нього, і агенти бачать усі чати, крім закритих. Якщо режим увімкнено
(`SELECT 1 FROM u_1.chosen_only`), перед відкатом закрий чати, яких агент не має бачити, або зупини `mcp` (`docker compose stop mcp`) і не запускай, доки не
повернешся на нову версію. Сам вибір лишається в базі й після оновлення діє знову.

Відділи (`directory.dept`) лишились такими, як були до оновлення, а груп стара версія не бачить. Якщо в старій версії відділи
правили, наступне оновлення цих правок не перенесе: групи вже є. Щоб перенести, після старту старої версії видали таблиці груп кожного
користувача (групи, створені вручну, зникнуть):

```sql
DROP TABLE u_1.people_group_members, u_1.people_groups;
```

**Вручну, без `deploy.sh`** - зроби [повну копію](#повна-копія) бази, онови файли, далі спершу збирач (нові права і views
для решти дає він на старті):

```bash
docker compose build
docker compose up -d --no-deps collector && docker compose up -d
docker compose up -d --no-deps --force-recreate gateway   # перечитати mcp/nginx.conf.template
```

## Перехід на етап 2

Етап 2 додає кілька акаунтів і сервіс `connector`. База лише доповнюється (`core.logins`, колонки, роль
`connector_app`, спільні views), окремої міграції немає. Поки акаунт один, відповіді інструментів ті самі.

### Перед деплоєм (лише з дозволу власника)

```bash
free -h && df -h .                              # збирачу дозволено до 1536 МБ
docker network inspect tg-reader_internal       # адреса 10.250.12.13 має бути вільною
chmod 600 .env && cp -p .env .env.before-stage2
```

Зроби [повну копію](#повна-копія) бази, наприклад `backups/pre-stage2.dump`.

Адресу `10.250.12.13` міг динамічно отримати будь-який контейнер мережі, у тому числі `digest`. Тоді зупини його
(`docker compose stop <сервіс>`, `docker compose --profile digest stop digest`), задеплой і лише потім запусти знову: він
отримає іншу адресу. Зупинений вручну `digest` `deploy.sh` сам не запустить: `docker compose --profile digest up -d
digest`. Назва мережі залежить від папки стека (`docker network ls`).

### Після деплою

- `docker compose logs collector | grep 'logged in as'` - акаунт 1 увійшов; `.env` має `TG_API_ID` і `TG_API_HASH`;
- агент через поточний конектор шукає й читає; панель відкривається; в `docker compose logs` немає `ERROR`;
- панель > Налаштування > "Робочі папки": режим "лише робочі папки" для голосових і фото тепер бере лише їх, а не все, що
  зберігається;
- `indexer` один раз перечитує файли, що ще лежать на диску: усі, крім Excel, і ті, що раніше не прочитались (після
  відкату те саме);
- лише тоді власник підключає другий акаунт з панелі.

### Відкат

```bash
docker compose exec -T db psql -U reader -d reader -c "UPDATE core.accounts SET enabled = false WHERE id <> 1"
docker compose exec -T db psql -U reader -d reader -c "UPDATE acc_1.settings SET value = '[\"-\"]' WHERE key = 'folders' AND value = '[]'"
docker compose rm -sf connector
# на робочій машині: попередня версія
git checkout <коміт до етапу 2> && DEPLOY_HOST=<ssh-alias> ./deploy.sh
```

Базу відновлювати не треба. Перша команда вимикає всі акаунти, крім 1: стара версія запустила б їх процеси на одному
порту. Друга потрібна, якщо в панелі не вибрано жодної папки: стара версія такого не розуміє і почала б сама зберігати
папки з `READ_FOLDERS`. Вона ставить неіснуючу папку "-", і панель напише, що в Telegram її немає; повернувшись на нову
версію, зніми її. `data/session.api` не видаляй: стара версія бере API id з нього.

## Перехід на етап 1

Етап 1 переносить базу одного власника (усе в `public`) у схеми `core`, `u_1`, `acc_1`, файли - з `media/` у
`media/acc_1/`, сесію - у `core.sessions` запечатаною. Для власника нічого не змінюється: ті самі інструменти, панель
і `MCP_TOKEN`.

### 1. Репетиція на копії бази (на сервері)

Спершу - на свіжому щоденному бекапі в окремому тимчасовому Postgres без мережі назовні; робоча база не задіяна.

```bash
# на робочій машині: код етапу 1 на сервер
git archive --format=tar.gz -o /tmp/tgr-stage1.tgz feature/multi-user-stage1
scp /tmp/tgr-stage1.tgz <ssh-alias>:/tmp/ && rm /tmp/tgr-stage1.tgz
# на сервері, у папці стеку
mkdir -p /tmp/tgr-stage1 && tar xzf /tmp/tgr-stage1.tgz -C /tmp/tgr-stage1
docker build -q -t local/tg-reader:rehearsal /tmp/tgr-stage1
docker network create --internal tgr-rehearsal
docker run -d --name tgr-rehearsal-db --network tgr-rehearsal \
    -e POSTGRES_USER=reader -e POSTGRES_PASSWORD=rehearsal -e POSTGRES_DB=reader postgres:17-alpine
sleep 10
docker exec tgr-rehearsal-db psql -U reader -d reader -qc \
    "CREATE ROLE mcp_app; CREATE ROLE agent_ro; CREATE ROLE indexer_app; CREATE ROLE admin_app; CREATE ROLE recognizer_app"
docker exec -i tgr-rehearsal-db pg_restore -U reader -d reader < "$(ls -t backups/reader-*.dump | head -n 1)"
COUNTS="SELECT table_schema || '.' || table_name AS t, (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM %I.%I', table_schema, table_name), false, true, '')))[1]::text::bigint AS n FROM information_schema.tables WHERE table_schema IN ('public', 'u_1', 'acc_1') AND table_type = 'BASE TABLE' ORDER BY table_name"
docker exec tgr-rehearsal-db psql -U reader -d reader -c "$COUNTS" > /tmp/tgr-counts-before.txt
DB=postgresql://reader:rehearsal@tgr-rehearsal-db:5432/reader
time docker run --rm --network tgr-rehearsal -e DATABASE_URL=$DB local/tg-reader:rehearsal python -m reader migrate
docker exec tgr-rehearsal-db psql -U reader -d reader -c "$COUNTS" > /tmp/tgr-counts-after.txt
docker run --rm --network tgr-rehearsal -e DATABASE_URL=$DB local/tg-reader:rehearsal python -m reader migrate --check
```

Має бути: `migrate` друкує "Міграцію виконано" і кількості; кількості по кожній таблиці до і після однакові (крім
`settings`: частина рядків переходить у `u_1.user_settings`, сума та сама); `migrate --check` - "Міграція не
потрібна.", код 0. `time` показує, на скільки зупиняться сервіси (локально 100 тис. повідомлень - близько секунди).
Розібрані рядки файлів і ключі в щоденному бекапі порожні - це нормально.

Прибрати за собою:

```bash
docker rm -f -v tgr-rehearsal-db && docker network rm tgr-rehearsal && docker rmi local/tg-reader:rehearsal
rm -rf /tmp/tgr-stage1 /tmp/tgr-stage1.tgz /tmp/tgr-counts-*.txt
```

Розбіжність у кількостях або помилка `migrate` - не деплоїти, розібратись.

### 2. Перед деплоєм

```bash
docker compose exec collector python -m reader status > /root/tgr-status-before.txt
```

Профіль `digest`, якщо працює, `deploy.sh` зупиняє на час міграції разом з `backup` і після неї запускає новою
версією.

### 3. Деплой

Лише з дозволу власника: `DEPLOY_HOST=<ssh-alias> ./deploy.sh`. Що робить понад звичайне:

- створює ключі, якщо їх немає, і пише `WARNING: copy secrets/master.key offline` - скопіюй `master.key` офлайн одразу;
- бачить старий формат бази, зупиняє сервіси застосунку, робить `backups/pre-migration-<UTC>.dump` (повний, разом з
  розібраними файлами і ключами) і переносить базу однією транзакцією: або все, або нічого;
- якщо копія або `migrate` не вдались чи обірвався звʼязок: база не змінилась, старі сервіси запущено знову, `NOT DEPLOYED: ...` - розберись
  з причиною, відновлювати з копії не треба. Виняток - `the database is already moved or does not answer`, див.
  [оновлення](#оновлення-deploysh);
- збирач на старті переносить `media/*` у `media/acc_1/` (лише якщо база вже перенесена) і запечатує `data/session` у
  `core.sessions`.

### 4. Перевірка

```bash
docker compose exec collector python -m reader migrate --check   # "Міграція не потрібна.", код 0
docker compose exec collector python -m reader status > /root/tgr-status-after.txt
diff /root/tgr-status-before.txt /root/tgr-status-after.txt      # ті самі чати, кількості ті самі або більші
docker compose logs collector | grep 'logged in as'
ls media                                                         # лише acc_1
```

І вручну:

- агент через поточний конектор знаходить вчорашнє повідомлення і відкриває старий файл (`get_attachment`);
- панель > Налаштування: збережені значення обох рівнів на місці (голосові, фото, сповіщення - і що зберігати,
  робота збирача).

### 5. Після перевірки

Старий відкритий файл сесії більше не потрібен. Перевір, що запечатана сесія є в базі, і лише тоді видали його
(`data/session.sealed` і `data/session.api` лишаються):

```bash
docker compose exec -T db psql -U reader -d reader -tAc "SELECT account_id, updated_at FROM core.sessions"
rm data/session
```

Після цього відкат на стару версію потребуватиме нового входу. `backups/pre-migration-*.dump` містить ключі
розпізнавання: видали його, коли певен, що відкат не знадобиться і є свіжий щоденний бекап.

### 6. Відкат

Якщо `deploy.sh` зупинився на копії або `migrate` і повернув старі сервіси, відкат не потрібен. Нижче - відкат після
успішної міграції.

```bash
docker compose stop collector connector mcp notifier indexer admin recognizer backup
docker compose exec -T db psql -U reader -d postgres -c "DROP DATABASE reader WITH (FORCE)" -c "CREATE DATABASE reader"
docker compose exec -T db pg_restore -U reader -d reader < backups/pre-migration-<UTC>.dump
for r in reader mcp_app agent_ro indexer_app admin_app recognizer_app; do
    docker compose exec -T db psql -U reader -d postgres -qc "ALTER ROLE $r RESET search_path"
done
mv media/acc_1/* media/ && rmdir media/acc_1
# на робочій машині: версія до етапу 1
git checkout <коміт до етапу 1> && DEPLOY_HOST=<ssh-alias> ./deploy.sh
```

Стара версія читає `data/session`, тож до кроку 5 вона просто стартує. Повідомлення, що прийшли після міграції,
збирач дочитає з Telegram сам; зміни довідника, рішень і налаштувань після міграції пропадуть.

### Якщо після міграції в `public` знову зʼявились таблиці

Ознака: збирач перезапускається з "база в старому форматі", а `migrate` падає з `already exists in schema`. Так
буває, якщо після міграції стартував старий код з іншим `search_path`. Стара версія зі звичайними ролями так не
робить: вона падає на старті, нічого не створивши. Зупини сервіси і видали ці таблиці - лише якщо вони порожні
(інакше скрипт нічого не видалить: розберись, що туди записано):

```bash
docker compose stop collector mcp notifier indexer admin recognizer
docker compose exec -T db psql -U reader -d reader -v ON_ERROR_STOP=1 <<'SQL'
BEGIN;
DO $$ DECLARE t text; n bigint; BEGIN
    FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' LOOP
        EXECUTE format('SELECT count(*) FROM public.%I', t) INTO n;
        IF n > 0 THEN RAISE EXCEPTION 'public.% не порожня (% рядків): нічого не видалено', t, n; END IF;
    END LOOP;
    FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' LOOP
        EXECUTE format('DROP TABLE IF EXISTS public.%I CASCADE', t);
    END LOOP;
END $$;
DROP FUNCTION IF EXISTS public.request_rules_refresh(), public.indexer_heartbeat(), public.recognizer_report(text);
COMMIT;
SQL
docker compose up -d --no-deps --force-recreate collector mcp notifier indexer admin recognizer
```

`DROP ... CASCADE` прибирає й старі views у `public`; функції `num()`, `dt()` і `pg_trgm` лишаються.

## Резервні копії

`backup` раз на добу робить `pg_dump` у `backups/reader-<ррррммдд-ггхх>.dump` (час UTC). Не вдалось - пробує знову за 15
хвилин. Старі копії видаляє лише після нової вдалої, коли минуло `BACKUP_KEEP_DAYS` повних днів: з 14 файл зникає на
15-16 день.

Чого в копії немає:

- `media/`, `.env` і `secrets/master.key` - їх зберігай окремо. Сесія Telegram у копії запечатана, без цього ключа її не
  відкрити;
- файлів, які чекали відправки: запит на такий файл після відновлення не виконається, агент має попросити знову;
- розібраних рядків файлів (indexer відновить їх з `media/`) і ключів розпізнавання (ввести знову в панелі);
- підключених застосунків: стара копія повернула б доступ, який ти вже відкликав. Після відновлення підключи їх заново.

Копія містить увесь архів листування. Копіюй її поза сервер лише зашифрованою, наприклад:

```bash
age -r <публічний-ключ> backups/reader-20261218-0300.dump > reader-20261218-0300.dump.age
```

### Повна копія

Перед ризикованими змінами, разом з розібраними рядками, ключами розпізнавання і підключеними застосунками (відновивши таку, перевір їхній список у панелі):

```bash
(umask 077 && docker compose exec -T db pg_dump -U reader -d reader -Fc > backups/pre-<назва>.dump)
```

Такі копії самі не прибираються: видали, коли певен, що не знадобиться.

### Відновлення

Порядок один для цього сервера і для нового. Команди виконуй по одній.

1. **Лише на новому сервері.** Пройди [встановлення](#встановлення) до кроку 4 зі збереженим `.env`. Перед командою
   `keygen` поклади в `secrets/` збережений `master.key` (`chown 10002:10002 secrets/master.key`), а в `media/` -
   збережені файли (`chown -R 10002:10002 media`). Далі база і порожні ролі (паролі їм дасть збирач):
   ```bash
   docker compose up -d --wait db
   docker compose exec -T db psql -U reader -d reader -c "CREATE ROLE mcp_app; CREATE ROLE agent_ro; CREATE ROLE indexer_app; CREATE ROLE admin_app; CREATE ROLE recognizer_app; CREATE ROLE connector_app; CREATE ROLE courier_app"
   ```
2. **Лише на наявному.** Зроби [повну копію](#повна-копія) поточної бази і зупини все, що з нею працює (другий рядок -
   якщо використовуєш `digest`):
   ```bash
   docker compose stop collector connector courier mcp notifier indexer admin recognizer backup
   docker compose --profile digest stop digest
   ```
3. Перевір, що файл копії цілий, і віднови його в порожню базу:
   ```bash
   docker compose exec -T db pg_restore -f /dev/null < backups/reader-20261218-0300.dump && echo "копія ціла"
   docker compose exec -T db psql -U reader -d postgres -c "DROP DATABASE reader WITH (FORCE)" -c "CREATE DATABASE reader"
   docker compose exec -T db pg_restore -U reader -d reader < backups/reader-20261218-0300.dump
   docker compose up -d collector && docker compose up -d
   ```
   `digest`, якщо зупиняв, запусти окремо: `docker compose --profile digest up -d digest`.

Не відновлюй поверх наявної бази (`pg_restore --clean`): нові таблиці лишаться, рядки задвояться, і збирач не
запуститься.

Після відновлення:

- повідомлення, новіші за копію, збирач дочитає з Telegram сам. Якщо після копії в акаунт входили знову, сесія з копії
  може вже не діяти: увійди ще раз;
- якщо акаунт підключено вже після копії, видали його папку `media/acc_<id>` і підключи знову: інакше наступний новий
  акаунт отримає той самий номер разом з чужими файлами;
- якщо файлів `media/` немає, скажи збирачу завантажити їх знову (у межах строку зберігання), для кожного акаунта свій
  `acc_<id>`:
  ```bash
  docker compose exec -T db psql -U reader -d reader -c "UPDATE acc_1.messages SET media_status = 'pending', media_path = NULL, media_tries = 0 WHERE media_status = 'stored'" -c "DELETE FROM acc_1.doc_files WHERE error IN ('файлу немає на диску', 'the file is not on the disk')"
  ```

## Моніторинг

Notifier пише власнику ботом. У години тиші (за замовчуванням з 21 до 8) не пише нічого, крім запитів агента: що сталося вночі, прийде
вранці.
Сповіщає, коли:

- збирач мовчить довше за `STALE_MIN` хвилин або так і не запрацював після підключення (кожен акаунт окремо, з його
  назвою; після нового входу відлік починається заново);
- акаунт вийшов з Telegram: одне сповіщення про вхід, без окремого "не працює";
- ключ сесії не підходить або файл сесії не читається: одне на весь збирач, навіть коли акаунт 1 вимкнено;
- якісь чати не вдалося прочитати два проходи поспіль: усі одним списком;
- indexer не працює понад 30 хв;
- резервної копії не було понад 36 годин;
- довідник, групи людей, правила чатів, рішення, налаштування чи щось у Telegram змінив не власник, зазвичай агент (до 15 змін одним
  повідомленням);
- агент просить щось підтвердити: одразу, також у години тиші (тоді без звуку), з повним текстом і посиланням на панель.

Про ту саму проблему нагадує раз на 12 годин, а якщо вона минула і повернулась, пише одразу. "Не працює" минає, коли
збирач пропрацював понад 10 хвилин.

Виняток - чати, що не читаються: про них пише один раз. Знову - коли додався ще один такий чат, коли чат читався понад
годину і зламався або після перезапуску збирача (не частіше ніж раз на 12 годин). Чи минуло, видно в панелі на "Чатах".

Стан видно в панелі (головна сторінка) і агенту - `chat_rules`. Логи: `docker compose logs -f <сервіс>`; рядки процесу
акаунта мають його номер, наприклад `collect[2]`.

Журнал викликів агента - `tool_calls`, його можна аналізувати й через агента. Помилки його запитів `sql` дивись тут само
(`error`): у журнал бази вони не пишуться, бо цитують повідомлення.

```sql
SELECT tool, count(*), sum((error IS NOT NULL)::int) AS errors, round(avg(ms)) AS ms
FROM v_tool_calls WHERE at > now() - interval '7 days' GROUP BY 1 ORDER BY 2 DESC;
```

## Ресурси

Ліміти памʼяті в compose: `mcp` і `collector` (усі акаунти разом) по 1.5 ГБ, `indexer` 1.25 ГБ, `db` і `recognizer` по
1 ГБ, `digest` 384 МБ, `connector` і `backup` по 256 МБ, решта менше. Кожен процес Postgres - до 384 МБ власної памʼяті.
Диск: `media/acc_<id>/` кожного акаунта до його `MEDIA_MAX_GB`, база - переважно розібрані рядки файлів (близько 1 ГБ на
600 файлів за 90 днів), текст повідомлень - мегабайти.

## Типові проблеми

| Симптом | Що робити |
|---|---|
| `deploy.sh`: `Docker Compose 2.21 or newer is needed` | Онови Docker Compose. Нічого ще не змінено |
| Збирач не стартує, у логах `TG_API_ID must be a number` (або `OWNER_ID`) | У `.env` там не число; найчастіше переплутано `TG_API_ID` і `TG_API_HASH` |
| Збирач у циклі перезапусків, у логах `placeholder or too short` | Пароль ролі в `.env` з прикладу або короткий; `deploy.sh` замінить, або `openssl rand -hex 24` вручну |
| `deploy.sh`: `NOT DEPLOYED: secrets/master.key is missing or is a directory` | Ключ має бути до запуску: на місці відсутнього файлу docker створює каталог. Порожній каталог прибери (`rmdir`), поверни `master.key` з офлайн-копії, `master.pub` допишеться сам. Ключ загублено - див. [новий ключ](#новий-ключ-сесії) |
| "не може розшифрувати сесію Telegram: немає ключа або він інший" | `secrets/master.key` не той, що запечатував сесію, або не читається uid 10002. Поверни правильний, див. [новий ключ](#новий-ключ-сесії) |
| Панель після входу довго показує "збирач приймає акаунт" або "збирач не відповідає" | Збирач не працює, або `secrets/master.key` відсутній чи пошкоджений (тоді є сповіщення): вхід чекає в `core.logins` і прийметься сам, щойно ключ повернуть |
| "Файл сесії Telegram у теці data не читається", нові входи з панелі не приймаються | Виправ права (читає uid 10002) або прибери файл `data/session.sealed` чи `data/session`: доки він не читається, збирач не бере нових входів |
| "Файл сесії Telegram (session.sealed) пошкоджено або запечатаний іншим ключем" | Файл від `login` не прийнято, збирач працює з попередньою сесією. Прибери файл або зроби `login` ще раз |
| "Файл сесії Telegram (session) пошкоджено: його не прийнято" | Старий відкритий файл `data/session` обрізаний, а сесії в базі ще немає. Увійди з панелі або поклади справний файл |
| Панель: "уже триває інший вхід" | Попередній вхід покинуто без скасування. Зачекай, скільки пише панель, або `docker compose restart connector` |
| Панель: "сервіс входу зараз не відповідає" | `docker compose logs connector`; чи заданий `CONNECTOR_TOKEN` |
| Панель: "на сервері не задано TG_API_ID і TG_API_HASH" | Додай їх у `.env` і `docker compose up -d connector collector` |
| `deploy.sh`: `address already in use` | Фіксовану адресу зайняв інший контейнер, його покаже `docker network inspect tg-reader_internal`. Зупини його, задеплой, потім запусти знову |
| У логах `the database is being read, waiting to update its layout` | Сервіс стартує, поки триває довгий запит агента або резервна копія. Він сам пробує далі, до 10 хвилин; робити нічого не треба |
| "Читач чатів не увійшов у Telegram" | Сесію завершено (Telegram > Пристрої) або входу ще не було. Панель > Акаунти > "Увійти знову". Без панелі, лише для акаунта 1: `docker compose run --rm login`, потім `docker compose restart collector` (без перезапуску збирач підхопить вхід сам при наступному запуску процесу акаунта, до ~15 хв). Поки входу немає, нове не зберігається, але вимкнення чатів, "Видалити збережене" і строки зберігання діють |
| "Не можу прочитати чат ..." | Глянь чат у самому Telegram: схоже, акаунт більше не має до нього доступу. Якщо він не потрібен, вимкни його в панелі |
| Файл "розбирається зараз (або розбір не завершився)" | Новий файл - зачекай кілька хвилин. Звичайна зупинка чи оновлення спроби у файлу не забирає, аварійна (памʼять, вимкнення сервера) - забирає одну з двох; "не завершився двічі" - більше не пробується, схоже, на ньому падає сам розбір |
| Файл "захищений паролем" | Пароль поставив автор; потрібна копія без пароля |
| Агент каже, що не може писати в Telegram, або не бачить інструментів для цього | Запис вимкнено: панель > Налаштування, "Що агент може робити в Telegram". "Не дав дозволу писати в цей чат одразу" - це про "прочитано": чат треба вибрати в меню біля нього. Після зміни рівня почни новий чат з агентом або підключи його заново: перелік інструментів він читає при підключенні |
| Запит підтверджено, але "підтверджено надто давно" | Збирач стояв понад 10 хвилин після відповіді. Перевір його і попроси агента ще раз |
| Під запитом у боті немає кнопок | Їх вмикає `BOT_BUTTONS=1`. Якщо в логах `notifier` є `another program listens to this bot`, цього бота слухає інша програма: заведи окремого в @BotFather |
| `mcp`, `admin` чи `courier` не стартують, у логах `MCP_ORIGIN must be like` або `MCP_ORIGIN needs ADMIN_ORIGIN` | Виправ `.env`: [якою має бути адреса](configuration.md#env-мережі-і-панель) |
| Панель: "Не вдалося підключити застосунок" | Причина там же. "Застосунку треба дати саме таку адресу" - додай конектор ще раз з цією адресою, з `/mcp` у кінці. "Чи працює сервіс courier" - `docker compose logs courier`. "Сайт ... не відповідає" - спробуй за хвилину |
| Застосунок не доходить до сторінки панелі | Проксі на домені агента не пропускає `/.well-known/...` або адрес застосунку: [кроки 2 і 4](#підключити-chatgpt-чи-claude-через-oauth) |
| Застосунок не прокидається від нових повідомлень | Чи вибрано чат у панелі, і чи є підписка у "Підключених застосунках"; там же остання помилка. Подія йде після збереження, тобто до кількох хвилин, а після зупинки понад годину старі не надсилаються. Скільки прийнято: `docker compose logs courier` |
| Підключений застосунок просить підтвердження там, де інший агент пише одразу | Його будять повідомлення: [так і має бути](security.md#нове-повідомлення-будить-застосунок), також добу після кінця підписки |
| Бот: "той самий ключ прийшов двічі за хвилину" | Застосунок працює далі - відповідь загубилась у дорозі, робити нічого не треба. Просить підключити знову - спершу відклич його в панелі |
| Бот: "застосунок ... відключено: його старий ключ використали ще раз" | У когось може бути копія ключа. Доступу вже немає; якщо застосунок потрібен, підключи заново |
| Агент не бачить нового чату | Чи він у папці `READ_FOLDERS` / увімкнений у панелі; `chat_rules` покаже правила. Чи не закритий він для агента: такого чату агент не бачить ні в архіві, ні онлайн, ні в списках, `chat_rules` каже лише, скільки їх, а які саме - видно в панелі, вкладка "Закриті" |
| Розпізнавання стоїть | Панель > Налаштування: причина біля ключа (немає коштів, ключ відхилено, ліміт місяця). "Сервіс не відповідає" - зачекай, черга піде сама; "сервіс відхиляє всі файли" - перевір вибрану модель |

### Новий ключ сесії

Новий вхід допомагає лише тоді, коли `secrets/master.key` і `secrets/master.pub` - одна пара: запечатує сесію другий
файл, відкриває перший.

1. Правильний `master.key` є: поклади його на місце, віддай застосунку (`chown 10002:10002 secrets/master.key`), а
   `master.pub` видали. Немає: видали обидва і приготуйся увійти знову в кожен акаунт.
2. Команда `keygen` з кроку 4 [встановлення](#встановлення) допише `master.pub` або створить нову пару. Новий
   `master.key` скопіюй офлайн.
3. Перествори контейнери, бо вони тримають старі файли: `docker compose up -d --force-recreate collector connector`.
4. Лише з новою парою: панель > Акаунти > "Увійти знову" на кожному акаунті.

## Випуск

Легкий варіант потрапляє на PyPI з GitHub Actions (`.github/workflows/publish.yml`), коли на GitHub опубліковано реліз. Пароля чи токена немає:
PyPI впізнає сам workflow.

Один раз, до першого релізу:

1. [pypi.org](https://pypi.org): акаунт з двофакторним входом. Account > Publishing > новий pending publisher для GitHub: проєкт `tg-reader-mcp`,
   власник `starychenko`, репозиторій `tg-reader-mcp`, workflow `publish.yml`, environment `pypi`. До першої публікації назву він не резервує.
2. GitHub > Settings > Environments > `pypi`, і себе в Required reviewers: без цього реліз піде на PyPI без останнього питання.

Кожна версія:

1. Номер у `pyproject.toml` і розділ у `CHANGELOG.md`, усе в `main`.
2. Реліз на GitHub з тегом `vX.Y.Z`, той самий номер: з іншим workflow зупиниться.
3. Actions > publish > Review deployments > Approve.

Номер на PyPI використовується один раз, навіть якщо версію видалити: помилка виправляється лише наступним номером.

## Не робити

- `chown -R` на всю папку стеку: `pgdata` і `backups` належать uid 70, `data`, `media` і `secrets` - uid 10002.
- `docker compose up` без ключів у `secrets/`: на їх місці зʼявляться порожні каталоги.
- Відкривати `admin` чи `gateway` в інтернет без проксі з авторизацією.

## Відкликати доступ

**Сервер у Telegram:** Налаштування > Пристрої > "Reader (server)", у кожному акаунті окремо.

**Запис у Telegram:** панель > Налаштування > "Лише читати". Діє одразу, також на вже підтверджене, але ще не виконане.
Відкладене агентами Telegram надіслав би сам, тому панель каже, скільки його, і скасовує, якщо не зняти позначку. Робить це збирач: якщо він не працює,
запусти його або прибери відкладене в самому Telegram.

**Застосунок, підключений через OAuth:** панель > Агент > "Підключені застосунки" > "Відкликати". Діє з наступного виклику. Відкладене
ним Telegram надішле й так: скасуй його в журналі на тій самій сторінці. Усі одразу - спорожни `MCP_ORIGIN` і зроби
`docker compose up -d`: з тією самою адресою вони повернуться, тож зайві відклич.

**Агент з `MCP_TOKEN`:** впиши в `.env` новий `MCP_TOKEN` (`openssl rand -hex 24`) і перествори обидва сервіси. `docker compose restart`
не годиться: він не перечитує `.env`, і старий токен діє далі.

```bash
docker compose up -d gateway mcp
curl -s -o /dev/null -w '%{http_code}\n' -H 'Authorization: Bearer <старий токен>' https://<домен>/mcp   # має бути 401
```

Новий токен впиши в конектор Claude.
