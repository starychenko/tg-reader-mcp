// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { ReactNode } from "react"
import { Card } from "@/components/ui/card"

/** A group of settings: its name and notes at the side, the rows in a card. */
export function Section({ id, title, notes, children }: { id: string; title: string; notes?: ReactNode; children: ReactNode }) {
  return (
    <section aria-labelledby={`g-${id}`} className="grid gap-3 @4xl:grid-cols-[15rem_minmax(0,1fr)] @4xl:gap-8">
      <div className="space-y-1.5 text-sm text-muted-foreground @4xl:pt-4">
        <h2 id={`g-${id}`} className="text-base font-semibold tracking-tight text-foreground">{title}</h2>
        {notes}
      </div>
      <Card className="gap-0 divide-y py-0 shadow-none">{children}</Card>
    </section>
  )
}
