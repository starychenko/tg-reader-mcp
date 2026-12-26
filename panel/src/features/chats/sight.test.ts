// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { readdirSync, readFileSync } from "node:fs"
import path from "node:path"
import { expect, it } from "vitest"
import type { Chat, Opens } from "@/lib/api"
import { allQuestion, folderQuestion, foldersOf, onlyQuestion, together, wouldLose } from "./sight"

const opens = (n: number, ...byAgent: string[]): Opens => ({
  n, by_agent: byAgent.length, chats: [...byAgent.map((id) => ({ id, title: id, by_agent: true })), { id: "z", title: "z", by_agent: false }],
})

it("changes what the agent sees through one place alone, where a question can be asked before a chat is hidden", () => {
  const src = path.resolve(import.meta.dirname, "../.."), calls: string[] = []
  for (const name of readdirSync(src, { recursive: true, encoding: "utf8" }).filter((f) => /\.tsx?$/.test(f) && !f.endsWith(".test.ts")))
    for (const line of readFileSync(path.join(src, name), "utf8").split("\n")) if (/\bapi\.(closeChat|showChat|showFolder|showOnlyChosen)\(/.test(line)) calls.push(line)
  expect(calls.length).toBeGreaterThanOrEqual(4)
  expect(calls.filter((line) => !/changeSight\(\(\) => /.test(line))).toEqual([])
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
  expect([all.n, all.by_agent, all.chats.map((c) => [c.id, c.account])]).toEqual([7, 2, [["a", "Робочий"], ["b", "Крамниця"], ["z", "Робочий"], ["z", "Крамниця"]]])
  expect(together([{ account: "Робочий", opens: opens(5, "a") }]).chats.every((c) => c.account === undefined)).toBe(true)
})

it("asks before a folder is shown: how many chats, that later ones follow, and how many the agent has put there itself", () => {
  expect(folderQuestion("Дім", opens(3))).toMatchObject({ title: 'Показати агентові папку "Дім"?', text: "Агент побачить ще 3 чати, а згодом і все, що потрапить у цю папку." })
  expect(folderQuestion("Дім", opens(3, "a", "b")).text).toMatch(/позначені \(2\): агент додав їх у папку, .*вони можуть бути тут через це/)
})

it("asks before only what is chosen is shown: what that is now, and where the agent loses the permission to write at once", () => {
  expect(onlyQuestion(opens(24, "a"), 0).text).toMatch(/^Агент бачитиме 24 чати, .*позначені \(1\)/)
  expect(onlyQuestion(opens(24), 0).text).not.toMatch(/позначені|дозвіл/)
  expect(onlyQuestion({ n: 0, by_agent: 0, chats: [] }, 2).text).toMatch(/не бачитиме жодного чату.*сховаються: 2\. .*не повернеться/)
  const chats = [{ direct: true }, { direct: true, chosen: true }, { direct: true, by_folder: "Дім" }, { direct: false }]
  expect(wouldLose(chats.map((c) => ({ chosen: false, by_folder: null, ...c }) as Chat))).toBe(1)
})

it("asks before all the chats are shown, with their number", () => {
  expect(allQuestion(157, false).text).toBe("Агент бачитиме 157 чатів: усі, крім закритих. Нові теж. Твій вибір лишиться записаним, якщо передумаєш.")
  expect(allQuestion(157, true).text).toMatch(/^Агент бачитиме 157 чатів в усіх твоїх акаунтах: усі, крім закритих\./)
})
