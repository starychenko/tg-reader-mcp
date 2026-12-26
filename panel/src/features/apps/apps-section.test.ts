// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createElement, type ComponentProps } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { toast } from "sonner"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import type { ConfirmDialog } from "@/components/confirm-dialog"
import type { Apps, AppSubscription, ConnectedApp } from "@/lib/api"
import { AppsSection, wokenBy } from "./apps-section"

const page = vi.hoisted(() => ({ state: [] as unknown[], at: 0, press: [] as (() => void)[], dialog: undefined as unknown }))
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => {
    const i = page.at++
    if (!(i in page.state)) page.state[i] = first
    return [page.state[i], (next: unknown) => { page.state[i] = typeof next === "function" ? (next as (now: unknown) => unknown)(page.state[i]) : next }]
  },
}))
vi.mock("@/lib/keep-focus", () => ({ keepFocus: vi.fn() }))
vi.mock("@/lib/return-focus", () => ({ useReturnFocus: () => ({ remember: vi.fn(), onCloseAutoFocus: vi.fn() }) }))
vi.mock(import("@/components/busy-button"), async (original) => {
  const { BusyButton } = await original()
  return { BusyButton: (props) => { page.press.push(props.onClick as () => void); return BusyButton(props) } }
})
vi.mock("@/components/confirm-dialog", () => ({ ConfirmDialog: (props: unknown) => { page.dialog = props; return null } }))

const app: ConnectedApp = { id: 7, host: "chat.example", name: "Чат", connected_at: "2026-12-24T10:00:00Z", used_at: "2026-12-25T10:00:00Z", subscriptions: [] }
const some: Apps = { on: true, url: "https://mcp.example.com/mcp", apps: [{ ...app, id: 8, host: "code.example" }, app] }
let client: QueryClient, sent: string[]
beforeEach(() => { page.state = []; sent = []; client = new QueryClient() })
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks() })

function draw(data: Apps | undefined, error: Error | null = null) {
  Object.assign(page, { at: 0, press: [], dialog: undefined })
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(AppsSection, { data, error, busy: false, onRetry: vi.fn() })))
  return { html, press: page.press, dialog: page.dialog as ComponentProps<typeof ConfirmDialog> }
}

it("is not there while the server has no address for apps, nor before it is known", () => {
  expect([draw(undefined).html, draw({ on: false, url: "/mcp", apps: [] }).html]).toEqual(["", ""])
})

it("lists who is connected and since when, and with nobody the address to give to an app", () => {
  const { html } = draw(some)
  expect(html.match(/<li/g)).toHaveLength(2)
  expect(html).toMatch(/chat\.example<\/span>.*Чат.*підключено 24\.12, 12:00.*востаннє 25\.12, 12:00/)
  expect(html).not.toContain(some.url)
  expect(draw({ ...some, apps: [] }).html).toContain(some.url)
  expect(draw(undefined, new Error("база не відповідає")).html).toContain("база не відповідає")
})

it("tells under an app what wakes it, where that is told, until when and what went wrong, and nothing where nothing does", () => {
  const sub: AppSubscription = { all: false, chats: [{ title: "Склад", account: null }], host: null, until: "2026-12-27T08:00:00Z", error: "" }
  const { html } = draw({ ...some, apps: [app, { ...app, id: 8, subscriptions: [sub, { ...sub, all: true, host: "hooks.example", error: "сайт не відповідає вчасно" }] }] })
  const [none, both] = html.split("востаннє").slice(1)
  expect(none).not.toMatch(/будить|підписка|<ul/i)
  const [one, other] = both!.split("<li").slice(1)
  expect(one).toMatch(/Його будить &quot;Склад&quot;.*підписка до 27\.12, 10:00/)
  expect(one).not.toMatch(/інший сайт|помилка/)
  expect(other).toMatch(/кожен чат, якому це дозволено, зараз 1: .*події йдуть на інший сайт: hooks\.example.*остання помилка: сайт не відповідає вчасно/)
  // the chat may be taken back after the app has asked for it; a private chat has one id in two accounts
  expect([{ ...sub, chats: [] }, { ...sub, all: true, chats: [] }].map(wokenBy)).toEqual([
    "Чат, про який він попросив, більше не будить застосунків", "Зараз його не будить жоден чат: дозволити це можна в меню біля чату"])
  expect(wokenBy({ ...sub, chats: ["Робочий", "Крамниця"].map((account) => ({ title: "Іван", account })) })).toBe('Його будить "Іван" (Робочий), "Іван" (Крамниця)')
  // hundreds of them are a few lines until the rest is asked for
  const many = draw({ ...some, apps: [{ ...app, subscriptions: [{ ...sub, all: true, chats: Array.from({ length: 300 }, (_, i) => ({ title: `Чат ${i}`, account: null })) }] }] }).html
  expect([many.includes("зараз 300:"), many.includes("line-clamp-4"), many.includes("Показати повністю")]).toEqual([true, true, true])
})

it("revokes the very app it has asked about, and only after a yes", async () => {
  let answer: Response
  vi.stubGlobal("fetch", async (path: string) => { sent.push(path); return answer })
  draw(some).press[1]!()
  const { dialog } = draw(some)
  expect([dialog.open, dialog.question?.title, sent]).toEqual([true, "Відкликати доступ chat.example?", []])
  dialog.onClose()
  expect([draw(some).dialog.open, sent]).toEqual([false, []])
  draw(some).press[1]!()
  answer = Response.json({ ok: true })
  draw(some).dialog.onYes(true)
  await vi.waitFor(() => expect(toast.success).toHaveBeenCalledWith("chat.example: відкликано"))
  expect(sent).toEqual(["/api/apps/7/revoke"])
  answer = Response.json({ error: "база не відповідає" }, { status: 503 })
  draw(some).dialog.onYes(true)
  await vi.waitFor(() => expect(vi.mocked(toast.error).mock.calls[0]?.[0]).toBe("chat.example: не відкликано, база не відповідає"))
})
