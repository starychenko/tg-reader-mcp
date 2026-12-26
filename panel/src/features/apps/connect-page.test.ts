// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider, QueryObserver, type QueryObserverOptions } from "@tanstack/react-query"
import { createElement, type ComponentProps } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import type { LoadError } from "@/components/load-error"
import type { AppQuestion } from "@/lib/api"
import { ConnectPage } from "./connect-page"

// As in load-errors.test.ts: the state lives outside, and every look at the page is a new drawing.
const page = vi.hoisted(() => ({
  state: [] as unknown[], at: 0, ask: undefined as unknown, settled: true, returns: 0, whats: [] as string[], notice: undefined as unknown,
  buttons: {} as Record<string, ComponentProps<"button"> & { busy: boolean }>,
}))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => {
    const i = page.at++
    if (!(i in page.state)) page.state[i] = first
    return [page.state[i], (next: unknown) => { page.state[i] = typeof next === "function" ? (next as (now: unknown) => unknown)(page.state[i]) : next }]
  },
}))
vi.mock(import("@tanstack/react-query"), async (original) => ({ ...await original(), useQuery: ((options: unknown) => (page.ask as (o: unknown) => unknown)(options)) as never }))
vi.mock("@/hooks/use-returns", () => ({ useReturns: () => page.returns }))
vi.mock("@/hooks/use-settled", () => ({ useSettled: (what: string) => { page.whats.push(what); return page.settled } }))
vi.mock("@/components/busy-button", () => ({
  BusyButton: (props: never) => { page.buttons[String((props as { children: unknown[] }).children.at(-1))] = props; return null },
}))
vi.mock("@/components/load-error", () => ({ LoadError: (props: { text: string }) => { page.notice = props; return props.text } }))

const QUERY = "?response_type=code&state=a%26b%2Bc", BACK = "https://chat.example/callback?code=c"
const question: AppQuestion = {
  id: "q1", name: "Чат", host: "chat.example", to: "chat.example", loopback: false, accounts: [{ title: "Робочий", writes: "off", direct: 0 }], closed: 0, chosen: null,
}
let sent: [path: string, body: unknown][], answers: (() => Response)[], went: string[], stop: () => void, client: QueryClient

beforeEach(() => {
  Object.assign(page, { state: [], settled: true, buttons: {}, notice: undefined })
  sent = []; answers = []; went = []; stop = () => {}
  client = new QueryClient({ defaultOptions: { queries: { retry: false, networkMode: "always" } } })
  let query: QueryObserver | undefined
  page.ask = (options: QueryObserverOptions) => {
    if (!query) { query = new QueryObserver(client, options); stop = query.subscribe(() => {}) }
    return { ...query.getCurrentResult() }
  }
  vi.stubGlobal("location", { search: QUERY, assign: (to: string) => { went.push(to) } })
  vi.stubGlobal("fetch", async (path: string, { body }: RequestInit) => { sent.push([path, JSON.parse(String(body))]); return answers.shift()!() })
})
afterEach(() => { stop(); vi.unstubAllGlobals() })

function draw() {
  Object.assign(page, { at: 0, buttons: {}, notice: undefined })
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(ConnectPage)))
  return { html, buttons: page.buttons, notice: page.notice as ComponentProps<typeof LoadError> | undefined }
}
const settled = () => vi.waitFor(() => { draw(); expect(client.isFetching()).toBe(0); return draw() })
const press = (name: string) => { (draw().buttons[name]!.onClick as () => void)() }

it("asks what the browser was sent with, as it is, and goes where the answer says", async () => {
  answers = [() => Response.json(question), () => Response.json({ to: BACK })]
  expect(Object.keys(draw().buttons)).toEqual([])
  const { html, buttons } = await settled()
  expect(sent).toEqual([["/api/apps/ask", { query: QUERY.slice(1) }]])
  expect(html).toMatch(/chat\.example<\/strong>.*називає себе &quot;Чат&quot;/)   // its site first: the name is only its word
  expect(Object.values(buttons).map((b) => b.busy)).toEqual([false, false])
  press("Підключити")
  expect(Object.values(draw().buttons).map((b) => b.busy)).toEqual([true, true])
  await vi.waitFor(() => expect(went).toEqual([BACK]))
  expect(sent[1]).toEqual(["/api/apps/answer", { id: "q1", allow: true }])
  expect(Object.values(draw().buttons).map((b) => b.busy)).toEqual([true, true])   // until the page is gone
})

it("tells the app of a no as well", async () => {
  answers = [() => Response.json(question), () => Response.json({ to: BACK })]
  await settled()
  press("Скасувати")
  await vi.waitFor(() => expect(went).toEqual([BACK]))
  expect(sent[1]).toEqual(["/api/apps/answer", { id: "q1", allow: false }])
})

it("takes no press in the first moment: the click before it was meant for the page of the app", async () => {
  answers = [() => Response.json(question)]
  page.settled = false
  expect(Object.values((await settled()).buttons).map((b) => b.busy)).toEqual([true, true])
  // nor in the first one after another window was closed over it: a site can do that between the two presses of a double one
  const before = page.whats.at(-1)
  page.returns++
  draw()
  expect(page.whats.at(-1)).not.toBe(before)
})

it("says what is wrong with the question and goes nowhere", async () => {
  answers = [() => Response.json({ error: "chat.example не відповідає" }, { status: 400 }), () => Response.json(question)]
  const { notice, buttons } = await settled()
  expect([notice?.text, Object.keys(buttons), went]).toEqual(["chat.example не відповідає", [], []])
  notice!.onRetry()
  expect(draw().notice).toMatchObject({ text: "chat.example не відповідає", busy: true })
  await vi.waitFor(() => expect(Object.keys(draw().buttons)).toHaveLength(2))
})

it("asks anew after an answer that was not taken", async () => {
  answers = [
    () => Response.json(question), () => Response.json({ error: "це чекало задовго" }, { status: 409 }),
    () => Response.json({ ...question, id: "q2" }), () => Response.json({ to: BACK }),
  ]
  await settled()
  press("Підключити")
  await vi.waitFor(() => expect(draw().notice?.text).toBe("це чекало задовго"))
  expect(went).toEqual([])
  draw().notice!.onRetry()
  await vi.waitFor(() => expect(Object.values(draw().buttons).map((b) => b.busy)).toEqual([false, false]))
  press("Підключити")
  await vi.waitFor(() => expect(went).toEqual([BACK]))
  expect(sent[3]).toEqual(["/api/apps/answer", { id: "q2", allow: true }])
})
