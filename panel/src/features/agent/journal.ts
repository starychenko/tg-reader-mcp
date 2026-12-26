// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { JournalEntry } from "@/lib/api"
import { tr } from "@/lib/lang"

export type JournalView = "all" | "agent"

export const JOURNAL_VIEWS: { id: JournalView; name: string; test: (j: JournalEntry) => boolean }[] = [
  { id: "all", name: tr("All", "Усе"), test: () => true },
  { id: "agent", name: tr("Agent only", "Лише агент"), test: (j) => j.by === "agent" },
]

export const changesIn = (journal: JournalEntry[], view: JournalView) => journal.filter(JOURNAL_VIEWS.find((v) => v.id === view)!.test)

export const countChanges = (journal: JournalEntry[]) =>
  Object.fromEntries(JOURNAL_VIEWS.map((v) => [v.id, journal.filter(v.test).length])) as Record<JournalView, number>
