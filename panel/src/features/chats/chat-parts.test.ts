// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import type { Chat } from "@/lib/api"
import { ChatMenu, SaveSwitch } from "./chat-parts"
import { ChatsList } from "./chats-list"
import { ChatsTable } from "./chats-table"

const chosen = vi.hoisted(() => [] as (() => void)[])
// the content of a menu as plain text: the real one is drawn only when it is open
vi.mock("@/components/ui/dropdown-menu", () => {
  const plain = ({ children }: { children?: ReactNode }) => createElement("p", null, children)
  return {
    DropdownMenu: plain, DropdownMenuTrigger: () => null, DropdownMenuContent: plain, DropdownMenuSeparator: () => null,
    DropdownMenuItem: ({ children, onSelect }: { children: ReactNode; onSelect: () => void }) => { chosen.push(onSelect); return createElement("b", null, children) },
  }
})

const chat = (c: Partial<Chat>) => ({ id: "1", title: "А", saved: false, closed: false, gone: false, n: 0, ...c }) as Chat

/** What a press on the switch of a row does. */
function press(c: Chat, target?: boolean) {
  const onSave = vi.fn(), { props } = SaveSwitch({ chat: c, target, noLogin: false, noSend: false, picked: false, onPick: vi.fn(), onSave, onWrite: vi.fn(), onClose: vi.fn(), onPurge: vi.fn() })
  props.onCheckedChange()
  return { saves: onSave.mock.calls.length, still: props["aria-disabled"], disabled: props.disabled }
}

it("turns a chat on and off, once at a time, and keeps the keyboard", () => {
  expect(press(chat({}))).toEqual({ saves: 1, still: false, disabled: undefined })
  expect(press(chat({}), true)).toEqual({ saves: 0, still: true, disabled: undefined })
})

it("only turns off a chat that is gone from Telegram", () => {
  expect(press(chat({ gone: true, saved: true })).saves).toBe(1)
  expect(press(chat({ gone: true }))).toEqual({ saves: 0, still: true, disabled: undefined })
})

it("cannot turn on a closed chat: it has to be opened first", () => {
  expect(press(chat({ closed: true }))).toEqual({ saves: 0, still: true, disabled: undefined })
})

it("offers in the menu of any chat to close or open it, to let the agent write to an open one at once, and to delete only what is stored and off", () => {
  const did: string[] = []
  const menu = (c: Partial<Chat>) => {
    chosen.length = 0
    const html = renderToStaticMarkup(createElement(ChatMenu, {
      chat: chat(c), noLogin: false, noSend: false, picked: false, target: undefined, onPick: vi.fn(), onSave: vi.fn(), onWrite: () => did.push("write"), onClose: () => did.push("close"), onPurge: () => did.push("purge"),
    }))
    return [...html.matchAll(/<b>(.*?)<\/b>/g)].map(([, text]) => text!.replace(/<svg.*?<\/svg>/g, "").trim())
  }
  expect(menu({ saved: true, n: 5 })).toEqual(["Дозволити писати одразу", "Закрити для агента"])
  expect(menu({ direct: true })).toEqual(["Писати лише з підтвердженням", "Закрити для агента"])
  chosen[0]!()
  expect(did.splice(0)).toEqual(["write"])
  expect(menu({ gone: true, direct: true })).toEqual(["Закрити для агента"])
  expect(menu({ closed: true })).toEqual(["Відкрити для агента"])
  expect(menu({ closed: true, n: 5 })).toEqual(["Відкрити для агента", "Видалити збережене"])
  for (const f of chosen) f()
  expect(did).toEqual(["close", "purge"])
})

it("tells in the table and in the narrow list that a chat turned on waits for a login", () => {
  const nothing = vi.fn(), all = { sort: { key: "last", down: true }, onSort: nothing, all: false, onPickAll: nothing } as const
  for (const noLogin of [true, false]) {
    const items = [{ chat: chat({ saved: true, pending: true }), noLogin, noSend: false, picked: false, target: undefined, onPick: nothing, onSave: nothing, onWrite: nothing, onClose: nothing, onPurge: nothing }]
    for (const list of [createElement(ChatsTable, { items, ...all }), createElement(ChatsList, { items })])
      expect(renderToStaticMarkup(list)).toContain(noLogin ? "почне зберігатись після входу" : "вмикається, до кількох хвилин")
  }
})

it("marks in the table and in the narrow list a chat the agent writes to at once", () => {
  const nothing = vi.fn(), all = { sort: { key: "last", down: true }, onSort: nothing, all: false, onPickAll: nothing } as const
  const drawn = (c: Partial<Chat>, noSend: boolean) => {
    const items = [{ chat: chat(c), noLogin: false, noSend, picked: false, target: undefined, onPick: nothing, onSave: nothing, onWrite: nothing, onClose: nothing, onPurge: nothing }]
    return [createElement(ChatsTable, { items, ...all }), createElement(ChatsList, { items })].map((list) => /агент пише одразу|дозвіл писати ще не діє/.exec(renderToStaticMarkup(list))?.[0])
  }
  expect([drawn({}, false), drawn({ direct: true }, false), drawn({ direct: true }, true)])
    .toEqual([[undefined, undefined], Array(2).fill("агент пише одразу"), Array(2).fill("дозвіл писати ще не діє")])
})
