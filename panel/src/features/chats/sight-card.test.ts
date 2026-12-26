// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import type { AccountsState } from "@/features/accounts/use-accounts"
import type { Chat, Sight } from "@/lib/api"
import { BulkBar } from "./bulk-bar"
import { ChatsEmpty } from "./chats-empty"
import { OpensNames, SightCard } from "./sight-card"
import type { ViewId } from "./views"

const nothing = () => {}
const texts = (html: string) => html.replace(/<svg.*?<\/svg>/g, "").replace(/<[^>]+>/g, "|").split("|").map((s) => s.trim()).filter(Boolean)
const card = (sight: Partial<Sight>, sees: boolean[] = [true], several = false) => renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(SightCard, {
  sight: { only: false, folders: [], all: ["Робота", "Дім"], ...sight }, chats: sees.map((s, i) => ({ id: String(i), sees: s }) as Chat), accounts: { current: "1", list: [], several } as unknown as AccountsState, ask: vi.fn(),
})))
const radios = (html: string) => [...html.matchAll(/role="radio" aria-checked="(\w+)"/g)].map(([, checked]) => checked)

it("is one quiet line while the agent sees all the chats, also with folders chosen before", () => {
  const html = card({ folders: [{ name: "Робота", found: true, n: 3 }] })
  expect([texts(html), radios(html)]).toEqual([["Що бачить агент", "Усі чати, крім закритих", "Лише вибрані"], ["true", "false"]])
})

it("shows the folders when the agent sees only what is chosen: how many chats each holds, and which is gone from Telegram", () => {
  const html = card({ only: true, folders: [{ name: "Робота", found: true, n: 3 }, { name: "Стара", found: false, n: 0 }] })
  expect(radios(html)).toEqual(["false", "true"])
  expect(texts(html).slice(4, 9)).toEqual(["Робота", "3 чати", "Дім", "Стара", "немає в Telegram"])
  expect([...html.matchAll(/role="checkbox" aria-checked="(\w+)"/g)].map(([, on]) => on)).toEqual(["true", "false", "true"])
  expect(html).toContain("Закритого чату не видно ніколи, навіть у вибраній папці")
  expect(html).not.toContain("Зараз агент не бачить")
})

it("says that the agent sees nothing, and what to do", () => {
  const warns = (...from: Parameters<typeof card>) => /Зараз агент не бачить жодного чату\. Вибери папку тут або/.test(card(...from))
  expect([warns({ only: true }, [false, false]), warns({ only: true }, [false, true]), warns({}, [false]), warns({ only: true }, [])]).toEqual([true, false, false, false])
})

it("says with several accounts what is common to them", () => {
  const says = (several: boolean) => card({ only: true }, [true], several).includes("спільний для всіх акаунтів")
  expect([says(false), says(true)]).toEqual([false, true])
  // in another account it may see some: only of this one is it known
  expect([false, true].map((several) => /не бачить жодного чату[^.]*/.exec(card({ only: true }, [false], several))?.[0])).toEqual(["не бачить жодного чату", "не бачить жодного чату цього акаунта"])
})

it("names the chats the agent is about to see, marks those it has moved itself and counts the rest", () => {
  const html = renderToStaticMarkup(createElement(OpensNames, { opens: { n: 25, by_agent: 1, scheduled: 0, chats: [{ id: "1", title: "Склад", by_agent: true, account: "Робочий" }, { id: "2", title: "Дім", by_agent: false }] } }))
  expect(texts(html)).toEqual(["Склад", "(Робочий)", "через агента", "Дім", "і ще 23"])
  expect(html).toMatch(/tabindex="0" role="group" aria-label="Чати, які побачить агент"/)   // a long list scrolls with the keyboard too
})

it("offers to show and hide the picked chats only while the agent sees only what is chosen", () => {
  const bar = (only: boolean) => texts(renderToStaticMarkup(createElement(BulkBar, { n: 2, busy: false, only, onSave: nothing, onShow: nothing, onClear: nothing }))).join(" ")
  expect(bar(false)).not.toMatch(/агент/)
  expect(bar(true)).toMatch(/Не зберігати Показати агентові Сховати від агента/)
})

it("tells on an empty tab what is different while the agent sees only what is chosen", () => {
  const empty = (view: ViewId, only: boolean, some = true) => texts(renderToStaticMarkup(createElement(ChatsEmpty, {
    none: false, some, noLogin: false, noSend: false, only, view, query: "", onView: nothing, onClear: nothing,
  }))).join(" ")
  expect(empty("sees", true)).toMatch(/Агентові тут нічого не показано Вибери папку вгорі або "?.*Показати агентові/)
  expect([empty("closed", true), empty("direct", true), empty("saved", true)].map((s) => /навіть коли його папку вибрано|має бачити цей чат|лише в тих, які бачить/.exec(s)?.[0]))
    .toEqual(["навіть коли його папку вибрано", "має бачити цей чат", "лише в тих, які бачить"])
  for (const view of ["closed", "direct", "saved"] as const) expect(empty(view, false)).not.toMatch(/папку вибрано|має бачити|які бачить/)
})
