// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it } from "vitest"
import type { Settings } from "@/lib/api"
import { changesOf, withValues } from "./draft"
import { LEVEL, levelOf, letsWrite, LEVELS, withLevel, WRITE_QUESTION } from "./level"

const base: Settings = { groups: [{ id: "voice", title: "Голосові", shared: true, items: [] }], folders: [], used: {}, keys: [] }

it("puts what the agent may do in Telegram among the settings of the account", () => {
  const settings = withLevel({ ...base, writes: "self" })
  expect(settings.groups.map((g) => [g.id, g.shared])).toEqual([["writes", false], ["voice", true]])
  expect([levelOf(settings), "writes" in settings]).toEqual(["self", false])   // once: the saved value has one place
  expect(levelOf(withValues(settings, { [LEVEL]: "off" }))).toBe("off")
  expect(LEVELS.map((l) => l.id)).toEqual(["off", "self", "send"])
})

it("is a change like any other, put back it is none", () => {
  const { groups } = withLevel({ ...base, writes: "self" })
  expect(changesOf(groups, { [LEVEL]: "send" })).toEqual({ values: { writes: "send" }, errors: {}, n: 1 })
  expect(changesOf(groups, { [LEVEL]: "self" }).n).toBe(0)
})

it("says before the yes that a deletion is confirmed, but for what the agent takes back of its own, and that the chats chosen before begin to work", () => {
  expect(WRITE_QUESTION.text).toMatch(/Видалення теж підтверджуєш; без питання агент прибере лише те, що сам/)
  expect(WRITE_QUESTION.text).toMatch(/уже дозволено писати одразу.*почне одразу/)
})

it("does not promise that the agent writes to any chat: it writes at once where that is allowed, and only to chats it sees", () => {
  expect(LEVELS.find((l) => l.id === "send")!.about).toMatch(/одразу в чатах, де ти це дозволиш, в інших, які він бачить, після/)
})

it("asks before messages are allowed, not when less is", () => {
  expect([letsWrite({ writes: "send", round: true }), letsWrite({ writes: "self" }), letsWrite({ writes: "off" }), letsWrite({ round: true })]).toEqual([true, false, false, false])
})
