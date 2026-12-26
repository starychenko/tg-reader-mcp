// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { readdirSync, readFileSync } from "node:fs"
import path from "node:path"
import { expect, it } from "vitest"
import type { Chat, Opens } from "@/lib/api"
import { allQuestion, folderQuestion, foldersOf, hideQuestion, onlyQuestion, together, wouldLose } from "./sight"

const opens = (n: number, ...byAgent: string[]): Opens => ({
  n, by_agent: byAgent.length, scheduled: n, chats: [...byAgent.map((id) => ({ id, title: id, by_agent: true })), { id: "z", title: "z", by_agent: false }],
})

it("changes what the agent sees through one place alone, where a question can be asked before a chat is hidden", () => {
  const src = path.resolve(import.meta.dirname, "../.."), calls: string[] = []
  for (const name of readdirSync(src, { recursive: true, encoding: "utf8" }).filter((f) => /\.tsx?$/.test(f) && !f.endsWith(".test.ts")))
    for (const line of readFileSync(path.join(src, name), "utf8").split("\n")) if (/\bapi\.(closeChat|showChats|showFolder|showOnlyChosen|allowWriting)\(/.test(line)) calls.push(line)
  expect(calls.length).toBeGreaterThanOrEqual(5)
  expect(calls.filter((line) => !/changeSight\(\(cancel\) => api\.\w+\(.*, cancel\), /.test(line))).toEqual([])
})

it("lists the folders of Telegram and those chosen that are gone from it", () => {
  const folders = [{ name: "робота", found: true, n: 4 }, { name: "Стара", found: false, n: 0 }]
  expect(foldersOf({ only: true, folders, all: ["Робота", "Дім"] })).toEqual([
    { name: "Робота", picked: true, gone: false, n: 4 }, { name: "Дім", picked: false, gone: false, n: undefined }, { name: "Стара", picked: true, gone: true },
  ])
  // Telegram lets two folders have one name: chosen by it, they are one here
  expect(foldersOf({ only: true, folders: [], all: ["Дім", "Дім"] })).toHaveLength(1)
  // the folders are not read yet: nothing is known to be gone
  expect(foldersOf({ only: true, folders: [{ name: "Робота", found: false, n: 0 }], all: [] })).toEqual([{ name: "Робота", picked: true, gone: false }])
})

it("puts what several accounts would show together, what the agent has moved first, with the account beside the name", () => {
  const all = together([{ account: "Робочий", opens: opens(5, "a") }, { account: "Крамниця", opens: opens(2, "b") }])
  expect([all.n, all.by_agent, all.scheduled, all.chats.map((c) => [c.id, c.account])]).toEqual([7, 2, 7, [["a", "Робочий"], ["b", "Крамниця"], ["z", "Робочий"], ["z", "Крамниця"]]])
  expect(together([{ account: "Робочий", opens: opens(5, "a") }]).chats.every((c) => c.account === undefined)).toBe(true)
})

it("asks before a folder is shown: how many chats, that later ones follow, and how many the agent has put there itself", () => {
  expect(folderQuestion("Дім", opens(3))).toMatchObject({ title: 'Показати агентові папку "Дім"?', text: "Агент побачить ще 3 чати, а згодом і все, що потрапить у цю папку." })
  expect(folderQuestion("Дім", opens(3, "a", "b")).text).toMatch(/цю папку\.\n\nСпершу глянь на позначені \(2\): агент додав їх у папку, .*вони можуть бути тут через це/)
})

it("asks before only what is chosen is shown: what that is now, and where the agent loses the permission to write at once", () => {
  const quiet = { ...opens(24), scheduled: 0 }
  expect(onlyQuestion({ ...quiet, by_agent: 1 }, 0, 0).text).toMatch(/^Агент бачитиме 24 чати, .*\n\n.*позначені \(1\)/)
  expect(onlyQuestion(quiet, 0, 0).text).not.toMatch(/позначені|дозвіл|дозволено|відклали/)
  expect(onlyQuestion(quiet, 0, 0)).not.toHaveProperty("tick")
  expect(onlyQuestion({ n: 0, by_agent: 0, scheduled: 0, chats: [] }, 2, 0).text).toMatch(/не бачитиме жодного чату.*\n\n.*сховаються: 2\. .*не повернеться/)
  expect(onlyQuestion(quiet, 2, 1).text).toMatch(/писати одразу в чатах, які сховаються: 2\. Будити застосунки дозволено чатам, які сховаються: 1\. Цей дозвіл зникне і разом з чатом не повернеться\.$/)
  expect(onlyQuestion(quiet, 0, 1).text).not.toContain("писати одразу")
  const chats = [{ direct: true }, { direct: true, chosen: true }, { direct: true, by_folder: "Дім" }, { wakes: true }, { wakes: true }, { wakes: true, chosen: true }]
    .map((c: Partial<Chat>) => ({ chosen: false, by_folder: null, ...c }) as Chat)
  expect([wouldLose(chats, "direct"), wouldLose(chats, "wakes")]).toEqual([1, 2])
})

it("asks in the same window what to do with the messages scheduled in what will be hidden", () => {
  const both = onlyQuestion({ ...opens(3, "a"), scheduled: 5 }, 1, 0), alone = hideQuestion({ folder: null, on: true }, 5)
  expect(both.text).toMatch(/^Агент бачитиме 3 чати, .*\n\n.*позначені \(1\).*\n\n.*сховаються: 1\. .*не повернеться\.\n\nАгенти відклали повідомлення у чати, які сховаються, ще не надіслано: 5\. /)
  expect(alone.text).toMatch(/^Агенти відклали повідомлення у чати, які сховаються, ще не надіслано: 5\. /)
  expect([both, alone].map(({ title, yes, no }) => [title, yes, no])).toEqual(Array(2).fill(["Показувати агентові лише вибране?", "Лише вибране", "Лишити як є"]))
  expect([both, alone].map((q) => q.tick)).toEqual(["Скасувати відкладені повідомлення", "Скасувати ці повідомлення"])
  expect(hideQuestion({ folder: "Дім", on: false }, 2)).toMatchObject({ title: 'Сховати папку "Дім" від агента?', yes: "Сховати", tick: "Скасувати ці повідомлення" })
})

it("asks before all the chats are shown, with their number", () => {
  expect(allQuestion(157, false).text).toBe("Агент бачитиме 157 чатів: усі, крім закритих. Нові теж. Твій вибір лишиться записаним, якщо передумаєш.")
  expect(allQuestion(157, true).text).toMatch(/^Агент бачитиме 157 чатів в усіх твоїх акаунтах: усі, крім закритих\./)
})
