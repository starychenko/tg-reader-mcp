// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import type { AgentRequest, JournalEntry } from "@/lib/api"
import { JournalSection, undoQuestion } from "./journal-section"

const entry: JournalEntry = { id: 5, at: "2026-12-25T10:00:00Z", text: 'Telegram, "Склад": чернетка', by: "agent", account: null, undone: false, can_undo: true }
const undo = { id: 9, kind: "undo", change: 5, text: `Скасувати зміну #5: ${entry.text}`, result: "" } as AgentRequest
const actions = { answering: new Set<number>(), undoing: new Set<number>(), answer: vi.fn(), undo: vi.fn() }

/** What the row of the change says, and is there a button in it. */
function row(change: Partial<JournalEntry>, request?: Partial<AgentRequest>) {
  const html = renderToStaticMarkup(createElement(JournalSection, { journal: [{ ...entry, ...change }], requests: request ? [{ ...undo, ...request }] : [], actions, still: false }))
  const li = html.slice(html.indexOf("<li"), html.indexOf("</li>"))
  return [/скасовується в Telegram|не скасовано: [^<]*|скасовано/i.exec(li)?.[0], li.includes("Скасувати зміну #5")]
}

it("speaks of deleting only where something is deleted", () => {
  const opens = undoQuestion({ text: 'агенти знову бачитимуть чат: "Рада"', deletes: false }), deletes = undoQuestion({ text: "це видалить частину збереженого: Файли", deletes: true })
  expect(opens.text).toContain('агенти знову бачитимуть чат: "Рада"')
  expect(JSON.stringify(opens)).not.toMatch(/видал|назавжди/i)
  expect(JSON.stringify(deletes)).toMatch(/назавжди/)
  // a chat closed again: what agents have scheduled there is cancelled unless he takes the mark away
  const closes = undoQuestion({ text: "відкладено агентом і ще не надіслано: 3", deletes: false, scheduled: 3 })
  expect([closes.title, closes.yes, closes.tick, closes.text.includes("ще не надіслано: 3")]).toEqual(["Скасувати цю зміну?", "Скасувати зміну", "Скасувати ці повідомлення", true])
})

it("shows how the undoing in Telegram goes: under way, refused with the reason and to be tried again, done", () => {
  expect(row({})).toEqual([undefined, true])
  expect(row({}, { status: "approved" })).toEqual(["скасовується в Telegram", false])
  expect(row({}, { status: "failed", result: "чернетку відтоді змінено" })).toEqual(["Не скасовано: чернетку відтоді змінено", true])
  expect(row({ undone: true, can_undo: false }, { status: "done" })).toEqual(["скасовано", false])
  expect(row({ undone: true, can_undo: false }, { status: "failed", result: "давно" })).toEqual(["скасовано", false])   // undone some other way since
})
