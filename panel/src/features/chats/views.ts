// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Chat } from "@/lib/api"
import { canAllow } from "./describe"

export type ViewId = "saved" | "work" | "personal" | "off" | "closed" | "direct" | "hint"
export type SortKey = "title" | "n" | "files" | "since" | "days" | "last" | "saved"
export interface Sort { key: SortKey; down: boolean }

export const VIEWS: { id: ViewId; name: string; test: (c: Chat) => boolean; about: (regularDays: number, noSend: boolean) => string }[] = [
  { id: "saved", name: "Зберігаються", test: (c) => c.saved, about: () => "Усе, що зараз у базі. Агент шукає саме в цих чатах." },
  { id: "work", name: "Робочі", test: (c) => c.work, about: () => "Чати робочих папок Telegram, разом з тими, що не зберігаються." },
  { id: "personal", name: "Особисті", test: (c) => c.kind === "user" && !c.work, about: () => "Особисті чати поза робочими папками." },
  { id: "off", name: "Не зберігаються", test: (c) => !c.saved && !c.closed, about: () => "Ці чати агент бачить лише через онлайн-пошук." },
  { id: "closed", name: "Закриті", test: (c) => c.closed, about: () => "Цих чатів агент не бачить ніяк: ні збереженого, ні онлайн, ні в списках. Закриття діє в усіх твоїх акаунтах." },
  {
    id: "direct", name: "Пише одразу", test: (c) => c.direct && canAllow(c),
    about: (_, noSend) => noSend ? 'Дозвіл писати сюди одразу ще не діє: повідомлення вимкнено, дозволити їх можна на сторінці "Налаштування".'
      : "Сюди агент пише одразу, коли ти попросиш. В інших чатах кожне повідомлення підтверджуєш ти.",
  },
  {
    id: "hint", name: "Підказки", test: (c) => c.hint != null,
    about: (days) => `За твоїм правилом: особистий чат варто зберігати, якщо ви спілкуєтесь ${days}+ днів на місяць. Вирішуєш ти, само нічого не вмикається.`,
  },
]

export const COLUMNS: { key: SortKey; name: string }[] = [
  { key: "title", name: "Чат" }, { key: "n", name: "Повідомлень" }, { key: "files", name: "Файли" },
  { key: "since", name: "Збережено з" }, { key: "days", name: "Днів за місяць" }, { key: "last", name: "Останнє" },
  { key: "saved", name: "Зберігати" },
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
    case "title": return ["Від Я до А", "Від А до Я"]
    case "since": case "last": return ["Спершу нові", "Спершу давні"]
    case "saved": return ["Спершу збережені", "Спершу незбережені"]
    default: return ["Від більшого", "Від меншого"]
  }
}

/** Chats without a value stay last, whichever way the column is sorted. */
export function sortChats(chats: Chat[], { key, down }: Sort) {
  const sign = down ? -1 : 1
  return [...chats].sort((a, b) => {
    const x = a[key], y = b[key]
    if (x == null || y == null) return Number(x == null) - Number(y == null)
    return sign * (typeof x === "string" ? x.localeCompare(String(y), "uk") : Number(x) - Number(y))
  })
}

export function chatsOf(chats: Chat[], view: ViewId, query: string, sort: Sort) {
  const test = VIEWS.find((v) => v.id === view)!.test
  return sortChats(chats.filter((c) => test(c) && matches(c, query)), sort)
}
