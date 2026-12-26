// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
/* The words of the interface, those of the English texts of the server too (reader/confirm.py, reader/questions.py):
 *   Чати Chats, Агент Agent, Люди People, Домовленості Decisions, Акаунти Accounts, Налаштування Settings, панель і адмінка panel,
 *   збирач collector, вхід sign-in, журнал journal, довідник directory, група людей group of people, розпізнавання recognition, ключ key,
 *   збережене what is saved, застосунок app, відкликати revoke, закрити для агента close to the agent, писати одразу write at once, будити застосунки wake apps,
 *   запит request, підтвердити confirm,
 *   показати агентові show to the agent, сховати від агента hide from the agent, лише вибрані only chosen,
 *   відхилити decline, видалити delete, прибрати remove, обʼєднати merge, підключити connect; домовленість: чинна active, замінена replaced,
 *   скасована cancelled; скасувати: у вікні cancel, зміну undo; "Не вийшло: ..." "It did not work: ...". Власник - you, агент - it */

/** AGENT_LANG of the server: it writes it into <html lang> (reader/admin.py, load_pages), so it is known before the first word is
 *  drawn. Without a page, as in the tests, Ukrainian. For `npm run dev` change it in index.html by hand. */
const en = globalThis.document?.documentElement?.lang === "en"

export const locale = en ? "en-GB" : "uk-UA"

/** Both texts side by side, as in reader/lang.py; texts.test.ts looks after them. */
export const tr = <T>(english: T, ukrainian: T): T => (en ? english : ukrainian)
