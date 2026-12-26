// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useSyncExternalStore } from "react"
import { tr } from "@/lib/lang"

export const PAGES = ["chats", "agent", "people", "decisions", "accounts", "settings"] as const
export type Page = (typeof PAGES)[number]

/** The page of an address: "#accounts"; anything else is the first page. */
export const pageOf = (hash: string): Page => PAGES.find((p) => hash === `#${p}`) ?? "chats"

export const PAGE_NAME: Record<Page, string> = {
  chats: tr("Chats", "Чати"), agent: tr("Agent", "Агент"), people: tr("People", "Люди"), decisions: tr("Decisions", "Домовленості"),
  accounts: tr("Accounts", "Акаунти"), settings: tr("Settings", "Налаштування"),
}

/** What the browser shows on the tab, in the history and in bookmarks. */
export const titleOf = (page: Page, account?: string) =>
  [PAGE_NAME[page], account, tr("Unofficial Telegram MCP", "Неофіційний Telegram MCP")].filter(Boolean).join(" - ")

type Guard = (to: Page) => void

/** The state of an entry of the history whose page has been on screen. */
const SEEN = { seen: true }

/** The page on screen. With a guard it stays, whatever changed the address (a link, Back, a typed one), and the guard asks. */
export function pageStore(w: Pick<Window, "location" | "history" | "addEventListener" | "scrollTo" | "scrollY">) {
  let page = pageOf(w.location.hash), guard: Guard | null = null, place: number | null = null
  const listeners = new Set<() => void>()
  // after Back the browser moves the page to where the other one was: by "hashchange", and in some by "scroll", it is too late to look
  w.addEventListener("popstate", () => { place = w.scrollY })
  w.addEventListener("hashchange", () => {
    const to = pageOf(w.location.hash), was = place
    place = null
    if (guard && to !== page) {
      w.history.pushState(SEEN, "", `#${page}`)   // not over the entry it came to: after Back that one is the way back
      guard(to)
      if (was != null) w.scrollTo(0, was)
      return
    }
    if (to === page) w.history.replaceState(SEEN, "")   // the page is not drawn anew: toTop will not mark this entry
    page = to
    for (const f of listeners) f()
  })
  return {
    get: () => page,
    subscribe(f: () => void) { listeners.add(f); return () => { listeners.delete(f) } },
    /** returns the end of guarding */
    guard(g: Guard) { guard = g; return () => { if (guard === g) guard = null } },
    /** A link of the panel: true when the guard asks, and then the address must not change before the answer. */
    asks(to: Page) {
      if (!guard || to === page) return false
      guard(to)
      return true
    },
    /** goes there without asking */
    go(to: Page) { guard = null; w.location.hash = `#${to}` },
  }
}

/** The pages share the scroll of the document: a page opened anew starts at its top, one that Back or Forward returns to stays
 *  where the browser has put it. Returns nothing: new browsers answer scrollTo with a promise, and React would call it as the
 *  cleanup of an effect. */
export function toTop(w: Pick<Window, "history" | "scrollTo">) {
  if (w.history.state?.seen) return
  w.history.replaceState(SEEN, "")
  w.scrollTo(0, 0)
}

let store: ReturnType<typeof pageStore> | undefined
/** Made at the first use: the tests have no window. */
export const pages = () => (store ??= pageStore(window))

export const usePage = () => useSyncExternalStore(pages().subscribe, pages().get)
