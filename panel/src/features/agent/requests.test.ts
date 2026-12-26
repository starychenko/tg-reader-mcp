// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it } from "vitest"
import type { AgentRequest, AgentWork } from "@/lib/api"
import { answeredOf, askAgainIn, cardsOf, countOpen, isOpen, kindOf, stateOf, undoOf, whenOf } from "./requests"

const NOW = Date.parse("2026-12-25T10:00:00Z")
const ago = (sec: number) => new Date(NOW - sec * 1000).toISOString()
const request = (r: Partial<AgentRequest>): AgentRequest => ({
  id: 1, change: null, kind: "send", status: "waiting", result: "", late: false, decided_by: null, text: "", file: null, at: ago(60), decided_at: null, account: null, ...r,
})
const ids = (all: AgentRequest[]) => all.map((r) => r.id)

it("shows a request of a kind it does not know as a request", () => {
  for (const kind of ["poll", "toString", "constructor", "__proto__"]) expect(kindOf(kind as AgentRequest["kind"]).name).toBe("Запит")
})

it("waits for the owner only while there is time to answer", () => {
  const all = [request({ id: 3 }), request({ id: 2, late: true }), request({ id: 1, status: "approved" })]
  expect(all.map(isOpen)).toEqual([true, false, false])
  expect([countOpen({ requests: all, journal: [] }), countOpen(undefined)]).toEqual([1, 0])
})

it("puts a new request after those on screen: no button moves under the pointer", () => {
  expect(ids(cardsOf([request({ id: 5 }), request({ id: 3 })], new Set()))).toEqual([3, 5])
  expect(ids(cardsOf([request({ id: 9 }), request({ id: 5 }), request({ id: 3 })], new Set([3, 5])))).toEqual([3, 5, 9])
})

it("leaves an answered request in its place while the page is looked at, and shows it once", () => {
  const all = [request({ id: 5 }), request({ id: 3, status: "declined" }), request({ id: 2, status: "done" }), request({ id: 4, late: true })]
  const held = new Set([3, 4, 5])   // answered here, by the bot, or out of time
  expect(ids(cardsOf(all, held))).toEqual([3, 4, 5])
  expect(ids(answeredOf(all, held))).toEqual([2])
  expect(ids(cardsOf(all, new Set()))).toEqual([5])
})

it("lists the answered ones from the last answer on", () => {
  const all = [request({ id: 4, late: true, at: ago(90_000) }), request({ id: 3, status: "done", decided_at: ago(500) }), request({ id: 1, status: "declined", decided_at: ago(5) })]
  expect(ids(answeredOf(all, new Set()))).toEqual([1, 3, 4])
})

it("says in words what has become of a request", () => {
  const says = (r: Partial<AgentRequest>) => stateOf(request(r))
  expect(says({})).toEqual({ tone: "wait", text: "чекає на тебе" })
  expect(says({ status: "approved" })).toEqual({ tone: "wait", text: "виконується" })
  expect(says({ status: "done" })).toEqual({ tone: "ok", text: "виконано" })
  expect(says({ status: "failed" })).toEqual({ tone: "bad", text: "не вдалося" })
  expect(says({ status: "declined" })).toEqual({ tone: null, text: "відхилено" })
  expect([says({ status: "expired" }), says({ late: true })]).toEqual(Array(2).fill({ tone: null, text: "строк минув" }))
})

it("names what is asked for, also what this page does not know yet", () => {
  expect([kindOf("send").name, kindOf("purge").name, kindOf("something new" as never).name]).toEqual(["Надіслати повідомлення", "Видалити збережене", "Запит"])
  expect((["delete", "purge", "send", "setting"] as const).map((k) => !!kindOf(k).deletes)).toEqual([true, true, false, false])
})

it("tells when and where a request was answered", () => {
  const plain = (r: Partial<AgentRequest>) => whenOf(request(r)).replace(/\s/g, " ")
  expect(plain({ status: "done", decided_at: "2026-12-25T10:00:00Z", decided_by: "bot" })).toBe("25.12, 12:00, у боті")
  expect(plain({ status: "done", decided_at: "2026-12-25T10:00:00Z", decided_by: "elsewhere" })).toBe("25.12, 12:00")
  expect(plain({ late: true, at: "2026-12-24T08:00:00Z" })).toBe("24.12, 10:00")
})

it("asks often while a confirmed request is being done, not for ever when nobody does it", () => {
  const work = (...requests: AgentRequest[]): AgentWork => ({ requests, journal: [] })
  const every = (data?: AgentWork) => askAgainIn(data, NOW)
  expect([every(), every(work(request({}))), every(work(request({ status: "done", decided_at: ago(2) })))]).toEqual([10_000, 10_000, 10_000])
  expect(every(work(request({}), request({ status: "approved", decided_at: ago(5) })))).toBe(2_500)
  expect(every(work(request({ status: "approved", decided_at: ago(3600) })))).toBe(10_000)   // the collector stands still
})

it("knows how the undoing of a change in Telegram goes, by the last request for this very change", () => {
  const undo = (id: number, change: number, r: Partial<AgentRequest>) => request({ id, kind: "undo", change, ...r })
  const all = [undo(9, 5, { status: "approved" }), undo(8, 57, { status: "done" }), undo(7, 5, { status: "failed", result: "чернетку відтоді змінено" })]
  expect([undoOf(all, 5)?.id, undoOf(all, 57)?.id, undoOf(all, 7)]).toEqual([9, 8, undefined])
  expect(undoOf([...all].reverse(), 5)?.id).toBe(9)
  expect(undoOf([request({ text: "Скасувати зміну #5: так написав агент" })], 5)).toBeUndefined()   // the text of a message is no undoing
})
