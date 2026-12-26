// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it } from "vitest"
import { isLong } from "./long-text"

it("folds only a text that surely takes more than its first lines", () => {
  expect([isLong("а".repeat(600)), isLong("а".repeat(601)), isLong("а\n".repeat(6)), isLong("а\n".repeat(7))]).toEqual([false, true, false, true])
})
