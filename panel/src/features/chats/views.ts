// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Chat } from "@/lib/api"
import { locale, tr } from "@/lib/lang"
import { canAllow } from "./describe"

export type ViewId = "saved" | "work" | "personal" | "off" | "closed" | "direct" | "hint"
export type SortKey = "title" | "n" | "files" | "since" | "days" | "last" | "saved"
export interface Sort { key: SortKey; down: boolean }

export const VIEWS: { id: ViewId; name: string; test: (c: Chat) => boolean; about: (regularDays: number, noSend: boolean) => string }[] = [
  {
    id: "saved", name: tr("Saved", "Зберігаються"), test: (c) => c.saved,
    about: () => tr("Everything that is in the database now. These are the chats the agent searches.", "Усе, що зараз у базі. Агент шукає саме в цих чатах."),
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
    about: () => tr("The agent sees these chats only through live search.", "Ці чати агент бачить лише через онлайн-пошук."),
  },
  {
    id: "closed", name: tr("Closed", "Закриті"), test: (c) => c.closed,
    about: () => tr("The agent cannot see these chats in any way: not what is saved, not live, not in lists. Closing a chat applies to all your accounts.",
      "Цих чатів агент не бачить ніяк: ні збереженого, ні онлайн, ні в списках. Закриття діє в усіх твоїх акаунтах."),
  },
  {
    id: "direct", name: tr("Writes at once", "Пише одразу"), test: (c) => c.direct && canAllow(c),
    about: (_, noSend) => noSend ? tr('The permission to write here at once is not active yet: messages are turned off, you can allow them on the "Settings" page.',
      'Дозвіл писати сюди одразу ще не діє: повідомлення вимкнено, дозволити їх можна на сторінці "Налаштування".')
      : tr("The agent writes here at once when you ask. In other chats you confirm each message.",
        "Сюди агент пише одразу, коли ти попросиш. В інших чатах кожне повідомлення підтверджуєш ти."),
  },
  {
    id: "hint", name: tr("Suggestions", "Підказки"), test: (c) => c.hint != null,
    about: (days) => tr(`By your rule, a private chat is worth saving if you talk ${days}+ days a month. You decide, nothing is turned on by itself.`,
      `За твоїм правилом: особистий чат варто зберігати, якщо ви спілкуєтесь ${days}+ днів на місяць. Вирішуєш ти, само нічого не вмикається.`),
  },
]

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
  const test = VIEWS.find((v) => v.id === view)!.test
  return sortChats(chats.filter((c) => test(c) && matches(c, query)), sort)
}
