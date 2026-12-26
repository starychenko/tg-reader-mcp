// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { toast } from "sonner"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import type { AgentRequest, AgentWork, JournalEntry } from "@/lib/api"
import { useAgentActions, type AgentActions } from "./use-agent-actions"

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

// As in use-draft.test.ts: the state lives outside, and every look at the hook is a new drawing.
const state = vi.hoisted(() => ({ values: [] as unknown[], at: 0 }))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => {
    const i = state.at++
    if (!(i in state.values)) state.values[i] = first
    return [state.values[i], (next: unknown) => { state.values[i] = typeof next === "function" ? (next as (now: unknown) => unknown)(state.values[i]) : next }]
  },
}))

const KEY = ["agent", "2"]
const request = { id: 7, status: "waiting", result: "", decided_at: null } as AgentRequest, entry = { id: 5, undone: false, can_undo: true } as JournalEntry
let client: QueryClient, sent: [url: string, body: unknown][], answer: (data: object, status?: number) => void

beforeEach(() => {
  state.values = []; sent = []
  client = new QueryClient({ defaultOptions: { queries: { retry: false, networkMode: "always" } } })
  client.setQueryData<AgentWork>(KEY, { requests: [request, { ...request, id: 8 }], journal: [entry] })
  vi.stubGlobal("fetch", (url: string, { body }: RequestInit) => {
    sent.push([url, JSON.parse(String(body))])
    return new Promise((resolve) => { answer = (data, status = 200) => resolve(Response.json(data, { status })) })
  })
})
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks() })

function now() {
  let actions: AgentActions | undefined
  const Probe = () => { actions = useAgentActions("2"); return null }
  state.at = 0
  renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(Probe)))
  return actions!
}
const work = () => client.getQueryData<AgentWork>(KEY)!
const said = (f: typeof toast.error) => vi.mocked(f).mock.calls.map(([text]) => text)

it("sends the answer to its own request and shows at once what the server made of it", async () => {
  const done = now().answer(request, true)
  expect([sent, now().answering.has(7), now().answering.has(8)]).toEqual([[["/api/requests/7?account=2", { approve: true }]], true, false])
  answer({ ok: true, status: "failed", result: "налаштування відтоді змінилось" })
  await done
  expect(work().requests.map((r) => [r.status, r.result, r.decided_at != null])).toEqual([["failed", "налаштування відтоді змінилось", true], ["waiting", "", false]])
  expect([now().answering.size, said(toast.error)]).toEqual([0, []])
  const no = now().answer({ ...request, id: 8 }, false)
  answer({ ok: true, status: "declined" })
  await no
  expect([sent[1], work().requests[1]!.status]).toEqual([["/api/requests/8?account=2", { approve: false }], "declined"])
})

it("does not let a list asked for before the answer bring the buttons back", async () => {
  let late: (data: AgentWork) => void = () => {}
  const before = work(), stop = new QueryObserver(client, { queryKey: KEY, queryFn: () => new Promise<AgentWork>((ok) => { late = ok }) }).subscribe(() => {})
  const done = now().answer(request, true)
  await vi.waitFor(() => expect(sent).toHaveLength(1))
  const old = late
  answer({ ok: true, status: "approved" })
  await vi.waitFor(() => expect(work().requests[0]!.status).toBe("approved"))
  old(before)
  await done
  await new Promise((r) => setTimeout(r))
  expect(work().requests[0]!.status).toBe("approved")
  stop()
})

it("says why an answer was not taken, and asks how things stand before the buttons work again", async () => {
  let load: () => void = () => {}
  const stop = new QueryObserver(client, { queryKey: KEY, staleTime: Infinity, queryFn: () => new Promise<AgentWork>((ok) => { load = () => ok(work()) }) }).subscribe(() => {})
  const done = now().answer(request, true)
  answer({ error: "на цей запит уже відповіли" }, 409)
  await vi.waitFor(() => expect(said(toast.error)).toEqual(["Запит r7: не підтверджено, на цей запит уже відповіли"]))
  expect(now().answering.has(7)).toBe(true)
  load()
  await done
  expect(now().answering.has(7)).toBe(false)
  stop()
})

it("does not know after a lost answer whether the request is confirmed", async () => {
  vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")))
  await now().answer(request, false)
  expect(said(toast.error)[0]).toMatch(/^Запит r7: невідомо, чи відхилено/)
})

it("undoes a change once", async () => {
  const done = now().undo(entry)
  expect([sent, now().undoing.has(5)]).toEqual([[["/api/journal/5/undo?account=2", {}]], true])
  answer({ ok: true })
  expect(await done).toBeNull()
  expect([work().journal[0], said(toast.success), now().undoing.size]).toEqual([{ ...entry, undone: true, can_undo: false }, ["Зміну #5 скасовано"], 0])
})

it("tells what a chat has lost with it, closed or no longer saved again, and for longer", async () => {
  const done = now().undo(entry)
  answer({ ok: true, direct_off: 1, wake_off: 1 })
  await done
  expect(vi.mocked(toast.success).mock.calls).toEqual([["Зміну #5 скасовано. Дозвіл писати одразу знято, чатів: 1. Дозвіл будити застосунки знято, чатів: 1. "
    + "Дозвіл сам не повернеться, його треба дати ще раз", { duration: 15_000 }]])
})

it("does not call a change in Telegram undone before the collector has undone it, and asks for its request at once", async () => {
  const going = { ...request, id: 9, kind: "undo", status: "approved", change: 5, text: "Скасувати зміну #5: Telegram" } as AgentRequest
  let load: () => void = () => {}
  const stop = new QueryObserver(client, { queryKey: KEY, staleTime: Infinity, queryFn: () => new Promise<AgentWork>((ok) => { load = () => ok({ requests: [going], journal: [entry] }) }) }).subscribe(() => {})
  const done = now().undo(entry)
  answer({ ok: true, pending: true })
  await vi.waitFor(() => expect(said(toast.success)).toEqual(["Зміна #5: скасовується в Telegram"]))
  expect([work().journal[0], now().undoing.has(5)]).toEqual([entry, true])   // the button works again only when the page knows of the request
  load()
  await done
  expect([work().requests, work().journal[0]!.undone, now().undoing.size]).toEqual([[going], false, 0])
  stop()
})

it("asks what to do with scheduled messages when the change undone was the opening of a chat", async () => {
  const asked = now().undo(entry), text = "відкладено агентом і ще не надіслано: 3"
  answer({ error: text, scheduled: 3 }, 409)
  expect([await asked, said(toast.error), now().undoing.size]).toEqual([{ text, deletes: false, scheduled: 3 }, [], 0])
  const done = now().undo(entry, true, false)
  answer({ ok: true })
  expect([await done, sent[1]![1]]).toEqual([null, { sure: true, cancel: false }])
})

it("deletes stored data or opens a chat only after a yes", async () => {
  for (const [text, deletes] of [["агенти знову бачитимуть чат: Рада", false], ["це видалить частину збереженого: Файли", true]] as const) {
    sent.length = 0
    const asked = now().undo(entry)
    answer({ error: text, sure: true, ...(deletes && { deletes }) }, 409)
    expect([await asked, said(toast.error), now().undoing.size]).toEqual([{ text, deletes, scheduled: 0 }, [], 0])
  }
  const done = now().undo(entry, true)
  answer({ ok: true })
  await done
  expect(sent.map(([, body]) => body)).toEqual([{}, { sure: true }])
  const refused = now().undo(entry, true)
  answer({ error: "відтоді це вже змінилось ще раз" }, 409)
  expect([await refused, said(toast.error)]).toEqual([null, ["Зміна #5: не скасовано, відтоді це вже змінилось ще раз"]])
})
