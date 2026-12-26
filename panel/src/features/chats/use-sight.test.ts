// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { toast } from "sonner"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import type { AccountsState } from "@/features/accounts/use-accounts"
import type { Chat, Opens } from "@/lib/api"
import { useSight } from "./use-sight"

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
const page = vi.hoisted(() => ({ current: true }))
vi.mock("@/hooks/use-shown", () => ({ useShown: () => page }))

// The state lives outside, as in use-draft.test.ts, and every look at the hook is a new drawing; `leave` is what runs when Activity hides the page.
const state = vi.hoisted(() => ({ values: [] as unknown[], at: 0, leave: [] as unknown[] }))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => {
    const i = state.at++
    if (!(i in state.values)) state.values[i] = first
    return [state.values[i], (next: unknown) => { state.values[i] = typeof next === "function" ? (next as (now: unknown) => unknown)(state.values[i]) : next }]
  },
  useEffect: (run: () => unknown) => { state.leave.push(run()) },
}))

const NONE: Opens = { n: 0, by_agent: 0, chats: [] }, SOME: Opens = { n: 2, by_agent: 1, chats: [{ id: "1", title: "Склад", by_agent: true }, { id: "2", title: "Дім", by_agent: false }] }
const chat = (c: Partial<Chat>) => ({ closed: false, gone: false, direct: false, chosen: false, by_folder: null, ...c }) as Chat
const accounts = (...titles: string[]) => ({ current: "1", list: titles.map((title, i) => ({ id: i + 1, title })), several: titles.length > 1 }) as AccountsState
let sent: string[], opens: Opens, refuse: string, hold: Promise<void> | undefined, off: number, others: Chat[]

beforeEach(() => {
  Object.assign(state, { values: [], leave: [] })
  sent = []; opens = NONE; refuse = ""; hold = undefined; off = 0; others = []; page.current = true
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    sent.push(init?.body ? `${decodeURIComponent(url)} ${String(init.body)}` : decodeURIComponent(url))
    await hold
    if (refuse && url.includes(refuse)) return Response.json({ error: "не зараз" }, { status: 503 })
    return Response.json(url === "/api/accounts" ? [{ id: 1, title: "Робочий" }, { id: 2, title: "Крамниця" }] : url.includes("/opens") ? opens : url.startsWith("/api/chats") ? { chats: others } : { ok: true, direct_off: off })
  })
})
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks() })

function now(chats: Chat[] = [], of = accounts("Робочий")) {
  let sight: ReturnType<typeof useSight> | undefined
  state.at = 0
  const Probe = () => { sight = useSight(of, chats, vi.fn()); return null }
  renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(Probe)))
  return sight!
}
const said = (f: typeof toast.error) => vi.mocked(f).mock.calls.map(([text]) => String(text))

it("shows the names before a folder is chosen, and chooses it only after the yes", async () => {
  opens = SOME
  await now().take({ folder: "Дім & сад", on: true })
  expect(sent).toEqual(["/api/sight/opens?folder=Дім & сад&account=1"])
  expect(now().asking).toMatchObject({ open: true, opens: SOME, question: { title: 'Показати агентові папку "Дім & сад"?' } })
  now().yes()
  await vi.waitFor(() => expect(said(toast.success)).toEqual(['Папку "Дім & сад" показано агентові']))
  expect(sent.slice(1)).toEqual(['/api/sight/folder?account=1 {"name":"Дім & сад","on":true}'])
})

it("changes nothing after a no, and answers no when the page is left", async () => {
  opens = SOME
  await now().take({ folder: "Дім", on: true })
  now().no()
  expect(now().asking?.open).toBe(false)
  await now().take({ folder: "Дім", on: true })
  expect(now().asking?.open).toBe(true)
  for (const f of state.leave) (f as undefined | (() => void))?.()
  expect(now().asking?.open).toBe(false)
  page.current = false
  await now().take({ folder: "Дім", on: true })   // left before the answer
  expect([now().asking?.open, sent.filter((s) => s.includes("{"))]).toEqual([false, []])
})

it("does not ask when a folder shows nothing more, or is taken off", async () => {
  await now().take({ folder: "Дім", on: true })
  await now().take({ folder: "Дім", on: false })
  expect(sent).toEqual(["/api/sight/opens?folder=Дім&account=1", '/api/sight/folder?account=1 {"name":"Дім","on":true}', '/api/sight/folder?account=1 {"name":"Дім","on":false}'])
  expect([now().asking, said(toast.success)[1]]).toEqual([null, 'Папку "Дім" агентові більше не показано'])
})

it("turns the mode on at once when nothing was chosen before, and tells of a permission lost all the same", async () => {
  off = 2
  await now().take({ folder: null, on: true })
  expect(sent).toEqual(["/api/sight/opens?account=1", '/api/sight?account=1 {"only":true}'])
  expect(said(toast.success)[0]).toMatch(/^Тепер агент бачить лише вибране\. Дозвіл писати одразу знято, чатів: 2\. .*сам не повернеться/)
})

it("asks before the mode is turned on when something is chosen in any account, or a permission to write at once would be lost", async () => {
  opens = SOME
  await now([], accounts("Робочий", "Крамниця")).take({ folder: null, on: true })
  expect(sent).toEqual(["/api/chats?account=2", "/api/sight/opens?account=1", "/api/sight/opens?account=2"])
  expect(now().asking?.opens).toMatchObject({ n: 4, by_agent: 2 })
  opens = NONE; others = [chat({ direct: true })]
  await now([chat({ direct: true })], accounts("Робочий", "Крамниця")).take({ folder: null, on: true })
  expect(now().asking).toMatchObject({ open: true, question: { text: expect.stringMatching(/сховаються: 2/) as string } })
  expect(sent.filter((s) => s.includes("{"))).toEqual([])
})

it("counts the chats of all the accounts before they are shown", async () => {
  others = [chat({}), chat({ closed: true })]
  await now([chat({})], accounts("Робочий", "Крамниця")).take({ folder: null, on: false })
  expect(now().asking?.question.text).toMatch(/^Агент бачитиме 2 чати в усіх твоїх акаунтах/)
})

it("asks for the accounts when the page did not get them: without a look into each nothing is hidden or shown", async () => {
  const lost = { ...accounts("Робочий"), list: undefined, several: false } as AccountsState
  opens = SOME; others = [chat({ direct: true })]
  await now([chat({})], lost).take({ folder: null, on: true })
  expect(sent.slice(0, 1).concat(sent.filter((s) => s.includes("{")))).toEqual(["/api/accounts"])
  expect(now().asking).toMatchObject({ open: true, opens: { n: 4 }, question: { text: expect.stringMatching(/сховаються: 1/) as string } })
  now().no()
  await now([chat({})], lost).take({ folder: null, on: false })
  expect(now().asking?.question.text).toMatch(/^Агент бачитиме 2 чати в усіх твоїх акаунтах/)
  Object.assign(state, { values: [] }); refuse = "/api/accounts"
  await now([chat({})], lost).take({ folder: null, on: true })
  expect([now().asking, sent.filter((s) => s.includes("{")), said(toast.error)]).toEqual([null, [], ["Не вийшло: не зараз"]])
})

it("asks before all the chats are shown, and says how many there are", async () => {
  await now([chat({}), chat({}), chat({ closed: true }), chat({ gone: true })]).take({ folder: null, on: false })
  expect([sent, now().asking?.question.text]).toEqual([[], expect.stringMatching(/^Агент бачитиме 2 чати: усі, крім закритих/)])
  now().yes()
  await vi.waitFor(() => expect(sent).toEqual(['/api/sight?account=1 {"only":false}']))
})

it("does one thing at a time, and shows it while it is being done", async () => {
  let go = () => {}
  hold = new Promise((resolve) => { go = resolve })
  const first = now().take({ folder: "Дім", on: false })
  expect(now().doing).toEqual({ folder: "Дім", on: false })
  await now().take({ folder: "Робота", on: false })
  go(); await first
  expect([sent.length, now().doing]).toEqual([1, null])
})

it("shows nothing to the agent when it could not find out what that would be", async () => {
  refuse = "/opens"
  await now().take({ folder: "Дім", on: true })
  await now().take({ folder: null, on: true })
  expect([sent.filter((s) => s.includes("{")), said(toast.error), now().doing, now().asking]).toEqual([[], ["Не вийшло: не зараз", "Не вийшло: не зараз"], null, null])
})
