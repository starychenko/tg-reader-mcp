// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { useSettled } from "./use-settled"

// As in use-draft.test.ts: the state lives outside, and every look at the hook is a new drawing.
const page = vi.hoisted(() => ({ state: undefined as unknown, what: undefined as unknown, leave: undefined as undefined | (() => void) }))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => { if (page.state === undefined) page.state = first; return [page.state, (next: unknown) => { page.state = next }] },
  useEffect: (run: () => () => void, [what]: unknown[]) => { if (page.leave && page.what === what) return; page.leave?.(); page.what = what; page.leave = run() },
}))

beforeEach(() => { vi.useFakeTimers(); Object.assign(page, { state: undefined, what: undefined, leave: undefined }) })
afterEach(() => { vi.useRealTimers() })

const Probe = (what: string) => useSettled(what)

it("takes a press only when nothing has moved for a moment", () => {
  expect(Probe("a")).toBe(false)
  vi.advanceTimersByTime(600)
  expect(Probe("a")).toBe(false)
  vi.advanceTimersByTime(200)
  expect(Probe("a")).toBe(true)
  expect(Probe("a b")).toBe(false)   // a request has come: at once, not after an effect
  vi.advanceTimersByTime(800)
  expect(Probe("a b")).toBe(true)
  expect(Probe("a")).toBe(false)   // what it was before is a change too
})

it("waits again when the page comes back: the second press of a double one on the menu must not confirm", () => {
  Probe("a")
  vi.advanceTimersByTime(800)
  expect(Probe("a")).toBe(true)
  page.leave!()   // Activity hides the page
  page.leave = undefined
  expect(Probe("a")).toBe(false)
  vi.advanceTimersByTime(800)
  expect(Probe("a")).toBe(true)
})
