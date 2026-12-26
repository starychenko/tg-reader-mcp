// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it } from "vitest"
import type { Status } from "@/lib/api"
import { askAgainIn, backupIsOld, healthOf, stateOf } from "./health"

const NOW = Date.parse("2026-12-24T10:00:00Z")
const ago = (min: number) => new Date(NOW - min * 60_000).toISOString()

it("tells the state of an account", () => {
  const of = (session: string | null, heartbeat: string | null, session_at: string | null) => stateOf({ session, heartbeat, session_at }, NOW)
  expect(of("ok", ago(1), ago(999))).toBe("ok")
  expect(of("revoked", ago(1), ago(1))).toBe("login")
  expect(of("none", null, null)).toBe("login")
  expect(of("ok", null, ago(2))).toBe("start")
  expect(of("ok", null, ago(60))).toBe("quiet")   // logged in, but has never got to work
  expect(of("ok", ago(60), ago(2))).toBe("start")
  expect(of("ok", ago(60), ago(60))).toBe("quiet")
})

it("describes the collector: a lost session always, the start of an account only with several", () => {
  const status = (s: Partial<Status>) => ({ session: "ok", session_at: ago(1), heartbeat: ago(1), problems: [], ...s }) as unknown as Status
  const text = (s: Partial<Status>, several = false) => healthOf(status(s), several, NOW).text
  expect(text({})).toBe("Збирач працює")
  expect(text({ problems: ["x"] })).toBe("Збирач працює, але є проблеми")
  expect(text({ heartbeat: null })).toBe("Збирач ще не запускався")
  expect(text({ heartbeat: ago(60) })).toMatch(/^Збирач мовчить з /)
  expect([text({ session: "revoked" }), text({ session: "revoked" }, true)]).toEqual(["Потрібен новий вхід", "Потрібен новий вхід"])
  expect(text({ session: "none", heartbeat: ago(60) })).toBe("Потрібен новий вхід")
  expect(text({ session: null })).toBe("Збирач працює")   // a base that has not written the session yet
  expect(text({ heartbeat: null }, true)).toBe("Акаунт запускається")
})

it("warns about an old copy", () => {
  expect([null, ago(60), ago(37 * 60)].map((t) => backupIsOld(t, NOW))).toEqual([true, false, true])
})

it("asks for the state again soon only while an account starts", () => {
  const working = { session: "ok", session_at: null, heartbeat: new Date().toISOString() }, now = working.heartbeat
  expect([askAgainIn(), askAgainIn([]), askAgainIn([working, { ...working, session: "revoked", session_at: now }])]).toEqual([false, false, false])
  expect(askAgainIn([working, { session: "ok", session_at: now, heartbeat: null }])).toBe(5_000)
})
