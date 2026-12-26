// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryObserver } from "@tanstack/react-query"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import type { Page } from "./use-page"
import { keepFresh } from "./use-refresh"

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { vi.useRealTimers() })

/** A panel somebody left open: what it asked for in five minutes. */
async function asked({ page = "chats", hidden = false, inRows = false, window: shown }: { page?: Page; hidden?: boolean; inRows?: boolean; window?: boolean }, every = 0) {
  const n: Record<string, number> = { status: 0, accounts: 0, chats: 0, people: 0 }, listeners: Record<string, () => void> = {}
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, networkMode: "always" } } })
  const stops = Object.keys(n).map((key) => new QueryObserver(client, { queryKey: [key, "1"], queryFn: () => ++n[key]! }).subscribe(() => {}))
  await vi.advanceTimersByTimeAsync(0)
  for (const key in n) n[key] = 0
  const doc = {
    hidden, activeElement: { closest: (s: string) => (inRows && s === "[data-rows]" ? {} : null) },
    querySelectorAll: () => (shown === undefined ? [] : [{ checkVisibility: () => shown }]),
    addEventListener: (event: string, f: () => void) => { listeners[event] = f }, removeEventListener: (event: string) => { delete listeners[event] },
  }
  const stop = keepFresh(client, page, doc as unknown as Document)
  const hand = every ? setInterval(() => listeners.keydown!(), every) : undefined
  await vi.advanceTimersByTimeAsync(5 * 60_000 + 1)
  stop()
  clearInterval(hand)
  for (const f of stops) f()
  expect(listeners).toEqual({})
  return n
}

it("asks at once when somebody comes back to a page left for more than a minute, and not at every glance", async () => {
  let n = 0, seen = () => {}
  const client = new QueryClient({ defaultOptions: { queries: { networkMode: "always" } } })
  const stop = new QueryObserver(client, { queryKey: ["people", "1"], queryFn: () => ++n }).subscribe(() => {})
  const doc = { hidden: false, activeElement: null, querySelectorAll: () => [], removeEventListener: () => {},
    addEventListener: (event: string, f: () => void) => { if (event === "visibilitychange") seen = f } }
  const end = keepFresh(client, "people", doc as unknown as Document)
  const turn = async (hidden: boolean, ms: number) => { doc.hidden = hidden; seen(); await vi.advanceTimersByTimeAsync(ms) }
  await vi.advanceTimersByTimeAsync(1000)
  await turn(true, 5000)
  await turn(false, 0)
  expect(n).toBe(1)
  await turn(true, 10 * 60_000)
  expect(n).toBe(1)
  await turn(false, 0)
  expect(n).toBe(2)
  end()
  stop()
})

it("asks for everything each minute, for the accounts more often on their page", async () => {
  expect(await asked({})).toEqual({ status: 5, accounts: 5, chats: 5, people: 5 })
  expect((await asked({ page: "accounts" })).accounts).toBeGreaterThanOrEqual(20)
  expect(await asked({ hidden: true, page: "accounts" })).toEqual({ status: 0, accounts: 0, chats: 0, people: 0 })
})

it("holds the lists alone while somebody works in their rows, and lets go of a focus left there", async () => {
  expect(await asked({ inRows: true }, 30_000)).toEqual({ status: 5, accounts: 5, chats: 0, people: 0 })
  expect(await asked({ inRows: true })).toEqual({ status: 5, accounts: 5, chats: 4, people: 4 })
})

it("holds the lists under an open window, not under one left on a hidden page", async () => {
  expect(await asked({ window: true })).toEqual({ status: 5, accounts: 5, chats: 0, people: 0 })
  expect(await asked({ window: false })).toEqual({ status: 5, accounts: 5, chats: 5, people: 5 })
})
