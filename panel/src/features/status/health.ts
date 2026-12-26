// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Account, Status } from "@/lib/api"
import { moment } from "@/lib/format"
import { tr } from "@/lib/lang"

export type Tone = "ok" | "wait" | "bad"
export type AccountState = "ok" | "start" | "login" | "quiet"

const LATE_MS = 15 * 60_000

export const STATE_TEXT: Record<AccountState, string> = {
  ok: tr("working", "працює"), start: tr("starting", "запускається"), login: tr("new sign-in needed", "потрібен новий вхід"), quiet: tr("collector is silent", "збирач мовчить"),
}
export const STATE_TONE: Record<AccountState, Tone> = { ok: "ok", start: "wait", login: "bad", quiet: "bad" }

/** The state of an account, from the list of accounts or from the status of the page. */
export function stateOf(a: Pick<Account, "session" | "session_at" | "heartbeat">, now = Date.now()): AccountState {
  if (a.session === "none" || a.session === "revoked") return "login"
  const late = (t: string | null) => !t || now - Date.parse(t) > LATE_MS
  if (!late(a.heartbeat)) return "ok"
  return late(a.session_at) ? "quiet" : "start"
}

/** Without a login the collector still turns chats off and deletes, but turns none on and reads nothing. */
export const needsLogin = (s: Status | undefined) => s !== undefined && stateOf(s) === "login"

/** How soon to ask for the state again: the collector gives its first sign of life seconds after a sign-in, not at the next minute. */
export const askAgainIn = (accounts: Parameters<typeof stateOf>[0][] = []) => accounts.some((a) => stateOf(a) === "start") && 5_000

/** The line about the collector. With one account a start is told in the words of the collector, as it always was. */
export function healthOf(s: Status, several: boolean, now = Date.now()): { tone: Tone; text: string } {
  const state = stateOf(s, now)
  if (state === "login") return { tone: "bad", text: tr("New sign-in needed", "Потрібен новий вхід") }
  if (several && state === "start") return { tone: "wait", text: tr("The account is starting", "Акаунт запускається") }
  if (!s.heartbeat) return { tone: "bad", text: tr("Collector has not started yet", "Збирач ще не запускався") }
  if (now - Date.parse(s.heartbeat) > LATE_MS) return { tone: "bad", text: tr(`Collector silent since ${moment(s.heartbeat)}`, `Збирач мовчить з ${moment(s.heartbeat)}`) }
  return s.problems.length ? { tone: "wait", text: tr("Collector works, with problems", "Збирач працює, але є проблеми") }
    : { tone: "ok", text: tr("Collector is working", "Збирач працює") }
}

export const backupIsOld = (backup: string | null, now = Date.now()) => !backup || now - Date.parse(backup) > 36 * 3_600_000
