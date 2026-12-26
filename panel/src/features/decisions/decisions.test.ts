// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it } from "vitest"
import type { Decision } from "@/lib/api"
import { changeOf, countDecisions, decisionsOf, formOf, mistakeIn } from "./decisions"

const decision = (d: Partial<Decision>): Decision => ({
  id: 1, decided_on: "2026-12-24", topic: "Ціни", text: "Знижка 10% до свят", who: "Олена", status: "active", note: "", chat: "Їжа та Склад", link: null, ...d,
})
const ids = (list: Decision[]) => list.map((d) => d.id)

it("finds by the topic, the text, who agreed and the chat, in the order of the server", () => {
  const all = [decision({ id: 3 }), decision({ id: 2, topic: "Склад", text: "", who: "", chat: null }), decision({ id: 1, note: "лише в нотатці" })]
  const found = (q: string) => ids(decisionsOf(all, "all", q))
  expect([found(" ціни "), found("ЗНИЖКА"), found("олен"), found("їжа"), found("склад"), found("")]).toEqual([[3, 1], [3, 1], [3, 1], [3, 1], [3, 2, 1], [3, 2, 1]])
  expect(found("вода")).toEqual([])
})

it("puts decisions into views by their status and counts what is found", () => {
  const all = [decision({ id: 4 }), decision({ id: 3, status: "replaced" }), decision({ id: 2, status: "cancelled", topic: "Склад", chat: null }), decision({ id: 1 })]
  expect(countDecisions(all, "")).toEqual({ active: 2, replaced: 1, cancelled: 1, all: 4 })
  expect(countDecisions(all, "ціни")).toEqual({ active: 2, replaced: 1, cancelled: 0, all: 3 })
  expect((["active", "replaced", "cancelled"] as const).map((v) => ids(decisionsOf(all, v, "")))).toEqual([[4, 1], [3], [2]])
})

it("sends only what was changed", () => {
  const d = decision({ note: "до 01.01" }), form = formOf(d)
  expect(changeOf(d, form)).toBeNull()
  expect(changeOf(d, { ...form, topic: " Ціни ", text: `${d.text}\n` })).toBeNull()   // the server trims too
  expect(changeOf(d, { ...form, text: " Знижка 15% " })).toEqual({ text: "Знижка 15%" })
  expect(changeOf(d, { topic: "Знижки", text: d.text, note: "" })).toEqual({ topic: "Знижки", note: "" })
})

it("leaves a spelling the server has as it is, and only the owner's own change is trimmed", () => {
  const d = decision({ topic: "Ціни " })
  expect(changeOf(d, formOf(d))).toBeNull()
})

it("names the empty field: a decision without a topic or a text is none, a note may be empty", () => {
  const form = formOf(decision({}))
  expect([mistakeIn(form), mistakeIn({ ...form, topic: " " }), mistakeIn({ ...form, text: "\n" }), mistakeIn({ ...form, note: "" })])
    .toEqual([null, { of: "topic", text: "Впиши тему" }, { of: "text", text: "Впиши, про що домовились" }, null])
})
