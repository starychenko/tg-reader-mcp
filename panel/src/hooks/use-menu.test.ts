// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import { ViewSwitch } from "@/components/view-switch"
import { ChatMenu } from "@/features/chats/chat-parts"
import { ChatsToolbar } from "@/features/chats/chats-toolbar"
import type { Chat } from "@/lib/api"

interface Menu { open?: boolean; onOpenChange?: (open: boolean) => void }
const page = vi.hoisted(() => ({ state: [] as unknown[], at: 0, leave: [] as unknown[], menus: [] as object[] }))

// The state lives outside, as in use-draft.test.ts; `leave` is what runs when Activity hides the page.
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => {
    const i = page.at++
    if (!(i in page.state)) page.state[i] = first
    return [page.state[i], (next: unknown) => { page.state[i] = next }]
  },
  useEffect: (run: () => unknown) => { page.leave.push(run()) },
}))
vi.mock(import("@/components/ui/dropdown-menu"), async (original) => ({ ...await original(), DropdownMenu: (props) => { page.menus.push(props); return createElement("i") } }))
vi.mock(import("@/components/ui/select"), async (original) => ({ ...await original(), Select: (props: object) => { page.menus.push(props); return createElement("i") } }))

const nothing = vi.fn()
const menuOf = (chat: Partial<Chat>) => createElement(ChatMenu, {
  chat: { id: "1", title: "А", kind: "group", saved: false, n: 5, ...chat } as Chat, picked: false, noLogin: false, noSend: false, only: false, wakeOn: false, target: undefined,
  onPick: nothing, onSave: nothing, onShow: nothing, onWrite: nothing, onWake: nothing, onClose: nothing, onPurge: nothing,
})
const MENUS = {
  "the order of the chats": () => createElement(ChatsToolbar, {
    view: "saved", counts: undefined, query: "", search: null, sort: { key: "last", down: true }, wide: false, only: false, wakeOn: false,
    onView: nothing, onQuery: nothing, onClear: nothing, onSort: nothing,
  }),
  "a chat": () => menuOf({}),
  "the views": () => createElement(ViewSwitch, { label: "", panel: "", views: [{ id: "all", name: "Усі" }], counts: undefined, value: "all", onChange: nothing }),
}

/** The menus as they are drawn now. As in React, what is not drawn any more leaves no state behind. */
function draw(what: ReactNode) {
  Object.assign(page, { at: 0, menus: [] })
  renderToStaticMarkup(what)
  page.state.length = page.at
  return page.menus as Menu[]
}

it.each(Object.keys(MENUS) as (keyof typeof MENUS)[])("closes a menu with its page: %s", (name) => {
  Object.assign(page, { state: [], leave: [] })
  const menus = () => draw(MENUS[name]())
  for (const { onOpenChange } of menus()) onOpenChange?.(true)
  const opened = menus()
  expect(opened.length).toBeGreaterThan(0)
  expect(opened.every((m) => m.open)).toBe(true)
  for (const f of page.leave) (f as undefined | (() => void))?.()
  expect(menus().map((m) => m.open)).toEqual(opened.map(() => false))
})
