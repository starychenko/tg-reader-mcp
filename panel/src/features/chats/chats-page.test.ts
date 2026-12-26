// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { toast } from "sonner"
import { afterEach, expect, it, vi } from "vitest"
import type { ConfirmDialog } from "@/components/confirm-dialog"
import type { AccountsState } from "@/features/accounts/use-accounts"
import type { StatusQuery } from "@/features/status/use-status"
import type { Chat, Sight } from "@/lib/api"
import type { ChatItemProps } from "./chat-parts"
import { ChatsPage } from "./chats-page"
import type { ChatActions } from "./use-chat-actions"

const seen = vi.hoisted(() => ({ items: [] as ChatItemProps[], focused: [] as string[], html: "", state: [] as unknown[], at: 0, here: true, asked: {} as Parameters<typeof ConfirmDialog>[0] }))
// As in groups-dialog.test.ts: the state lives outside, and every look at the page is a new drawing.
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => {
    const i = seen.at++
    if (!(i in seen.state)) seen.state[i] = first
    return [seen.state[i], (next: unknown) => { seen.state[i] = typeof next === "function" ? (next as (now: unknown) => unknown)(seen.state[i]) : next }]
  },
}))
vi.mock("sonner", () => ({ toast: { error: vi.fn() } }))
vi.mock("@/hooks/use-shown", () => ({ useShown: () => ({ current: seen.here }) }))
vi.mock("@/components/confirm-dialog", () => ({ ConfirmDialog: (props: typeof seen.asked) => { seen.asked = props; return null } }))
vi.mock("./chats-list", () => ({ ChatsList: ({ items }: { items: ChatItemProps[] }) => { seen.items = items; return null } }))
vi.mock("@/components/page", () => ({ Page: ({ children }: { children: ReactNode }) => children }))
vi.mock("./page-alerts", () => ({ PageAlerts: () => null }))
vi.mock("@/features/status/status-cards", () => ({ StatusCards: () => null }))
vi.mock(import("@/lib/keep-focus"), async (real) => ({
  ...await real(), inRow: (_, row, part) => ({ focus: () => { seen.focused.push(`${part} of row ${row}`) } }) as HTMLElement,
}))

afterEach(() => { vi.unstubAllGlobals() })

const chat = (id: string, last: string) => ({ id, title: id, saved: true, kind: "group", last }) as Chat
const ALL: Sight = { only: false, folders: [], all: [] }
function draw(chats: Chat[], status = {} as StatusQuery, save = vi.fn(async () => {}),
  close: ChatActions["close"] = vi.fn(async () => 0), allow: ChatActions["allow"] = vi.fn(async () => 0), sight = ALL, show = vi.fn(async () => {})) {
  Object.assign(seen, { state: [], at: 0, here: true })
  const client = new QueryClient()
  client.setQueryData(["chats", "1"], { chats, sight })
  again = () => {
    seen.at = 0
    return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(ChatsPage, {
      accounts: { current: "1" } as AccountsState, status, actions: { busy: new Map(), save, close, allow, show } as unknown as ChatActions, onSignIn: vi.fn(),
    })))
  }
  seen.html = again()
  return save
}
let again = () => ""

it("never leaves the keyboard on the switch of another chat when the one turned off has left the list", async () => {
  const save = draw([chat("a", "2026-12-03"), chat("b", "2026-12-02"), chat("c", "2026-12-01")]), body = {}
  vi.stubGlobal("document", { body, activeElement: body })   // the pressed switch is gone with its row
  vi.stubGlobal("requestAnimationFrame", (f: () => void) => { f() })
  seen.items[1]!.onSave()
  await vi.waitFor(() => expect(seen.focused).toHaveLength(1))
  expect(save).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ id: "b" }))
  expect(seen.focused).toEqual(["[role=checkbox] of row 1"])   // a second press only picks
})

it("closes the chat of its own row and leaves the keyboard in the list: the row may move to another tab", async () => {
  const close = vi.fn(async () => 0), body = {}
  draw([chat("a", "2026-12-03"), chat("b", "2026-12-02")], undefined, undefined, close)
  vi.stubGlobal("document", { body, activeElement: body })
  vi.stubGlobal("requestAnimationFrame", (f: () => void) => { f() })
  seen.focused.length = 0
  seen.items[1]!.onClose()
  await vi.waitFor(() => expect(seen.focused).toEqual(["[role=checkbox] of row 1"]))
  expect(close).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ id: "b" }), false, undefined)
})

it("shows and hides the chat of its own row, and tells the rows and the texts that the agent sees only what is chosen", async () => {
  const close = vi.fn(async () => 0), show = vi.fn(async () => {}), body = {}
  draw([chat("a", "2026-12-03"), { ...chat("b", "2026-12-02"), sees: true, chosen: true }], undefined, undefined, close, undefined, { ...ALL, only: true }, show)
  vi.stubGlobal("document", { body, activeElement: body })
  vi.stubGlobal("requestAnimationFrame", (f: () => void) => { f() })
  seen.focused.length = 0
  seen.items[1]!.onShow()
  await vi.waitFor(() => expect(seen.focused).toEqual(["[role=checkbox] of row 1"]))
  expect(show).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ id: "b" }))
  seen.items[0]!.onClose()
  expect(close).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ id: "a" }), true, undefined)
  expect(seen.items.map((i) => i.only)).toEqual([true, true])
  expect(seen.html).toContain("Агент шукає лише в тих чатах, які бачить")
})

it("has the card of what the agent sees above the views", () => {
  draw([chat("a", "2026-12-03")])
  expect(seen.html.indexOf("Що бачить агент")).toBeGreaterThan(-1)
  expect(seen.html.indexOf("Що бачить агент")).toBeLessThan(seen.html.indexOf("Пошук за назвою"))
})

it("asks before the agent may write at once, takes that back without a question, and leaves the keyboard in the list", async () => {
  const allow = vi.fn(async () => 0), body = { closest: () => null }
  draw([chat("a", "2026-12-03"), { ...chat("b", "2026-12-02"), direct: true }], undefined, undefined, undefined, allow)
  vi.stubGlobal("document", { body, activeElement: body })
  vi.stubGlobal("requestAnimationFrame", (f: () => void) => { f() })
  seen.focused.length = 0
  seen.items[0]!.onWrite()
  expect(allow).not.toHaveBeenCalled()
  seen.items[1]!.onWrite()
  await vi.waitFor(() => expect(seen.focused).toEqual(["[role=checkbox] of row 1"]))
  expect(allow).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ id: "b" }), false, undefined)
})

it("tells how many scheduled messages are still to be sent before it takes a chat from the agent, and passes the answer on", async () => {
  const close = vi.fn(async (_chat: Chat, _only: boolean, cancel?: boolean) => (cancel == null ? 3 : 0)), allow = vi.fn(async (_chat: Chat, _noSend: boolean, cancel?: boolean) => (cancel == null ? 2 : 0))
  const chats = [chat("a", "2026-12-03"), { ...chat("b", "2026-12-02"), direct: true }], body = { closest: () => null }
  draw(chats, undefined, undefined, close, allow)
  vi.stubGlobal("document", { body, activeElement: body })
  vi.stubGlobal("requestAnimationFrame", (f: () => void) => { f() })
  seen.focused.length = 0
  seen.items[0]!.onClose()
  await vi.waitFor(() => { again(); expect(seen.asked.open).toBe(true) })
  expect(seen.asked.question).toMatchObject({ title: "Закрити чат для агента?", calm: true, tick: "Скасувати ці повідомлення" })
  expect(seen.asked.question!.text).toMatch(/^Агенти відклали повідомлення в чат "a", ще не надіслано: 3\. /)
  expect(seen.focused).toEqual([])   // the window has the keyboard
  seen.asked.onClose(); seen.asked.onYes(true)
  await vi.waitFor(() => expect(seen.focused).toEqual(["[role=checkbox] of row 0"]))
  expect(close.mock.calls.map(([, , cancel]) => cancel)).toEqual([undefined, true])

  seen.items[1]!.onWrite()
  await vi.waitFor(() => { again(); expect(seen.asked.open).toBe(true) })
  expect([seen.asked.question!.title, /: \d+/.exec(seen.asked.question!.text)![0]]).toEqual(["Зняти дозвіл писати одразу?", ": 2"])
  seen.asked.onYes(false)
  await vi.waitFor(() => expect(allow).toHaveBeenCalledTimes(2))
  expect(allow.mock.calls[1]).toEqual([expect.objectContaining({ id: "b" }), false, false])
})

it("says that nothing is changed when the page with the question was left", async () => {
  const close = vi.fn(async () => 3)
  draw([chat("a", "2026-12-03")], undefined, undefined, close)
  seen.here = false; again()
  seen.items[0]!.onClose()
  await vi.waitFor(() => expect(toast.error).toHaveBeenCalledOnce())
  expect(vi.mocked(toast.error).mock.calls[0]![0]).toMatch(/^"a": не змінено, .* 3$/)
  again()
  expect(seen.asked.open).toBe(false)
})

it("tells the rows that the account needs a new login", () => {
  const needs = (session?: string) => { draw([chat("a", "2026-12-03")], { data: session && { session } } as StatusQuery); return seen.items[0]!.noLogin }
  expect(["revoked", "none", "ok", undefined].map(needs)).toEqual([true, true, false, false])
})

it("does not say that the list is loading while the account waits for a login", () => {
  const says = (session: string) => { draw([], { data: { session } } as StatusQuery); return /Список[^<]*/.exec(seen.html)?.[0] }
  expect(["none", "ok"].map(says)).toEqual(["Список зʼявиться після входу в Telegram.", "Список чатів ще завантажується з Telegram, це до кількох хвилин."])
})
