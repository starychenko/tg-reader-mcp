// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import { AgentPage } from "./agent-page"

const page = vi.hoisted(() => ({ returns: 0, settled: [] as string[], at: 0, stills: [] as unknown[], apps: undefined as unknown[] | undefined, rows: [] as unknown[] }))
vi.mock("@/components/page", () => ({ Page: ({ children }: { children: ReactNode }) => children }))
vi.mock("@/hooks/use-returns", () => ({ useReturns: () => page.returns }))
vi.mock("@/hooks/use-settled", () => ({ useSettled: (what: string) => (page.settled[page.at++ % 2] ??= what) === what }))   // of the cards, then of the rows
vi.mock("@/hooks/use-answer", () => ({ useAnswer: () => ({ data: page.apps && { apps: page.apps }, error: null }) }))
vi.mock("@/features/apps/apps-section", () => ({ AppsSection: () => "the apps" }))
vi.mock("@/features/accounts/no-account", () => ({ NoAccount: () => "no account, " }))
vi.mock("./journal-section", () => ({ JournalSection: ({ still }: { still: boolean }) => { page.rows.push(still); return null } }))
vi.mock("./use-agent-actions", () => ({ useAgentActions: () => ({ answering: new Set() }) }))
vi.mock("./use-agent", () => ({ useAgent: () => ({ data: { requests: [{ id: 7, status: "waiting", result: "", at: new Date().toISOString() }], journal: [] }, error: null }) }))
vi.mock("./request-card", () => ({ cardId: String, RequestCard: ({ busy }: { busy: boolean }) => { page.stills.push(busy); return null } }))

it("takes no yes right after another window over the page has closed", () => {
  const draw = () => {
    Object.assign(page, { stills: [] })
    renderToStaticMarkup(createElement(AgentPage, { accounts: { current: 1, own: true, list: [] } as never, onConnect: () => {} }))
    return page.stills.at(-1)
  }
  expect(draw()).toBe(false)
  page.returns++
  expect(draw()).toBe(true)
})

it("shows the connected apps without any account too: they can still read what was saved", () => {
  expect(renderToStaticMarkup(createElement(AgentPage, { accounts: { current: null, own: false, list: [] } as never, onConnect: () => {} }))).toMatch(/no account, the apps/)
})

it("takes no press in the journal right after the apps above it have grown or shrunk", () => {
  const drawn = (apps?: unknown[]) => {
    page.apps = apps
    renderToStaticMarkup(createElement(AgentPage, { accounts: { current: 1, own: true, list: [] } as never, onConnect: () => {} }))
    return page.rows.at(-1)
  }
  const draw = (...subscriptions: unknown[]) => drawn([{ id: 1, subscriptions }])
  const one = { all: true, chats: [{}], host: null, until: "2026-12-27T08:00:00Z", error: "" }
  Object.assign(page, { settled: [] })
  expect([draw(one), draw({ ...one, until: "2026-12-28T08:00:00Z" }), draw(one, one), draw({ ...one, error: "x" }), draw({ ...one, host: "x" }), draw({ ...one, chats: [] })])
    .toEqual([false, false, true, true, true, true])
  Object.assign(page, { settled: [] })
  expect([drawn(), drawn([]), draw()]).toEqual([false, true, true])   // nobody is connected: the address for the apps takes a place too
})
