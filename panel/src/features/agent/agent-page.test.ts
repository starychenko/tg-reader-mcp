// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import { AgentPage } from "./agent-page"

const page = vi.hoisted(() => ({ returns: 0, settled: "", stills: [] as unknown[] }))
vi.mock("@/components/page", () => ({ Page: ({ children }: { children: ReactNode }) => children }))
vi.mock("@/hooks/use-returns", () => ({ useReturns: () => page.returns }))
vi.mock("@/hooks/use-settled", () => ({ useSettled: (what: string) => { page.settled ||= what; return page.settled === what } }))
vi.mock("@/hooks/use-answer", () => ({ useAnswer: () => ({ data: { apps: [] }, error: null }) }))
vi.mock("@/features/apps/apps-section", () => ({ AppsSection: () => null }))
vi.mock("./journal-section", () => ({ JournalSection: () => null }))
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
