// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { beforeEach, expect, it, vi } from "vitest"
import { LoadError } from "./load-error"

const page = vi.hoisted(() => ({ button: { current: { closest: vi.fn() } }, leaves: [] as (() => void)[] }))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useRef: () => page.button,
  useLayoutEffect: (run: () => () => void) => { page.leaves.push(run()) },
}))

const content = { focus: vi.fn() }, body = {}
beforeEach(() => { page.leaves = []; content.focus.mockClear(); page.button.current.closest.mockReturnValue(content) })

/** The notice goes away, and what had the focus with it. */
function goAway(focused: object) {
  const doc = { body, activeElement: focused, querySelector: () => null }, frames: (() => void)[] = []
  vi.stubGlobal("document", doc)
  vi.stubGlobal("requestAnimationFrame", (f: () => void) => frames.push(f))
  LoadError({ title: "", text: "", onRetry: vi.fn(), busy: false })
  for (const leave of page.leaves) leave()   // React does it before the button is out of the page
  page.button.current.closest.mockReturnValue(null)
  doc.activeElement = body
  while (frames.length) frames.shift()!()
  return content.focus.mock.calls.length
}

it("gives the keyboard to what stands in its place when it goes away with its focused button", () => {
  expect(goAway(page.button.current)).toBe(1)
})

it("does not take the focus from the browser when it was elsewhere", () => {
  expect(goAway({})).toBe(0)
})
