// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it, vi } from "vitest"
import { pageOf, pageStore, titleOf, toTop } from "./use-page"

it("reads the page from the address", () => {
  expect(["", "#agent", "#people", "#decisions", "#accounts", "#settings", "#nothing"].map(pageOf)).toEqual(["chats", "agent", "people", "decisions", "accounts", "settings", "chats"])
})

it("names the page, and the account when there are several", () => {
  expect((["chats", "people", "accounts", "settings"] as const).map((p) => titleOf(p)))
    .toEqual(["Чати", "Люди", "Акаунти", "Налаштування"].map((name) => `${name} - Неофіційний Telegram MCP`))
  expect(titleOf("people", "Магазин")).toBe("Люди - Магазин - Неофіційний Telegram MCP")
})

/** A tab: its history with the place in it, as the browser keeps them. */
function browser(...entries: string[]) {
  const states: unknown[] = entries.map(() => null), on: Record<string, () => void> = {}
  let at = entries.length - 1
  const changed = () => on.hashchange!()
  const add = (state: unknown, to: string) => { entries.splice(++at, Infinity, to); states.splice(at, Infinity, state) }
  const set = (to: string) => { if (to !== entries[at]) { add(null, to); changed() } }
  const w = {
    location: { get hash() { return entries[at]! }, set hash(to: string) { set(to) } },
    history: {
      get state() { return states[at] },
      replaceState: (state: unknown) => { states[at] = state },
      pushState: (state: unknown, _: string, to: string) => add(state, to),
    },
    scrollY: 0,
    scrollTo: vi.fn((_: number, y: number) => { w.scrollY = y; return Promise.resolve() }),   // what the new browsers give back
    addEventListener: (event: string, f: () => void) => { on[event] = f },
  }
  /** the browser moves the page to where it was in that entry between the two events */
  const back = (y = 0) => { at--; on.popstate?.(); w.scrollY = y; changed() }
  /** the page is drawn: was it put at its top? */
  const drawn = () => { w.scrollTo.mockClear(); expect(toTop(w as unknown as Window)).toBeUndefined(); return w.scrollTo.mock.calls.length > 0 }
  return { w, store: pageStore(w as unknown as Window), open: set, back, drawn }
}

it("stays on a guarded page, address included, until the guard lets go", () => {
  const { w, store, open } = browser("#settings"), ask = vi.fn(), shown = vi.fn()
  store.subscribe(shown)
  const free = store.guard(ask)
  open("#people")
  expect([store.get(), w.location.hash]).toEqual(["settings", "#settings"])
  expect(ask).toHaveBeenCalledExactlyOnceWith("people")
  open("#settings")   // the same page is no reason to ask
  expect(ask).toHaveBeenCalledOnce()
  free()
  open("#accounts")
  expect([store.get(), ask.mock.calls.length]).toEqual(["accounts", 1])
  store.guard(ask)
  store.go("chats")
  expect([store.get(), w.location.hash, ask.mock.calls.length]).toEqual(["chats", "#chats", 1])
})

it("keeps the way back when the owner stays", () => {
  const { w, store, back } = browser("elsewhere", "#chats", "#settings"), ask = vi.fn()
  let free = store.guard(ask)
  back()
  expect([store.get(), w.location.hash]).toEqual(["settings", "#settings"])
  free()
  back()
  expect([store.get(), w.location.hash]).toEqual(["chats", "#chats"])

  w.location.hash = "#settings"
  free = store.guard(ask)
  expect(store.asks("people")).toBe(true)   // a link of the menu: the address waits for the answer
  expect(ask.mock.calls).toEqual([["chats"], ["people"]])
  free()
  expect([store.asks("people"), store.asks("settings")]).toEqual([false, false])
  back()
  expect([store.get(), w.location.hash]).toEqual(["chats", "#chats"])
})

it("stays at the place on the page when the guard asks", () => {
  const { w, store, open, back } = browser("#chats", "#people", "#settings"), free = store.guard(() => {})
  w.scrollY = 1946
  back()
  expect([store.get(), w.scrollY]).toEqual(["settings", 1946])
  w.scrollY = 700   // moved while it stays
  open("#people")   // typed: the browser does not move the page and tells of the change alone
  expect([store.get(), w.scrollY]).toEqual(["settings", 700])
  free()
  back(300)   // "#people", typed a moment ago
  expect([store.get(), w.scrollY]).toEqual(["people", 300])
})

it("opens a page at its top, and by Back where the browser has put it", () => {
  const { store, open, back, drawn } = browser("#chats")
  expect(drawn()).toBe(true)
  open("#settings")
  expect(drawn()).toBe(true)
  back()
  expect(drawn()).toBe(false)
  open("#settings")   // a link: seen before, but opened anew
  expect(drawn()).toBe(true)
  const free = store.guard(() => {})
  back()   // the guard keeps the settings on screen
  free()
  open("#people")
  expect(drawn()).toBe(true)
  back()
  expect([store.get(), drawn()]).toEqual(["settings", false])
})

it("keeps the place when the address got its page without a change of the page", () => {
  const { store, open, back, drawn } = browser("")
  expect(drawn()).toBe(true)
  open("#chats")   // the item of the menu for the page on screen: an entry of its own, and nothing is drawn
  open("#settings")
  expect(drawn()).toBe(true)
  back()
  expect([store.get(), drawn()]).toEqual(["chats", false])
})
