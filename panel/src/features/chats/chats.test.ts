// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it } from "vitest"
import type { Chat } from "@/lib/api"
import { canAllow, canPurge, canSwitch, factsOf, noteOf, originOf, purgeText, seeMark, sightOf, wakeQuestion, writeMark, writeQuestion } from "./describe"
import { chatsOf, chosenSort, countViews, matches, nextSort, sortChats, viewOf, viewsOf } from "./views"

const chat = (c: Partial<Chat>): Chat => ({
  id: "1", kind: "user", title: "А", username: null, work: false, in_folder: false, saved: false, closed: false, pending: false, done: null, purging: false, gone: false,
  note: null, n: 0, files: 0, since: null, last: null, days: null, capped: false, hint: null, direct: false, wakes: false, own: false, sees: true, chosen: false, by_folder: null, ...c,
})
const plain = (s: string) => s.replace(/\s/g, " ")

it("finds by a part of the title or by the username", () => {
  const c = chat({ title: "Їжа та Ґаблі", username: "Food_Bot" })
  expect(["", " їжа ", "ґаб", "@food", "bot"].every((q) => matches(c, q))).toBe(true)
  expect(matches(c, "вода")).toBe(false)
})

it("puts chats into views and counts what is found", () => {
  const all = [chat({ saved: true, work: true, title: "склад" }), chat({ hint: "add" }), chat({ kind: "bot", direct: true }), chat({ direct: true, gone: true, saved: true, title: "був" })]
  expect(countViews(all, "")).toEqual({ saved: 2, sees: 4, work: 1, personal: 2, off: 2, closed: 0, direct: 1, wakes: 0, hint: 1 })
  expect(countViews(all, "склад")).toEqual({ saved: 1, sees: 1, work: 1, personal: 0, off: 0, closed: 0, direct: 0, wakes: 0, hint: 0 })
  expect(chatsOf(all, "off", "", { key: "last", down: true })).toHaveLength(2)
})

it("keeps closed chats apart from those the agent can still read online", () => {
  const all = [chat({ id: "a", closed: true, work: true }), chat({ id: "b" })]
  expect(countViews(all, "")).toMatchObject({ saved: 0, work: 1, off: 1, closed: 1 })
  expect(chatsOf(all, "off", "", { key: "last", down: true }).map((c) => c.id)).toEqual(["b"])
})

it("describes a closed chat: neither its folder nor its rule counts, what is stored can be deleted", () => {
  const closed = chat({ closed: true, in_folder: true, pending: true, n: 3 })
  expect(originOf(closed)).toBe("особистий")
  expect(noteOf(closed)).toEqual({ text: "закрито для агента", about: "closed" })
  expect(noteOf({ ...closed, gone: true })?.text).toBe("закрито для агента")
  expect(noteOf({ ...closed, purging: true })?.text).toMatch(/^видаляється/)
  expect([canSwitch(closed), canSwitch(chat({})), canPurge(closed)]).toEqual([false, true, true])
})

it("has a view of what the agent sees, and says that it does not see everything, only while it sees only what is chosen", () => {
  expect([false, true].map((only) => viewsOf(only, false).map((v) => v.id))).toEqual([
    ["saved", "work", "personal", "off", "closed", "direct", "hint"], ["saved", "sees", "work", "personal", "off", "closed", "direct", "hint"],
  ])
  const all = [chat({ id: "a" }), chat({ id: "b", sees: false }), chat({ id: "c", closed: true, sees: false })]
  expect(chatsOf(all, "sees", "", { key: "last", down: true }).map((c) => c.id)).toEqual(["a"])
  const about = (id: "saved" | "off", only: boolean) => viewOf(id).about({ regularDays: 8, noSend: false, only })
  expect([about("saved", false), about("off", false)]).toEqual(["Усе, що зараз у базі. Агент шукає саме в цих чатах.", "Ці чати агент бачить лише через онлайн-пошук."])
  for (const id of ["saved", "off"] as const) expect(about(id, true)).toMatch(/лише.*які бачить, на них є позначка/)
})

it("has a view of the chats that wake apps, with their number, only while apps can be connected", () => {
  const ids = (wakeOn: boolean) => viewsOf(false, wakeOn).map((v) => v.id)
  expect([ids(false).includes("wakes"), ids(true)]).toEqual([false, ["saved", "work", "personal", "off", "closed", "direct", "wakes", "hint"]])
  const all = [chat({ id: "a", saved: true, wakes: true }), chat({ id: "b", saved: true, wakes: true, gone: true }), chat({ id: "c", saved: true })]
  expect([countViews(all, "").wakes, chatsOf(all, "wakes", "", { key: "last", down: true }).map((c) => c.id)]).toEqual([1, ["a"]])
})

it("knows what may be done about the agent seeing a chat", () => {
  const all = [{}, { chosen: true }, { by_folder: "Робота" }, { by_folder: "Робота", chosen: true }, { closed: true, chosen: true }, { gone: true }, { gone: true, chosen: true }].map(chat)
  expect(all.map((c) => sightOf(c, true))).toEqual(["show", "hide", "folder", "folder", null, null, "hide"])
  expect(all.map((c) => sightOf(c, false))).toEqual(Array(7).fill(null))
  expect([seeMark(chat({}), false), seeMark(chat({ sees: false }), true), seeMark(chat({}), true), seeMark(chat({ by_folder: "Дім" }), true)])
    .toEqual([null, null, "агент бачить", 'бачить через папку "Дім"'])
})

it("sorts, with empty values last both ways", () => {
  const all = [chat({ id: "a", days: 3 }), chat({ id: "b" }), chat({ id: "c", days: 9 })]
  const ids = (down: boolean) => sortChats(all, { key: "days", down }).map((c) => c.id).join("")
  expect([ids(true), ids(false)]).toEqual(["cab", "acb"])
  const names = sortChats(["Я", "Є", "І", "А"].map((title) => chat({ title })), { key: "title", down: false }).map((c) => c.title)
  expect(names.join("")).toBe("АЄІЯ")
})

it("turns a column round and starts a new one with its useful end", () => {
  expect(nextSort({ key: "last", down: true }, "last")).toEqual({ key: "last", down: false })
  expect(nextSort({ key: "last", down: true }, "title")).toEqual({ key: "title", down: false })
  expect(nextSort({ key: "title", down: false }, "n")).toEqual({ key: "n", down: true })
})

it("keeps the direction when the chosen column is chosen again", () => {
  const now = { key: "last", down: true } as const
  expect(chosenSort(now, "last")).toBe(now)
  expect(chosenSort(now, "title")).toEqual({ key: "title", down: false })
})

it("describes a chat", () => {
  expect(originOf(chat({ kind: "supergroup", in_folder: true }))).toBe("група, з папки, що зберігається")
  expect(originOf(chat({ saved: true }))).toBe("особистий, додано вручну")
  expect(noteOf(chat({}))).toBeNull()
  expect(noteOf(chat({ hint: "add", pending: true }))?.about).toBe("advice")
  expect(noteOf(chat({ purging: true, pending: true }))?.text).toMatch(/^видаляється/)
  expect(noteOf(chat({ saved: true, done: false }))?.text).toBe("історія ще дочитується")
  expect([canPurge(chat({ n: 1 })), canPurge(chat({ n: 1, saved: true })), canPurge(chat({ n: 1, purging: true })), canPurge(chat({}))]).toEqual([true, false, false, false])
  expect(factsOf(chat({ n: 1200, files: 5e6, days: 12, capped: true })).map((line) => line.map(plain))).toEqual([["1 200 повідомлень", "5 МБ"], ["12+ днів за місяць"]])
  expect([1, 3, 21].map((days) => factsOf(chat({ days }))[0])).toEqual([["1 день за місяць"], ["3 дні за місяць"], ["21 день за місяць"]])
  expect(factsOf(chat({ days: 21, capped: true }))).toEqual([["21+ днів за місяць"]])
  expect(plain(purgeText(chat({ n: 1200, files: 5e6 })))).toContain("1 200 повідомлень і файли, 5 МБ. З бази зникне назавжди")
})

it("lets the agent write only to a chat it can see", () => {
  expect([chat({}), chat({ closed: true }), chat({ gone: true })].map(canAllow)).toEqual([true, false, false])
  expect(canAllow(chat({ own: true }))).toBe(false)   // what the owner writes to himself nobody else sees: there is nothing to choose
  expect([writeMark(chat({}), false), writeMark(chat({ direct: true, gone: true }), false)]).toEqual([null, null])
  expect(writeMark(chat({ direct: true }), false)).toEqual({ text: "агент пише одразу", works: true })
  expect(writeMark(chat({ direct: true }), true)).toEqual({ text: "дозвіл писати ще не діє", works: false })
})

it("does not say that the agent writes at once while messages are turned off", () => {
  const about = [false, true].map((noSend) => viewOf("direct").about({ regularDays: 8, noSend, only: false }))
  expect(about[0]).toMatch(/^Сюди агент пише одразу/)
  expect(about[1]).toMatch(/ще не діє.*вимкнено.*Налаштування/)
})

it("says before the yes that messages will not be confirmed one by one and a deletion still will, and when the yes alone changes nothing", () => {
  const texts = [false, true].map((noSend) => writeQuestion(chat({ title: "Склад" }), noSend).text)
  expect(texts.every((text) => /^"Склад": .*коли попросиш.*без.*підтвердження.*Видалення.*крім того, що агент сам/.test(text))).toBe(true)
  expect(texts.map((text) => text.includes("Поки що це нічого не змінить"))).toEqual([false, true])
})

it("says before a chat may wake apps who starts the agent there, and nothing that is not true of this chat", () => {
  const ask = (c: Partial<Chat>, noSend = false) => wakeQuestion(chat({ title: "Склад", ...c }), noSend).text
  const texts = [ask({}), ask({ kind: "bot" }), ask({ kind: "group" }), ask({ kind: "supergroup", username: "sklad" }), ask({ kind: "channel", username: "news" })]
  for (const text of texts) expect(text).toMatch(/^"Склад": кожне нове повідомлення .* запускатиме агента .*прочитає чат, .*спробувати ним керувати.*витрачає ліміти.*\n\nІншим .*одразу не пише, навіть туди, де ти це дозволив/)
  expect(texts.map((text) => /повідомлення (цієї людини|цього бота|тут від будь-кого, крім тебе,) саме/.exec(text)?.[1])).toEqual(["цієї людини", "цього бота", ...Array(3).fill("тут від будь-кого, крім тебе,")])
  expect(texts.map((text) => [text.includes("запусків буде багато"), text.includes("Група публічна")])).toEqual([[false, false], [false, false], [true, false], [false, true], [true, false]])
  expect(ask({ username: "ivan" })).not.toContain("відкрита")   // of a person it is a name, not a door
  expect(ask({ direct: true })).toContain("навіть сюди, хоч ти це й дозволив: кожне")
  expect(ask({ direct: true }, true)).toMatch(/витрачає ліміти застосунку\.$/)   // there it writes nothing, at once or not
})

it("promises nothing that takes a login before there is one", () => {
  const on = chat({ saved: true, pending: true }), read = chat({ saved: true, done: false })
  expect([on, read].map((c) => noteOf(c, true)?.text)).toEqual(["почне зберігатись після входу", "історія дочитається після входу"])
  for (const c of [chat({ pending: true }), chat({ purging: true }), chat({ hint: "add" }), chat({ gone: true })]) expect(noteOf(c, true)).toEqual(noteOf(c))   // the collector does without
})

it("says that a chat is gone from Telegram, and that it cannot be loaded again", () => {
  const gone = chat({ gone: true, saved: true, pending: true, n: 4 })
  expect(noteOf(gone)?.text).toBe("немає в Telegram")
  expect(noteOf(chat({ gone: true, purging: true }))?.text).toMatch(/^видаляється/)
  expect([canPurge(gone), canPurge({ ...gone, saved: false })]).toEqual([false, true])
  expect(purgeText(gone)).not.toContain("нічого не зміниться")
  expect(purgeText(gone)).toContain("завантажити знову не вийде")
  expect(purgeText(chat({ n: 4 }))).toContain("у самому Telegram нічого не зміниться")
})
