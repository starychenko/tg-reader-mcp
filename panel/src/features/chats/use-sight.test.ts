// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { toast } from "sonner"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import type { Question } from "@/components/confirm-dialog"
import type { AccountsState } from "@/features/accounts/use-accounts"
import type { Ask } from "@/hooks/use-ask"
import type { Chat, Opens } from "@/lib/api"
import { useSight } from "./use-sight"

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

// The state lives outside, as in use-draft.test.ts, and every look at the hook is a new drawing.
const state = vi.hoisted(() => ({ values: [] as unknown[], at: 0 }))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => {
    const i = state.at++
    if (!(i in state.values)) state.values[i] = first
    return [state.values[i], (next: unknown) => { state.values[i] = typeof next === "function" ? (next as (now: unknown) => unknown)(state.values[i]) : next }]
  },
}))

const NONE: Opens = { n: 0, by_agent: 0, scheduled: 0, chats: [] }, SOME: Opens = { n: 2, by_agent: 1, scheduled: 0, chats: [{ id: "1", title: "Склад", by_agent: true }, { id: "2", title: "Дім", by_agent: false }] }
const chat = (c: Partial<Chat>) => ({ closed: false, gone: false, direct: false, chosen: false, by_folder: null, ...c }) as Chat
const accounts = (...titles: string[]) => ({ current: "1", list: titles.map((title, i) => ({ id: i + 1, title })), several: titles.length > 1 }) as AccountsState
let sent: string[], opens: Opens, refuse: string, hold: Promise<void> | undefined, off: number, others: Chat[], ahead: number
const ask = vi.fn<Ask>()

beforeEach(() => {
  Object.assign(state, { values: [] })
  sent = []; opens = NONE; refuse = ""; hold = undefined; off = 0; others = []; ahead = 0
  ask.mockResolvedValue(undefined)
  vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
    sent.push(init?.body ? `${decodeURIComponent(url)} ${String(init.body)}` : decodeURIComponent(url))
    await hold
    if (ahead && init?.body && !String(init.body).includes("cancel")) return Response.json({ error: "", scheduled: ahead }, { status: 409 })
    if (refuse && url.includes(refuse)) return Response.json({ error: "не зараз" }, { status: 503 })
    return Response.json(url === "/api/accounts" ? [{ id: 1, title: "Робочий" }, { id: 2, title: "Крамниця" }] : url.includes("/opens") ? opens : url.startsWith("/api/chats") ? { chats: others } : { ok: true, direct_off: off })
  })
})
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks() })

function now(chats: Chat[] = [], of = accounts("Робочий")) {
  let sight: ReturnType<typeof useSight> | undefined
  state.at = 0
  const Probe = () => { sight = useSight(of, chats, ask, ({ n }) => `names: ${n}`); return null }
  renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(Probe)))
  return sight!
}
const said = (f: typeof toast.error) => vi.mocked(f).mock.calls.map(([text]) => String(text))
const asked = () => ask.mock.calls.map(([question]) => question)
const done = () => sent.filter((s) => s.includes("{"))

it("shows the names before a folder is chosen, and chooses it only after the yes", async () => {
  opens = SOME
  ask.mockImplementationOnce(async () => { expect(done()).toEqual([]); return undefined })
  await now().take({ folder: "Дім & сад", on: true })
  expect(asked()).toEqual([expect.objectContaining({ title: 'Показати агентові папку "Дім & сад"?', more: "names: 2" })])
  expect(sent).toEqual(["/api/sight/opens?folder=Дім & сад&account=1", '/api/sight/folder?account=1 {"name":"Дім & сад","on":true}'])
  expect(said(toast.success)).toEqual(['Папку "Дім & сад" показано агентові'])
})

it("changes nothing after a no", async () => {
  opens = SOME
  ask.mockResolvedValue(null)
  for (const step of [{ folder: "Дім", on: true }, { folder: null, on: true }, { folder: null, on: false }]) await now().take(step)
  expect([asked().length, done(), said(toast.success), now().doing]).toEqual([3, [], [], null])
})

it("does not ask when a folder shows nothing more, or is taken off", async () => {
  await now().take({ folder: "Дім", on: true })
  await now().take({ folder: "Дім", on: false })
  expect(sent).toEqual(["/api/sight/opens?folder=Дім&account=1", '/api/sight/folder?account=1 {"name":"Дім","on":true}', '/api/sight/folder?account=1 {"name":"Дім","on":false}'])
  expect([asked(), said(toast.success)[1]]).toEqual([[], 'Папку "Дім" агентові більше не показано'])
})

it("asks what to do with scheduled messages before a folder is taken off, and sends the answer", async () => {
  ahead = 2
  for (const cancel of [true, null]) {
    ask.mockReset(); sent = []
    ask.mockResolvedValue(cancel)
    await now().take({ folder: "Дім", on: false })
    expect(asked()).toEqual([expect.objectContaining({ title: 'Сховати папку "Дім" від агента?', tick: "Скасувати ці повідомлення" })])
    expect(done()).toEqual(['{"name":"Дім","on":false}', ...(cancel ? ['{"name":"Дім","on":false,"cancel":true}'] : [])].map((body) => `/api/sight/folder?account=1 ${body}`))
  }
  expect([said(toast.success).length, said(toast.error)]).toEqual([1, []])
})

it("asks of the scheduled messages in the question of the mode, once for both", async () => {
  opens = { ...SOME, scheduled: 3 }; ahead = 3
  ask.mockResolvedValue(false)
  await now().take({ folder: null, on: true })
  expect(asked()).toEqual([expect.objectContaining({ title: "Показувати агентові лише вибране?", more: "names: 2", tick: "Скасувати відкладені повідомлення", text: expect.stringMatching(/^Агент бачитиме 2 чати[^]*\n\n.*не надіслано: 3\./) as string })])
  expect(done()).toEqual(['/api/sight?account=1 {"only":true,"cancel":false}'])
  // nothing else to ask of
  ask.mockClear(); sent = []; opens = { ...NONE, scheduled: 1 }
  await now().take({ folder: null, on: true })
  expect([asked().length, done().length]).toEqual([1, 1])
})

it("asks once more only when messages were scheduled after the first question, and only after a yes to that", async () => {
  opens = SOME; ahead = 1
  ask.mockResolvedValueOnce(undefined).mockResolvedValueOnce(true)
  await now().take({ folder: null, on: true })
  expect(asked().map((q: Question) => !!q.tick)).toEqual([false, true])
  expect(done()).toEqual(['/api/sight?account=1 {"only":true}', '/api/sight?account=1 {"only":true,"cancel":true}'])
  ask.mockReset(); sent = []
  ask.mockResolvedValueOnce(null)
  await now().take({ folder: null, on: true })
  expect([asked().length, done()]).toEqual([1, []])
})

it("turns the mode on at once when nothing was chosen before, and tells of a permission lost all the same", async () => {
  off = 2
  await now().take({ folder: null, on: true })
  expect(sent).toEqual(["/api/sight/opens?account=1", '/api/sight?account=1 {"only":true}'])
  expect(said(toast.success)[0]).toMatch(/^Тепер агент бачить лише вибране\. Дозвіл писати одразу знято, чатів: 2\. .*сам не повернеться/)
})

it("asks before the mode is turned on when something is chosen in any account, or a permission to write at once would be lost", async () => {
  opens = { ...SOME, scheduled: 1 }
  ask.mockResolvedValue(null)
  await now([], accounts("Робочий", "Крамниця")).take({ folder: null, on: true })
  expect(sent).toEqual(["/api/chats?account=2", "/api/sight/opens?account=1", "/api/sight/opens?account=2"])
  expect(asked()[0]).toMatchObject({ more: "names: 4", text: expect.stringMatching(/позначені \(2\).*\n\n.*не надіслано: 2\./) as string })
  opens = NONE; others = [chat({ direct: true })]
  await now([chat({ direct: true })], accounts("Робочий", "Крамниця")).take({ folder: null, on: true })
  expect(asked()[1]!.text).toMatch(/сховаються: 2/)
  others = [chat({ wakes: true })]   // nor may a chat stop waking apps without a word
  await now([], accounts("Робочий", "Крамниця")).take({ folder: null, on: true })
  expect(asked()[2]!.text).toMatch(/Будити застосунки дозволено чатам, які сховаються: 1/)
  expect(done()).toEqual([])
})

it("counts the chats of all the accounts before they are shown", async () => {
  others = [chat({}), chat({ closed: true })]
  await now([chat({})], accounts("Робочий", "Крамниця")).take({ folder: null, on: false })
  expect(asked()[0]!.text).toMatch(/^Агент бачитиме 2 чати в усіх твоїх акаунтах/)
})

it("asks for the accounts when the page did not get them: without a look into each nothing is hidden or shown", async () => {
  const lost = { ...accounts("Робочий"), list: undefined, several: false } as AccountsState
  opens = SOME; others = [chat({ direct: true })]
  ask.mockResolvedValue(null)
  await now([chat({})], lost).take({ folder: null, on: true })
  expect(sent.slice(0, 1).concat(done())).toEqual(["/api/accounts"])
  expect(asked()[0]).toMatchObject({ more: "names: 4", text: expect.stringMatching(/сховаються: 1/) as string })
  await now([chat({})], lost).take({ folder: null, on: false })
  expect(asked()[1]!.text).toMatch(/^Агент бачитиме 2 чати в усіх твоїх акаунтах/)
  refuse = "/api/accounts"
  await now([chat({})], lost).take({ folder: null, on: true })
  expect([asked().length, done(), said(toast.error)]).toEqual([2, [], ["Не вийшло: не зараз"]])
})

it("asks before all the chats are shown, and says how many there are", async () => {
  await now([chat({}), chat({}), chat({ closed: true }), chat({ gone: true })]).take({ folder: null, on: false })
  expect([sent, asked()[0]!.text]).toEqual([['/api/sight?account=1 {"only":false}'], expect.stringMatching(/^Агент бачитиме 2 чати: усі, крім закритих/)])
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
  expect([done(), said(toast.error), now().doing, asked()]).toEqual([[], ["Не вийшло: не зараз", "Не вийшло: не зараз"], null, []])
})
