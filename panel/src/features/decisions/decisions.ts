// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Decision, DecisionChange } from "@/lib/api"
import { tr } from "@/lib/lang"

export type DecisionView = Decision["status"] | "all"

export const DECISION_VIEWS: { id: DecisionView; name: string; none: string; test: (d: Decision) => boolean }[] = [
  { id: "active", name: tr("Active", "Чинні"), none: tr("No active decisions", "Чинних домовленостей немає"), test: (d) => d.status === "active" },
  { id: "replaced", name: tr("Replaced", "Замінені"), none: tr("No replaced decisions", "Замінених домовленостей немає"), test: (d) => d.status === "replaced" },
  { id: "cancelled", name: tr("Cancelled", "Скасовані"), none: tr("No cancelled decisions", "Скасованих домовленостей немає"), test: (d) => d.status === "cancelled" },
  { id: "all", name: tr("All", "Усі"), none: tr("No decisions yet", "Домовленостей ще немає"), test: () => true },
]

export const STATUS_NAME: Record<Decision["status"], string> = {
  active: tr("active", "чинна"), replaced: tr("replaced", "замінена"), cancelled: tr("cancelled", "скасована"),
}

/** The same limits as on the server, and how many the server sends at most. */
export const LIMIT = { topic: 100, text: 2000, note: 500 }, MOST = 1000

export function matchesDecision(d: Decision, query: string) {
  const q = query.trim().toLowerCase()
  return !q || [d.topic, d.text, d.who, d.chat].some((x) => (x ?? "").toLowerCase().includes(q))
}

export function countDecisions(all: Decision[], query: string) {
  const found = all.filter((d) => matchesDecision(d, query))
  return Object.fromEntries(DECISION_VIEWS.map((v) => [v.id, found.filter(v.test).length])) as Record<DecisionView, number>
}

/** The newest first, as the server sends them. */
export const decisionsOf = (all: Decision[], view: DecisionView, query: string) =>
  all.filter((d) => DECISION_VIEWS.find((v) => v.id === view)!.test(d) && matchesDecision(d, query))

export type DecisionForm = Pick<Decision, "topic" | "text" | "note">
export const formOf = ({ topic, text, note }: Decision): DecisionForm => ({ topic, text, note })

export const mistakeIn = (form: DecisionForm): { of: "topic" | "text"; text: string } | null =>
  !form.topic.trim() ? { of: "topic", text: tr("Enter a topic", "Впиши тему") }
    : !form.text.trim() ? { of: "text", text: tr("Enter what was decided", "Впиши, про що домовились") } : null

/** Only what the owner has changed, or null: what somebody else changes meanwhile in another field stays. */
export function changeOf(d: Decision, form: DecisionForm): DecisionChange | null {
  const changed = (["topic", "text", "note"] as const).filter((k) => form[k].trim() !== d[k].trim())
  return changed.length ? Object.fromEntries(changed.map((k) => [k, form[k].trim()])) : null
}
