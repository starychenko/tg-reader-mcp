// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import type { AgentRequest } from "@/lib/api"
import { RequestCard } from "./request-card"

const request: AgentRequest = {
  id: 7, change: null, kind: "send", status: "waiting", result: "", late: false, decided_by: null, text: 'Написати в "Команда"', file: { name: "ціни.csv", size: "48 КБ" },
  at: "2026-12-25T10:00:00Z", decided_at: null, account: null,
}
const card = (r: Partial<AgentRequest>) => renderToStaticMarkup(createElement(RequestCard, { request: { ...request, ...r }, busy: false, onAnswer: vi.fn() }))

it("calls the request as the agent does, so that it is not taken for a change of that number", () => {
  expect(card({})).toContain(">r7, ")
  expect(card({})).toContain("Підтвердити запит r7")
  expect(card({})).not.toContain("#7")
})

it("gives the file of a message to look at while the request waits, and only names it afterwards", () => {
  const link = /<a href="([^"]+)" download="([^"]+)" aria-label="([^"]+)"/.exec(card({}))
  expect(link?.slice(1)).toEqual(["/api/requests/7/file", "ціни.csv", "Завантажити файл: ціни.csv, 48 КБ"])
  for (const r of [{ status: "approved" }, { status: "done" }, { status: "declined" }, { late: true }] as const) {
    expect(card(r)).toContain("ціни.csv, <span")
    expect(card(r)).not.toContain("<a ")
  }
  expect(card({ file: null })).not.toMatch(/<a |ціни/)
})
