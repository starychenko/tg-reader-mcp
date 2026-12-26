// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import type { Chat } from "@/lib/api"
import { ChatMenu, SaveSwitch, type ChatItemProps } from "./chat-parts"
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

const chat = (c: Partial<Chat>) => ({ id: "1", title: "А", saved: false, closed: false, gone: false, n: 0, sees: true, chosen: false, by_folder: null, ...c }) as Chat

const nothing = vi.fn()
const ITEM: ChatItemProps = {
  chat: chat({}), picked: false, target: undefined, noLogin: false, noSend: false, only: false, wakeOn: false,
  onPick: nothing, onSave: nothing, onShow: nothing, onWrite: nothing, onWake: nothing, onClose: nothing, onPurge: nothing,
}
const ALL = { sort: { key: "last", down: true }, onSort: nothing, all: false, onPickAll: nothing } as const
const plain = (html: string) => html.replace(/<svg.*?<\/svg>/g, "").replace(/<[^>]+>/g, "|").split("|").map((s) => s.replaceAll("&quot;", '"').trim()).filter(Boolean)

/** What a press on the switch of a row does. */
function press(c: Chat, target?: boolean) {
  const onSave = vi.fn(), { props } = SaveSwitch({ ...ITEM, chat: c, target, onSave })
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

const did: string[] = []
/** The items of the menu of a chat, each with the lines under its name. */
function menu(c: Partial<Chat>, only = false, wakeOn = false) {
  chosen.length = 0
  const html = renderToStaticMarkup(createElement(ChatMenu, {
    ...ITEM, chat: chat(c), only, wakeOn, onShow: () => did.push("show"), onWrite: () => did.push("write"), onWake: () => did.push("wake"), onClose: () => did.push("close"), onPurge: () => did.push("purge"),
  }))
  return [...html.matchAll(/<b>(.*?)<\/b>/g)].map(([, item]) => plain(item!).join(": "))
}
const CLOSE = "Закрити для агента: Не видно й через папку, і нове не зберігається"

it("offers in the menu of any chat to close or open it, to let the agent write to an open one at once, and to delete only what is stored and off", () => {
  expect(menu({ saved: true, n: 5 })).toEqual(["Дозволити писати одразу", "Закрити для агента"])
  expect(menu({ direct: true })).toEqual(["Писати лише з підтвердженням", "Закрити для агента"])
  chosen[0]!()
  expect(did.splice(0)).toEqual(["write"])
  expect(menu({ gone: true, direct: true })).toEqual(["Закрити для агента"])
  expect(menu({ closed: true })).toEqual(["Відкрити для агента"])
  expect(menu({ closed: true, n: 5 })).toEqual(["Відкрити для агента", "Видалити збережене"])
  for (const f of chosen) f()
  expect(did.splice(0)).toEqual(["close", "purge"])
})

it("offers to show a chat to the agent or to hide it only while the agent sees only what is chosen", () => {
  expect([menu({}), menu({ chosen: true }), menu({ by_folder: "Робота" })].flat().filter((s) => /Показати|Сховати/.test(s))).toEqual([])
  expect(menu({ sees: false }, true)).toEqual(["Показати агентові", "Дозволити писати одразу: Спершу покажи чат агентові", CLOSE])
  chosen[0]!()
  expect(menu({ chosen: true }, true)).toEqual(["Сховати від агента", "Дозволити писати одразу", CLOSE])
  chosen[0]!()
  expect(did.splice(0)).toEqual(["show", "show"])
  expect(menu({ closed: true, sees: false, chosen: true, by_folder: "Робота" }, true)).toEqual(["Відкрити для агента"])
  expect(menu({ gone: true, sees: false }, true)).toEqual([CLOSE])
  expect(menu({ gone: true, chosen: true }, true)).toEqual(["Сховати від агента", CLOSE])   // it may be taken off
})

it("says why a chat seen through a folder cannot be hidden, and why nothing is written to a hidden one: neither does anything", () => {
  const stay = { preventDefault: vi.fn() }, press = (i: number) => (chosen[i] as (e: unknown) => void)(stay)
  expect(menu({ by_folder: "Робота" }, true)[0]).toBe('Сховати від агента: Він у папці "Робота": зніми позначку з папки вгорі або забери з неї чат у Telegram')
  press(0)
  expect(menu({ sees: false }, true)[1]).toBe("Дозволити писати одразу: Спершу покажи чат агентові")
  press(1)
  expect([did, stay.preventDefault.mock.calls.length]).toEqual([[], 2])   // the menu stays open: the reason is read in it
})

it("offers to let a chat wake apps next to writing at once, only when apps can be connected, and says why not where the server would refuse", () => {
  const WRITE = "Дозволити писати одразу", WAKE = "Дозволити будити застосунки"
  expect(menu({ saved: true })).toEqual([WRITE, "Закрити для агента"])   // there is nobody to wake on this server
  expect(menu({ saved: true }, false, true)).toEqual([WRITE, WAKE, "Закрити для агента"])
  chosen[1]!()
  expect(menu({ saved: true, wakes: true }, false, true)[1]).toBe("Більше не будити застосунків")
  chosen[1]!()
  expect(did.splice(0)).toEqual(["wake", "wake"])
  const stay = { preventDefault: vi.fn() }
  expect(menu({}, false, true)).toEqual([WRITE, `${WAKE}: Будить лише збережений чат: спершу ввімкни збереження`, "Закрити для агента"]);
  (chosen[1] as (e: unknown) => void)(stay)
  expect(menu({ sees: false, saved: true }, true, true)[2]).toBe(`${WAKE}: Спершу покажи чат агентові`);
  (chosen[2] as (e: unknown) => void)(stay)
  expect([did, stay.preventDefault.mock.calls.length]).toEqual([[], 2])
  for (const c of [{ closed: true }, { gone: true }, { own: true }]) expect(menu({ saved: true, wakes: true, ...c }, false, true).filter((s) => s.includes("застосунк"))).toEqual([])
})

it("tells in the table and in the narrow list that a chat turned on waits for a login", () => {
  for (const noLogin of [true, false]) {
    const items = [{ ...ITEM, chat: chat({ saved: true, pending: true }), noLogin }]
    for (const list of [createElement(ChatsTable, { items, ...ALL }), createElement(ChatsList, { items })])
      expect(renderToStaticMarkup(list)).toContain(noLogin ? "почне зберігатись після входу" : "вмикається, до кількох хвилин")
  }
})

it("marks in the table and in the narrow list a chat the agent writes to at once", () => {
  const drawn = (c: Partial<Chat>, noSend: boolean) => {
    const items = [{ ...ITEM, chat: chat(c), noSend }]
    return [createElement(ChatsTable, { items, ...ALL }), createElement(ChatsList, { items })].map((list) => /агент пише одразу|дозвіл писати ще не діє/.exec(renderToStaticMarkup(list))?.[0])
  }
  expect([drawn({}, false), drawn({ direct: true }, false), drawn({ direct: true }, true)])
    .toEqual([[undefined, undefined], Array(2).fill("агент пише одразу"), Array(2).fill("дозвіл писати ще не діє")])
})

it("marks in the table and in the narrow list a chat that wakes apps", () => {
  const drawn = (c: Partial<Chat>) => {
    const items = [{ ...ITEM, chat: chat(c) }]
    return [createElement(ChatsTable, { items, ...ALL }), createElement(ChatsList, { items })].map((list) => plain(renderToStaticMarkup(list)).includes("будить застосунки"))
  }
  expect([drawn({ wakes: true, direct: true }), drawn({}), drawn({ wakes: true, gone: true })]).toEqual([[true, true], [false, false], [false, false]])
})

it("marks in the table and in the narrow list what the agent sees, and through which folder, only while the rest is hidden", () => {
  const drawn = (c: Partial<Chat>, only: boolean) => {
    const items = [{ ...ITEM, chat: chat(c), only }]
    return [createElement(ChatsTable, { items, ...ALL }), createElement(ChatsList, { items })].map((list) => plain(renderToStaticMarkup(list)).find((s) => /^(агент )?бачить/.test(s)))
  }
  expect([drawn({ chosen: true }, false), drawn({ sees: false }, true)].flat()).toEqual(Array(4).fill(undefined))
  expect(drawn({ chosen: true }, true)).toEqual(Array(2).fill("агент бачить"))
  expect(drawn({ chosen: true, by_folder: "Робота" }, true)).toEqual(Array(2).fill('бачить через папку "Робота"'))
})
