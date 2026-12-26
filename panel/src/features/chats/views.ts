// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Chat } from "@/lib/api"
import { locale, tr } from "@/lib/lang"
import { canAllow } from "./describe"

export type ViewId = "saved" | "sees" | "work" | "personal" | "off" | "closed" | "direct" | "wakes" | "hint"
export type SortKey = "title" | "n" | "files" | "since" | "days" | "last" | "saved"
export interface Sort { key: SortKey; down: boolean }

/** What a text about a view depends on. noSend: see useNoSend(); only: the agent sees only what is chosen. */
interface Ways { regularDays: number; noSend: boolean; only: boolean }

const VIEWS: { id: ViewId; name: string; test: (c: Chat) => boolean; about: (ways: Ways) => string }[] = [
  {
    id: "saved", name: tr("Saved", "Зберігаються"), test: (c) => c.saved,
    about: ({ only }) => only
      ? tr("Everything that is in the database now. The agent searches only the chats it sees, they have a mark.", "Усе, що зараз у базі. Агент шукає лише в тих чатах, які бачить, на них є позначка.")
      : tr("Everything that is in the database now. These are the chats the agent searches.", "Усе, що зараз у базі. Агент шукає саме в цих чатах."),
  },
  {
    id: "sees", name: tr("Agent sees", "Бачить агент"), test: (c) => c.sees,
    about: () => tr("The chats you have shown to the agent, one by one or with a folder. All the others are hidden from it.",
      "Чати, які ти показав агентові: окремо або разом з папкою. Решту від нього сховано."),
  },
  {
    id: "work", name: tr("Work", "Робочі"), test: (c) => c.work,
    about: () => tr("Chats of your work folders in Telegram, including those that are not saved.", "Чати робочих папок Telegram, разом з тими, що не зберігаються."),
  },
  {
    id: "personal", name: tr("Private", "Особисті"), test: (c) => c.kind === "user" && !c.work,
    about: () => tr("Private chats outside the work folders.", "Особисті чати поза робочими папками."),
  },
  {
    id: "off", name: tr("Not saved", "Не зберігаються"), test: (c) => !c.saved && !c.closed,
    about: ({ only }) => only
      ? tr("Nothing new is saved from these chats. Live, the agent reads only the ones it sees, they have a mark.", "Нове в цих чатах не зберігається. Онлайн агент читає лише ті, які бачить, на них є позначка.")
      : tr("The agent sees these chats only through live search.", "Ці чати агент бачить лише через онлайн-пошук."),
  },
  {
    id: "closed", name: tr("Closed", "Закриті"), test: (c) => c.closed,
    about: () => tr("The agent cannot see these chats in any way: not what is saved, not live, not in lists. Closing a chat applies to all your accounts.",
      "Цих чатів агент не бачить ніяк: ні збереженого, ні онлайн, ні в списках. Закриття діє в усіх твоїх акаунтах."),
  },
  {
    id: "direct", name: tr("Writes at once", "Пише одразу"), test: (c) => c.direct && canAllow(c),
    about: ({ noSend }) => noSend ? tr('The permission to write here at once is not active yet: messages are turned off, you can allow them on the Settings page.',
      'Дозвіл писати сюди одразу ще не діє: повідомлення вимкнено, дозволити їх можна на сторінці "Налаштування".')
      : tr("The agent writes here at once when you ask. In the other chats it sees, you confirm each message.",
        "Сюди агент пише одразу, коли ти попросиш. В інших чатах, які він бачить, кожне повідомлення підтверджуєш ти."),
  },
  {
    id: "wakes", name: tr("Wake apps", "Будять застосунки"), test: (c) => c.wakes && canAllow(c),
    about: () => tr("A new message here wakes the connected apps that have asked for it. You can see which on the Agent page.",
      'Нове повідомлення тут будить підключені застосунки, які про це попросили. Які саме, видно на сторінці "Агент".'),
  },
  {
    id: "hint", name: tr("Suggestions", "Підказки"), test: (c) => c.hint != null,
    about: ({ regularDays: days }) => tr(`By your rule, a private chat is worth saving if you talk ${days}+ days a month. You decide, nothing is turned on by itself.`,
      `За твоїм правилом: особистий чат варто зберігати, якщо ви спілкуєтесь ${days}+ днів на місяць. Вирішуєш ти, само нічого не вмикається.`),
  },
]

/** While the agent sees all the chats but the closed ones, there is nothing to look at in a view of what it sees; nor in one of those that
 *  wake apps, when none can be connected: see ChatList. */
export const viewsOf = (only: boolean, wakeOn: boolean) => VIEWS.filter((v) => (only || v.id !== "sees") && (wakeOn || v.id !== "wakes"))
export const viewOf = (id: ViewId) => VIEWS.find((v) => v.id === id)!

export const COLUMNS: { key: SortKey; name: string }[] = [
  { key: "title", name: tr("Chat", "Чат") }, { key: "n", name: tr("Messages", "Повідомлень") }, { key: "files", name: tr("Files", "Файли") },
  { key: "since", name: tr("Saved since", "Збережено з") }, { key: "days", name: tr("Days a month", "Днів за місяць") }, { key: "last", name: tr("Last message", "Останнє") },
  { key: "saved", name: tr("Saved", "Зберігати") },
]

export function matches(c: Chat, query: string) {
  const q = query.trim().toLowerCase()
  return !q || c.title.toLowerCase().includes(q) || (c.username ?? "").toLowerCase().includes(q.replace(/^@/, ""))
}

export function countViews(chats: Chat[], query: string) {
  const found = chats.filter((c) => matches(c, query))
  return Object.fromEntries(VIEWS.map((v) => [v.id, found.filter(v.test).length])) as Record<ViewId, number>
}

/** A click on a header: the same column turns round, another one starts with its useful end. */
export const nextSort = (now: Sort, key: SortKey): Sort =>
  now.key === key ? { key, down: !now.down } : { key, down: key !== "title" }

/** A choice in the menu of a phone: the chosen column again changes nothing, the direction stands there apart. */
export const chosenSort = (now: Sort, key: SortKey): Sort => (now.key === key ? now : nextSort(now, key))

/** What "down" and "up" mean for a column. */
export function directionsOf(key: SortKey): [down: string, up: string] {
  switch (key) {
    case "title": return [tr("Z to A", "Від Я до А"), tr("A to Z", "Від А до Я")]
    case "since": case "last": return [tr("Newest first", "Спершу нові"), tr("Oldest first", "Спершу давні")]
    case "saved": return [tr("Saved first", "Спершу збережені"), tr("Not saved first", "Спершу незбережені")]
    default: return [tr("Largest first", "Від більшого"), tr("Smallest first", "Від меншого")]
  }
}

/** Chats without a value stay last, whichever way the column is sorted. */
export function sortChats(chats: Chat[], { key, down }: Sort) {
  const sign = down ? -1 : 1
  return [...chats].sort((a, b) => {
    const x = a[key], y = b[key]
    if (x == null || y == null) return Number(x == null) - Number(y == null)
    return sign * (typeof x === "string" ? x.localeCompare(String(y), locale) : Number(x) - Number(y))
  })
}

export function chatsOf(chats: Chat[], view: ViewId, query: string, sort: Sort) {
  const { test } = viewOf(view)
  return sortChats(chats.filter((c) => test(c) && matches(c, query)), sort)
}
