// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { toast } from "sonner"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import type { Chat } from "@/lib/api"
import { useChatActions, type ChatActions } from "./use-chat-actions"

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), info: vi.fn() } }))

const chat = (id: string, saved: boolean, hint: Chat["hint"] = null) => (
  { id, title: `Чат ${id}`, saved, closed: false, gone: false, hint, sees: true, chosen: false, by_folder: null }) as Chat
let sent: [url: string, body: unknown][], refuse: string[], off: number

beforeEach(() => {
  sent = []; refuse = []; off = 0
  vi.stubGlobal("fetch", async (url: string, { body }: RequestInit) => {
    sent.push([url, JSON.parse(String(body))])
    return refuse.some((id) => url.includes(`/${id}`)) ? Response.json({ error: "чату вже немає" }, { status: 409 }) : Response.json({ ok: true, direct_off: off })
  })
})
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks() })

/** One drawing of a component is enough to get the actions. */
function actionsOf(account: string, noLogin = false) {
  let actions: ChatActions | undefined
  const Probe = () => { actions = useChatActions(account, noLogin); return null }
  renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(Probe)))
  return actions!
}

it("turns on what is off and off what is on, in the given account", async () => {
  const { save } = actionsOf("2")
  await save(chat("7", false, "add"))
  await save(chat("8", true))
  expect(sent).toEqual([["/api/chats/7?account=2", { save: true, regular: true }], ["/api/chats/8?account=2", { save: false, regular: false }]])
  expect(vi.mocked(toast.success).mock.calls.map(([text]) => /вмикаю|нове більше не зберігається/.exec(String(text))?.[0])).toEqual(["вмикаю", "нове більше не зберігається"])
})

it("does not promise to load anything before there is a login", async () => {
  const { save, saveMany } = actionsOf("1", true)
  await save(chat("7", false)); await saveMany([chat("7", false), chat("8", false)], true)
  await save(chat("8", true)); await saveMany([chat("8", true)], false)   // turned off without one
  expect(vi.mocked(toast.success).mock.calls.map(([text]) => text)).toEqual([
    "\"Чат 7\": почне зберігатись після входу", "Після входу ввімкну чатів: 2", "\"Чат 8\": нове більше не зберігається", "Вимикаю чатів: 1",
  ])
})

it("tells of what is stored and of the menu to delete it only when something is stored", async () => {
  const { save } = actionsOf("1")
  await save({ ...chat("7", true), n: 0 })
  await save({ ...chat("8", true), n: 5 })
  expect(vi.mocked(toast.success).mock.calls.map(([text]) => text)).toEqual([
    "\"Чат 7\": нове більше не зберігається",
    "\"Чат 8\": нове більше не зберігається. Уже збережене лишається, видалити можна в меню біля чату",
  ])
})

it("brings the picked chats to one state, leaves those already in it and says which went wrong", async () => {
  refuse = ["3"]
  const all = [chat("1", true), chat("2", false), chat("3", false)]
  expect(await actionsOf("1").saveMany(all, true)).toEqual({ changed: ["2"], complete: false })
  expect(sent.map(([, body]) => body)).toEqual([{ save: true, regular: false }, { save: true, regular: false }])
  expect(vi.mocked(toast.error).mock.calls[0]?.[0]).toBe("Змінено 1 з 2: чату вже немає")
})

it("closes an open chat to the agent and opens a closed one", async () => {
  const { close } = actionsOf("2"), reload = vi.spyOn(QueryClient.prototype, "invalidateQueries")
  await close({ ...chat("7", true), n: 0 }, false); await close({ ...chat("8", true), n: 5 }, false); await close({ ...chat("9", false), closed: true, sees: false }, false)
  expect(sent).toEqual([["7", true], ["8", true], ["9", false]].map(([id, closed]) => [`/api/chats/${String(id)}/close?account=2`, { closed }]))
  expect(vi.mocked(toast.success).mock.calls.map(([text]) => text)).toEqual([
    "\"Чат 7\": закрито, агент його більше не бачить",
    "\"Чат 8\": закрито, агент його більше не бачить. Уже збережене лишається в базі, видалити можна в меню біля чату",
    "\"Чат 9\": знову відкрито для агента",
  ])
  expect(reload).toHaveBeenCalledTimes(3)   // the chat has another state and another tab now
  reload.mockRestore()
})

it("tells what closing and opening change for a chat the agent does not see, or sees only when it is shown", async () => {
  const { close } = actionsOf("1"), closed = { ...chat("9", false), closed: true, sees: false }
  await close({ ...chat("7", false), sees: false }, true)
  await close(closed, true); await close({ ...closed, chosen: true }, true); await close({ ...closed, by_folder: "Робота" }, true)
  expect(vi.mocked(toast.success).mock.calls.map(([text]) => text)).toEqual([
    "\"Чат 7\": закрито, агент не побачить його й через папку",
    "\"Чат 9\": більше не закрито, але агент побачить його, лише коли покажеш",
    "\"Чат 9\": знову відкрито для агента", "\"Чат 9\": знову відкрито для агента",
  ])
})

it("shows a chat to the agent and hides it, and says that a hidden one is still being saved", async () => {
  const { show } = actionsOf("2"), hidden = { ...chat("7", false), sees: false }, reload = vi.spyOn(QueryClient.prototype, "invalidateQueries")
  await show(hidden); await show({ ...chat("8", false), chosen: true }); await show({ ...chat("9", true), chosen: true })
  expect(sent).toEqual([["7", true], ["8", false], ["9", false]].map(([id, on]) => [`/api/chats/${String(id)}/chosen?account=2`, { on }]))
  expect(vi.mocked(toast.success).mock.calls.map(([text]) => text)).toEqual([
    "\"Чат 7\": тепер агент його бачить", "\"Чат 8\": агент його більше не бачить", "\"Чат 9\": агент його більше не бачить, але чат і далі зберігається",
  ])
  expect(reload).toHaveBeenCalledTimes(3)
  reload.mockRestore()
  refuse = ["7"]
  await show(hidden)
  expect(vi.mocked(toast.error).mock.calls[0]?.[0]).toBe("Не вийшло: чату вже немає")
})

it("tells how many chats have lost the permission to write at once, and that it does not return, long enough to be read", async () => {
  const LOST = /Дозвіл писати одразу знято, чатів: (\d+)\. .*сам не повернеться/, actions = actionsOf("1"), shown = { ...chat("7", false), chosen: true }
  await actions.close({ ...shown, direct: true }, true)   // the server gives no number for a closed chat
  off = 1
  await actions.show(shown); await actions.showMany([shown, { ...shown, id: "8" }], false)
  refuse = ["8"]
  await actions.showMany([shown, { ...shown, id: "8" }], false)
  const said = [...vi.mocked(toast.success).mock.calls, ...vi.mocked(toast.error).mock.calls]
  expect(said.map(([text]) => LOST.exec(String(text))?.[1])).toEqual(["1", "1", "2", "1"])
  expect(said.every(([, o]) => Number(o?.duration ?? 0) >= 12_000)).toBe(true)
  vi.mocked(toast.success).mockClear(); off = 0
  await actions.show(shown); await actions.close(shown, true); await actions.close({ ...shown, closed: true, sees: false }, true)
  expect(vi.mocked(toast.success).mock.calls.filter(([text]) => LOST.test(String(text)))).toEqual([])
})

it("shows and hides the picked chats together, passes over those it cannot change and says why", async () => {
  const { showMany } = actionsOf("1"), hidden = { ...chat("1", false), sees: false }, folder = { ...chat("2", false), by_folder: "Робота" }
  const shown = { ...chat("3", false), chosen: true }, closed = { ...hidden, id: "4", closed: true }, gone = { ...hidden, id: "5", gone: true }
  const all = [hidden, folder, shown, closed, gone]
  expect(await showMany(all, true)).toEqual({ changed: ["1"], complete: true })
  expect(await showMany(all, false)).toEqual({ changed: ["3"], complete: true })
  expect(sent).toEqual([["/api/chats/1/chosen?account=1", { on: true }], ["/api/chats/3/chosen?account=1", { on: false }]])
  expect(vi.mocked(toast.success).mock.calls.map(([text]) => text)).toEqual([
    "Показано агентові чатів: 1. Закритих і тих, яких немає в Telegram, пропущено: 2", "Сховано від агента чатів: 1. Далі видно через папку: 1",
  ])
  await showMany([closed, gone], true); await showMany([shown, folder], true); await showMany([hidden, folder], false); await showMany([hidden], false)
  expect(vi.mocked(toast.info).mock.calls.map(([text]) => text)).toEqual([
    "Ці чати закрито або їх уже немає в Telegram, показати їх не можна", "Агент уже бачить ці чати",
    "Через папку видно чатів: 1. Зніми позначку з папки вгорі або забери з неї чати в Telegram", "Агент і так не бачить цих чатів",
  ])
  refuse = ["1/"]
  expect(await showMany([hidden, { ...hidden, id: "6" }], true)).toEqual({ changed: ["6"], complete: false })
  expect(vi.mocked(toast.error).mock.calls[0]?.[0]).toBe("Змінено 1 з 2: чату вже немає")
})

it("does not say that a chat is closed when it is not", async () => {
  refuse = ["7"]
  await actionsOf("1").close(chat("7", false), false)
  expect([vi.mocked(toast.success).mock.calls.length, vi.mocked(toast.error).mock.calls[0]?.[0]]).toEqual([0, "Не вийшло: чату вже немає"])
})

it("lets the agent write to a chat and takes that back, and says when the permission does nothing yet", async () => {
  const { allow } = actionsOf("2")
  await allow(chat("7", true), false); await allow(chat("7", true), true); await allow({ ...chat("8", false), direct: true }, false)
  await allow({ ...chat("8", false), direct: true }, true)
  expect(sent).toEqual([["7", true], ["7", true], ["8", false], ["8", false]].map(([id, on]) => [`/api/chats/${String(id)}/direct?account=2`, { on }]))
  expect(vi.mocked(toast.success).mock.calls.map(([text]) => text)).toEqual([
    "\"Чат 7\": агент писатиме сюди одразу, коли попросиш",
    "\"Чат 7\": дозвіл збережено. Запрацює, коли дозволиш повідомлення в налаштуваннях",
    "\"Чат 8\": тепер кожне повідомлення сюди підтверджуєш ти",
    "\"Чат 8\": дозвіл писати одразу знято",
  ])
  refuse = ["9"]
  await allow(chat("9", false), false)
  expect(vi.mocked(toast.error).mock.calls[0]?.[0]).toBe("Не вийшло: чату вже немає")
})

it("asks what to do with scheduled messages before anything is done, and sends the answer", async () => {
  const { close, allow } = actionsOf("2"), reload = vi.spyOn(QueryClient.prototype, "invalidateQueries"), direct = { ...chat("8", true), direct: true }
  vi.stubGlobal("fetch", async (url: string, { body }: RequestInit) => {
    const said = JSON.parse(String(body)) as { cancel?: boolean }
    sent.push([url, said])
    return said.cancel == null ? Response.json({ error: "відкладено агентом і ще не надіслано: 3", scheduled: 3 }, { status: 409 }) : Response.json({ ok: true, cancelled: 3 })
  })
  expect([await close(chat("7", true), false), await allow(direct, false)]).toEqual([3, 3])
  expect([vi.mocked(toast.success).mock.calls, vi.mocked(toast.error).mock.calls, reload.mock.calls]).toEqual([[], [], []])
  expect([await close(chat("7", true), false, true), await allow(direct, false, false)]).toEqual([0, 0])
  expect(sent.map(([, body]) => body)).toEqual([{ closed: true }, { on: false }, { closed: true, cancel: true }, { on: false, cancel: false }])
  expect([vi.mocked(toast.success).mock.calls.length, reload.mock.calls.length]).toEqual([2, 2])
  reload.mockRestore()
})

it("does not try to save closed chats and says that they were passed over", async () => {
  const closed = { ...chat("5", false), closed: true }
  expect(await actionsOf("1").saveMany([chat("4", false), closed], true)).toEqual({ changed: ["4"], complete: true })
  expect(sent.map(([url]) => url)).toEqual(["/api/chats/4?account=1"])
  await actionsOf("1").saveMany([closed], true)
  expect(vi.mocked(toast.success).mock.calls[0]?.[0]).toBe("Вмикаю чатів: 1. Закритих пропущено: 1")
  await actionsOf("1").saveMany([chat("4", true), closed], true)
  expect(vi.mocked(toast.info).mock.calls.map(([text]) => text)).toEqual([
    "Вибрані чати закрито для агента, спершу відкрий їх", "Решта вже зберігається. Закритих пропущено: 1",
  ])
  refuse = ["4"]
  await actionsOf("1").saveMany([chat("4", false), closed], true)
  expect(vi.mocked(toast.error).mock.calls[0]?.[0]).toBe("Змінено 0 з 1: чату вже немає. Закритих пропущено: 1")
})

it("asks to delete only by its own address", async () => {
  await actionsOf("1").purge(chat("7", false))
  expect(sent).toEqual([["/api/chats/7/purge?account=1", {}]])
})

it("keeps on screen what went wrong and the long text longer than usual", async () => {
  refuse = ["7"]
  const actions = actionsOf("1"), lasts = (f: typeof toast.error) => vi.mocked(f).mock.calls.map(([, o]) => o?.duration ?? 4000)
  await actions.save(chat("7", false)); await actions.purge(chat("7", false)); await actions.saveMany([chat("7", false)], true)
  expect(lasts(toast.error).every((ms) => ms >= 12_000 && ms < 60_000)).toBe(true)
  expect(lasts(toast.error)).toHaveLength(3)
  await actions.save(chat("8", true))
  expect(lasts(toast.success)[0]).toBeGreaterThanOrEqual(8000)
})
