// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { afterEach, expect, it, vi } from "vitest"
import { useReturns } from "./use-returns"

// As in use-settled.test.ts: the state lives outside, and every look at the hook is a new drawing.
const page = vi.hoisted(() => ({ state: 0, leave: undefined as undefined | (() => void) }))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: () => [page.state, (next: (now: number) => number) => { page.state = next(page.state) }],
  useEffect: (run: () => () => void) => { page.leave ??= run() },
}))
afterEach(() => { vi.unstubAllGlobals() })

const Probe = () => useReturns()

it("is another number each time the page is in front again", () => {
  const browser = new EventTarget()
  vi.stubGlobal("window", browser)
  const seen = [Probe()]
  for (const event of ["focus", "blur", "pageshow", "focus"]) {
    browser.dispatchEvent(new Event(event))
    seen.push(Probe())
  }
  expect(seen).toEqual([0, 1, 1, 2, 3])
  page.leave!()
  browser.dispatchEvent(new Event("focus"))
  expect(Probe()).toBe(3)
})
