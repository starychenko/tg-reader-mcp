// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient, type QueryClient } from "@tanstack/react-query"
import { useEffect } from "react"
import type { Page } from "./use-page"

const WINDOWS = "[role=dialog], [role=alertdialog], [role=menu], [role=listbox]"
/** A new answer to these moves rows; to everything else it only changes numbers and words in their places. The page of the agent keeps
    its buttons apart from the pointer by itself (use-settled.ts): there a new request must be seen. */
const LISTS = ["chats", "people", "decisions"]
/** The focus stays in a row long after the work there is done. */
const HAND_MS = 120_000
const MINUTE = 60_000

/** Asks for fresh data while the page is looked at: everything each minute and at once after a longer absence, the accounts on their
    page each 15 s. The lists wait
    while a window is open or a hand is in their rows; the state of the collector does not, else it would look well for hours. */
export function keepFresh(client: QueryClient, page: Page, doc: Document) {
  let touched = Date.now(), asked = Date.now()
  const touch = () => { touched = Date.now() }
  // hidden: the window of a page that went away stays in the document
  const windowIsOpen = () => [...doc.querySelectorAll(WINDOWS)].some((el) => el.checkVisibility())
  const inRows = () => Date.now() - touched < HAND_MS && doc.activeElement?.closest("[data-rows]") != null
  const ask = () => {
    if (doc.hidden) return
    asked = Date.now()
    const wait = windowIsOpen() || inRows()
    void client.invalidateQueries({ predicate: ({ queryKey }) => !wait || !LISTS.includes(String(queryKey[0])) })
  }
  const back = () => { if (Date.now() - asked > MINUTE) ask() }
  const all = setInterval(ask, MINUTE)
  const accounts = setInterval(() => {
    if (page === "accounts" && !doc.hidden) void client.invalidateQueries({ queryKey: ["accounts"] })
  }, 15_000)
  for (const event of ["pointerdown", "keydown"]) doc.addEventListener(event, touch, true)
  doc.addEventListener("visibilitychange", back)
  return () => {
    doc.removeEventListener("visibilitychange", back)
    clearInterval(all)
    clearInterval(accounts)
    for (const event of ["pointerdown", "keydown"]) doc.removeEventListener(event, touch, true)
  }
}

export function useRefresh(page: Page, saving: boolean) {
  const client = useQueryClient()
  useEffect(() => (saving ? undefined : keepFresh(client, page, document)), [client, page, saving])
}
