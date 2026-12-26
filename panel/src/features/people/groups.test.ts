// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it } from "vitest"
import type { PeopleGroup, Person } from "@/lib/api"
import { deleteQuestion, GROUP, mergeQuestion, offerGroups, tidy, withTyped } from "./groups"

const GROUPS: PeopleGroup[] = ["Apple", "Apple Львів", "Логістика", "Порожня", "Склад"].map((name, i) => ({ id: i + 1, name, count: [5, 1, 9, 0, 5][i]! }))
const people = (...groups: string[][]) => groups.map((g, i) => ({ id: i + 1, name: `Людина ${i + 1}`, groups: g }) as Person)

it("offers the groups the person is not in, the most used first", () => {
  expect(offerGroups(GROUPS, [], "")).toEqual({ found: ["Логістика", "Apple", "Склад", "Apple Львів", "Порожня"], create: null, chosen: null })
  expect(offerGroups(GROUPS, ["Логістика", "Склад"], " ").found).toEqual(["Apple", "Apple Львів", "Порожня"])
})

it("offers to create only a name that no group has, whatever the case and the spaces", () => {
  expect(offerGroups(GROUPS, [], "  apple  ЛЬВІВ ")).toEqual({ found: ["Apple Львів"], create: null, chosen: null })
  expect(offerGroups(GROUPS, [], "СКЛАД")).toEqual({ found: ["Склад"], create: null, chosen: null })
  expect(offerGroups(GROUPS, [], " скл  ад ")).toEqual({ found: [], create: "скл ад", chosen: null })
  expect(offerGroups(GROUPS, [], "app")).toEqual({ found: ["Apple", "Apple Львів"], create: "app", chosen: null })
})

it("puts the very name that is typed first: Enter takes the first one", () => {
  const all = [{ id: 1, name: "Нова пошта", count: 9 }, { id: 2, name: "Нова", count: 0 }]
  expect(offerGroups(all, [], "нова").found).toEqual(["Нова", "Нова пошта"])
})

it("says that a name is chosen already, also one that is not saved yet, in place of offering it", () => {
  expect(offerGroups(GROUPS, ["Apple"], "apple")).toEqual({ found: ["Apple Львів"], create: null, chosen: "Apple" })
  expect(offerGroups(GROUPS, ["Нова"], "НОВА")).toEqual({ found: [], create: null, chosen: "Нова" })
})

it("offers nothing more to a person with as many groups as may be", () => {
  const full = Array.from({ length: GROUP.perPerson }, (_, i) => `Група ${i + 1}`)
  expect(offerGroups(GROUPS, full, "")).toEqual({ found: [], create: null, chosen: null })
  expect(offerGroups(GROUPS, full, "нова")).toEqual({ found: [], create: null, chosen: null })
})

it("saves a typed name that is a group as chosen, and never loses or creates another one silently", () => {
  expect(withTyped(GROUPS, ["Склад"], " ")).toEqual(["Склад"])
  expect(withTyped(GROUPS, ["Склад"], "apple")).toEqual(["Склад", "Apple"])
  expect(withTyped(GROUPS, ["Склад", "Нова"], "нова")).toEqual(["Склад", "Нова"])
  expect(withTyped(GROUPS, ["Склад"], "app")).toBeNull()
  expect(tidy("  Нова \n пошта ")).toBe("Нова пошта")
})

it("tells before a merge how many people move, without those who are there already", () => {
  const [apple, , , empty, stock] = GROUPS as [PeopleGroup, PeopleGroup, PeopleGroup, PeopleGroup, PeopleGroup]
  const text = (from: PeopleGroup, ...groups: string[][]) => mergeQuestion(from, stock, people(...groups)).text
  expect(text(apple, ["Apple"], ["Apple", "Склад"], ["Склад"], [])).toBe('У групу "Склад" перейде 1 людина з групи "Apple", ще 1 уже там. Групи "Apple" більше не буде.')
  expect(text(apple, ["Apple"], ["Apple"])).toBe('У групу "Склад" перейдуть 2 людини з групи "Apple". Групи "Apple" більше не буде.')
  expect(text(apple, ["Apple", "Склад"], ["Склад"])).toBe('Усі з групи "Apple" вже є в групі "Склад". Групи "Apple" більше не буде.')
  expect(text(empty, ["Склад"])).toBe('У групі "Порожня" нікого немає. Її більше не буде.')
})

it("tells before a deletion that the people stay", () => {
  expect(deleteQuestion(GROUPS[0]!).text).toBe('Групи "Apple" більше не буде. Її люди (5) лишаться в довіднику.')
  expect(deleteQuestion(GROUPS[3]!).text).toBe('Групи "Порожня" більше не буде. У ній нікого немає.')
})
