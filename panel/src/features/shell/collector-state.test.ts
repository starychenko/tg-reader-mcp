// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it, vi } from "vitest"
import type { AccountsState } from "@/features/accounts/use-accounts"
import type { StatusQuery } from "@/features/status/use-status"
import type { Status } from "@/lib/api"
import { describeCollector } from "./collector-state"

vi.mock("@/components/ui/sidebar", () => ({}))   // asks for the width of the window, and there is none here

const down = new Error("база не відповідає"), at = new Date().toISOString()
const data = { session: "ok", session_at: at, heartbeat: at, problems: [] } as unknown as Status
const text = (status: { data?: Status; error?: Error }, accounts: Partial<AccountsState>) =>
  describeCollector(status as StatusQuery, { current: "1", several: false, error: null, ...accounts } as AccountsState).text

it("does not wait for a state that nobody asks for: the list of accounts has not come", () => {
  expect(text({}, { current: null, error: down })).toBe("Не вдалося отримати дані")
  expect(text({}, { current: null })).toBe("Завантаження...")
})

it("tells the state of the account in the address without the list", () => {
  expect(text({}, { error: down })).toBe("Завантаження...")
  expect(text({ data }, { error: down })).toBe("Збирач працює")
  expect(text({ error: down }, {})).toBe("Не вдалося отримати дані")
})
