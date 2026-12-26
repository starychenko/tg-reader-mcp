// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { afterEach, expect, it, vi } from "vitest"
import { inRow, keepFocus } from "./keep-focus"

afterEach(() => { vi.unstubAllGlobals() })

const element = (name: string) => ({ name, focus: vi.fn() }) as unknown as HTMLElement

/** A page whose focus can be lost at a given frame. */
function page(lostAt: number) {
  const body = element("body"), button = element("button"), main = element("main"), queue: (() => void)[] = []
  const doc = { body, activeElement: button, querySelector: () => main }
  vi.stubGlobal("document", doc)
  vi.stubGlobal("requestAnimationFrame", (f: () => void) => queue.push(f))
  const run = () => { for (let i = 0; queue.length; i++) { if (i === lostAt) doc.activeElement = body; queue.shift()!() } }
  return { main, run }
}

it("goes on from the given element once the pressed one is gone, late as it may be", () => {
  for (const lostAt of [0, 4]) {
    const { main, run } = page(lostAt), row = element("row")
    keepFocus(() => row); run()
    expect(row.focus).toHaveBeenCalledExactlyOnceWith({ preventScroll: true })
    expect(main.focus).not.toHaveBeenCalled()
  }
})

it("goes on from the page when there is nothing else, and leaves alone a focus that is not lost", () => {
  const lost = page(0)
  keepFocus(() => undefined); lost.run()
  expect(lost.main.focus).toHaveBeenCalledOnce()
  const kept = page(-1), row = element("row")
  keepFocus(() => row); kept.run()
  expect([row.focus, kept.main.focus].map((f) => vi.mocked(f).mock.calls.length)).toEqual([0, 0])
})

it("finds the row that took the place, or the last one", () => {
  const list = (...names: string[]) => ({ querySelectorAll: () => names.map((n) => ({ querySelector: (part: string) => `${part} of ${n}` })) }) as unknown as ParentNode
  expect([0, 1, 5].map((row) => inRow(list("a", "b"), row, "button"))).toEqual(["button of a", "button of b", "button of b"])
  expect([inRow(list("a"), -1, "button"), inRow(list(), 0, "button"), inRow(null, 0, "button")]).toEqual([undefined, undefined, undefined])
})
