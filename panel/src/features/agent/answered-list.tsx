// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useState } from "react"
import { flushSync } from "react-dom"
import { LongText } from "@/components/long-text"
import { Button } from "@/components/ui/button"
import type { AgentRequest } from "@/lib/api"
import { count } from "@/lib/format"
import { tr } from "@/lib/lang"
import { AccountBadge, Heading, StateBadge } from "./agent-parts"
import { kindOf, whenOf } from "./requests"

/** The last few: the journal below tells the rest of the story. */
const FIRST = 5
const rowId = (r: AgentRequest) => `answered-${r.id}`

export function AnsweredList({ requests }: { requests: AgentRequest[] }) {
  const [all, setAll] = useState(false)
  if (!requests.length) return null
  const more = () => {
    flushSync(() => setAll(true))
    document.getElementById(rowId(requests[FIRST]!))?.focus({ preventScroll: true })   // the first of the new ones: they stand before the button
  }
  return (
    <section aria-labelledby="agent-answered" className="flex flex-col gap-3">
      <Heading id="agent-answered">{tr("Answered requests", "Відповіді на запити")}</Heading>
      <ul className="divide-y rounded-lg border">
        {requests.slice(0, all ? undefined : FIRST).map((r) => (
          <li key={r.id} id={rowId(r)} tabIndex={-1} className="grid gap-1.5 px-4 py-3 outline-none focus-visible:ring-[3px] focus-visible:ring-ring">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <StateBadge request={r} />
              <span className="text-sm font-medium">{kindOf(r.kind).name}</span>
              <span className="text-xs text-muted-foreground tabular-nums">r{r.id}, {whenOf(r)}</span>
              <AccountBadge title={r.account} />
            </div>
            <LongText text={r.text} className="text-muted-foreground" />
            {r.result && <p className="text-sm wrap-anywhere">{r.result}</p>}
          </li>
        ))}
      </ul>
      {!all && requests.length > FIRST && (
        <Button variant="outline" className="mx-auto" onClick={more}>{tr("Show more", "Показати ще")} ({count(requests.length - FIRST)})</Button>
      )}
    </section>
  )
}
