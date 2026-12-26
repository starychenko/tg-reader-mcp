// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it } from "vitest"
import type { Account, Setting, Settings } from "@/lib/api"
import { changesOf, folderList, isChanged, isLost, keyState, leaveQuestion, read, scopeNote, toggleFolder, usageLines, withValues } from "./draft"

const base = { label: "", help: "", min: 0, max: 0, unit: "" }
const days: Setting = { ...base, key: "days", kind: "int", value: 90, min: 7, max: 365 }
const words: Setting = { ...base, key: "words", kind: "words", value: ["терміново", "горить"] }
const folders: Setting = { ...base, key: "folders", kind: "folders", value: ["Робота", "Склад"] }
const on: Setting = { ...base, key: "on", kind: "bool", value: true }
const settings: Settings = { groups: [{ id: "a", title: "", shared: true, items: [on, words] }, { id: "b", title: "", shared: false, items: [days, folders] }], folders: [], used: {}, keys: [] }

it("reads numbers within the limits", () => {
  expect(["7", "365", " 30 "].map((x) => read(days, x))).toEqual([{ value: 7 }, { value: 365 }, { value: 30 }])
  expect(["6", "366", "7.5", "x"].map((x) => read(days, x))).toEqual(Array(4).fill({ error: "Ціле число від 7 до 365" }))
  expect(read(days, "")).toEqual({ error: "Впиши число" })
})

it("reads words as the server keeps them", () => {
  expect(read(words, " Терміново, ,горить,")).toEqual({ value: ["терміново", "горить"] })
  expect(isChanged(words, "терміново, горить, ")).toBe(false)
  expect("error" in read(words, " , ")).toBe(true)
  expect(["error" in read(words, "а,".repeat(40)), "error" in read(words, "а,".repeat(41)), "error" in read(words, "а".repeat(61))]).toEqual([false, true, true])
})

it("counts changes and mistakes, and only them", () => {
  expect(changesOf(settings.groups, { days: "90", on: true, gone: "x" })).toEqual({ values: {}, errors: {}, n: 0 })
  expect(changesOf(settings.groups, { days: "", on: false, folders: [] }))
    .toEqual({ values: { on: false, folders: [] }, errors: { days: "Впиши число" }, n: 3 })
})

it("keeps a change over a refresh", () => {
  const draft = { days: "30" }, refreshed = withValues(settings, { days: 60, on: false })
  expect(changesOf(refreshed.groups, draft).values).toEqual({ days: 30 })
  expect(changesOf(withValues(settings, { days: 30 }).groups, draft).n).toBe(0)
})

it("lets the last folder go and keeps the order", () => {
  expect(folderList(["Нова", "Робота"], ["Робота", "Архів"])).toEqual(["Нова", "Робота", "Архів"])
  const saved = ["Робота", "Склад"], off = toggleFolder(saved, saved, "Робота", false)
  expect(toggleFolder(saved, off, "Склад", false)).toEqual([])
  expect(toggleFolder(saved, off, "Робота", true)).toEqual(saved)
  expect(toggleFolder(saved, saved, "Нова", true)).toEqual(["Робота", "Склад", "Нова"])
  expect(changesOf(settings.groups, { folders: [] }).values).toEqual({ folders: [] })
})

it("names whom a setting concerns, whatever is known by then", () => {
  const a = { id: 1, title: "Робочий" } as Account, b = { id: 2, title: "Другий" } as Account
  expect([scopeNote(true, [a], a), scopeNote(false, [a], a)]).toEqual(["", ""])
  expect([scopeNote(true, [a, b], a), scopeNote(false, [a, b], a)]).toEqual(["Спільне для всіх акаунтів.", 'Лише для акаунта "Робочий".'])
  expect([scopeNote(true, undefined, undefined), scopeNote(false, undefined, undefined)]).toEqual(["Спільне для всіх акаунтів.", "Лише для цього акаунта."])
})

it("tells what is spent and how a key does", () => {
  const u = { n: 12, hours: 1.234, usd: 0.5, waiting: null, note: "" }
  expect(usageLines("voice", u)).toEqual(["Цього місяця: 12", "1,23 год, 0,50 $ за прайсом"])
  expect(usageLines("photo", { ...u, waiting: 3 })).toEqual(["Цього місяця: 12", "0,50 $ за прайсом", "у черзі 3"])
  const key = (hint: string | null, status: string | null) => keyState({ name: "", title: "", hint, status })
  expect([key(null, null), key("abcd", "ok"), key("abcd", ""), key("abcd", "ключ не прийнято")])
    .toEqual([null, { tone: "ok", text: "працює" }, { tone: "wait", text: "перевіряється" }, { tone: "bad", text: "ключ не прийнято" }])
})

it("says what would be lost by leaving, and nothing that is on its way", () => {
  const text = (lost: boolean, keys: boolean, unsure = false) => leaveQuestion({ lost, unsure, keys }).text
  expect(text(true, false)).toBe("Змінені налаштування ще не збережено, вони пропадуть.")
  expect(text(false, true)).toBe("Вставлений ключ ще не збережено, він пропаде.")
  expect(text(true, true)).toMatch(/налаштування і вставлений ключ/)
  expect(text(false, false)).not.toContain("пропад")
  for (const lost of [true, false]) expect(text(lost, false, true)).toMatch(/^Сервер не відповів, тож невідомо, що збережено/)
  expect(text(true, true, true)).toMatch(/^Сервер не відповів.*ключ ще не збережено/)
})

it("counts as lost what was changed after the press on the button, putting back included", () => {
  expect([isLost(settings, {}, {}), isLost(settings, { days: "30" }, {}), isLost(settings, { days: "x" }, {})]).toEqual([false, true, true])
  const saving = { days: 30 }
  expect(isLost(settings, { days: "30" }, saving)).toBe(false)
  expect(isLost(settings, { days: "30", on: false }, saving)).toBe(true)
  expect(["31", "90"].map((x) => isLost(settings, { days: x }, saving))).toEqual([true, true])
})
