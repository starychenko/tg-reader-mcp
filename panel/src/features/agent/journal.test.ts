// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it } from "vitest"
import type { JournalEntry } from "@/lib/api"
import { changesIn, countChanges } from "./journal"

const entry = (id: number, by: JournalEntry["by"]): JournalEntry => ({ id, at: "", text: "", by, account: null, undone: false, can_undo: false })
const all = [entry(3, "owner"), entry(2, "agent"), entry(1, "agent")]

it("leaves only what the agent did, in the order of the server", () => {
  expect([changesIn(all, "all"), changesIn(all, "agent")].map((list) => list.map((j) => j.id))).toEqual([[3, 2, 1], [2, 1]])
  expect(countChanges(all)).toEqual({ all: 3, agent: 2 })
})
