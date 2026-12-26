// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it } from "vitest"
import type { Person } from "@/lib/api"
import { changeOf, countGroups, countPeople, formOf, inAlphabet, keyOf, matchesPerson, peopleOf } from "./people"

const person = (p: Partial<Person>): Person => ({
  id: 1, person_id: "7", username: null, name: "А", role: "", groups: [], n: 0, team: false, alert: false, note: "", ...p,
})

it("finds a person by any of the texts", () => {
  const p = person({ name: "Їлена", username: "Olena_T", role: "Керівник закупівель", groups: ["Apple", "Склад"], note: "веде договори" })
  expect(["", "їлен", "@olena", "закупівель", "склад", "apple", "договор"].every((q) => matchesPerson(p, q))).toBe(true)
  expect(matchesPerson(p, "бухгалтер")).toBe(false)
})

it("splits people into views, the most active first, then by name", () => {
  const all = [person({ name: "Яна" }), person({ name: "Єва", team: true }), person({ name: "Гість", id: null, n: 5 }), person({ name: "Борис", n: 9 })]
  expect(countPeople(all, "")).toEqual({ all: 3, team: 1, fresh: 1 })
  expect(countPeople(all, "яна")).toEqual({ all: 1, team: 0, fresh: 0 })
  expect(peopleOf(all, "all", "").map((p) => p.name)).toEqual(["Борис", "Єва", "Яна"])
})

it("finds a person of two groups under both and counts them once", () => {
  const all = [person({ name: "Яна", groups: ["Apple", "Склад"], team: true }), person({ name: "Борис", groups: ["Склад"] }), person({ name: "Гість", id: null })]
  const names = (group?: string) => peopleOf(all, "all", "", group).map((p) => p.name)
  expect([names(), names("Apple"), names("Склад"), names("Порожня")]).toEqual([["Борис", "Яна"], ["Яна"], ["Борис", "Яна"], []])
  expect(countPeople(all, "", "Склад")).toEqual({ all: 2, team: 1, fresh: 1 })   // a stranger is in no group: the filter is not for them
  expect(peopleOf(all, "fresh", "", "Склад").map((p) => p.name)).toEqual(["Гість"])
  expect(countPeople(all, "борис", "Склад")).toEqual({ all: 1, team: 0, fresh: 0 })
  expect(countGroups(all, "all", "")).toEqual(new Map([["Apple", 1], ["Склад", 2]]))
  expect(countGroups(all, "team", "")).toEqual(new Map([["Apple", 1], ["Склад", 1]]))
})

it("puts the groups in the order of the Ukrainian alphabet, those of a person too", () => {
  const groups = ["Їжа", "apple", "Ґудзики", "Дім", "Іграшки", "Гори", "Є", "Яна"], sorted = ["Гори", "Ґудзики", "Дім", "Є", "Іграшки", "Їжа", "Яна"]
  const got = inAlphabet({ people: [person({ groups })], groups: groups.map((name, id) => ({ id, name, count: 0 })) })
  expect(got.people[0]!.groups.filter((g) => g !== "apple")).toEqual(sorted)
  expect(got.groups.map((g) => g.name)).toEqual(got.people[0]!.groups)
})

it("sends both ids, what the form holds and what it was opened with, nothing else", () => {
  const p = person({ id: null, n: 12, username: "x" })
  expect(changeOf(p, { ...formOf(p), role: "водій", groups: ["Склад"], alert: true }))
    .toEqual({ id: null, person_id: "7", name: "А", role: "водій", groups: ["Склад"], note: "", team: false, alert: true, was: formOf(p) })
  expect([keyOf(p), keyOf(person({ id: 3 })), keyOf(person({ id: 3, person_id: null }))]).toEqual(["7", "7", "d3"])
})
