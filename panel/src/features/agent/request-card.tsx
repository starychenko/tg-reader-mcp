// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { BusyButton } from "@/components/busy-button"
import type { AgentRequest } from "@/lib/api"
import { moment } from "@/lib/format"
import { tr } from "@/lib/lang"
import { AccountBadge, StateBadge } from "./agent-parts"
import { isOpen, kindOf } from "./requests"

export const cardId = (id: number) => `request-${id}`

/** A request with its whole text: the owner says yes to all of it, so nothing is folded. The lower edge is as high with the buttons
    as with what has become of the request, for the cards below to stay where they are. */
export function RequestCard({ request: r, busy, onAnswer }: {
  request: AgentRequest
  /** the answer is on its way, or the page has just changed: no press is taken */
  busy: boolean
  onAnswer: (approve: boolean) => void
}) {
  const { name, icon: Icon, deletes } = kindOf(r.kind), id = cardId(r.id)
  return (
    <li id={id} tabIndex={-1} aria-labelledby={`${id}-name`} className="rounded-xl border bg-card outline-none focus-visible:ring-[3px] focus-visible:ring-ring">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-4 pt-3.5 @xl:px-5">
        <h3 id={`${id}-name`} className="flex items-center gap-2 text-sm font-medium"><Icon aria-hidden className="size-4 shrink-0 text-muted-foreground" />{name}</h3>
        <span className="text-xs whitespace-nowrap text-muted-foreground tabular-nums">#{r.id}, {moment(r.at)}</span>
        <AccountBadge title={r.account} />
      </div>
      <p className="max-w-[90ch] px-4 pt-2 pb-4 text-sm leading-relaxed wrap-anywhere whitespace-pre-wrap @xl:px-5">{r.text}</p>
      <div className="flex min-h-15 items-center gap-3 border-t px-4 py-2.5 @xl:px-5">
        {isOpen(r) && (
          <>
            <BusyButton variant="outline" className="@max-lg:flex-1" busy={busy} onClick={() => onAnswer(false)}
              aria-label={tr(`Decline the request #${r.id}`, `Відхилити запит #${r.id}`)}>{tr("Decline", "Відхилити")}</BusyButton>
            <BusyButton variant={deletes ? "destructive" : "default"} className="@max-lg:flex-1" busy={busy} onClick={() => onAnswer(true)}
              aria-label={tr(`Confirm the request #${r.id}`, `Підтвердити запит #${r.id}`)}>{tr("Confirm", "Підтвердити")}</BusyButton>
          </>
        )}
        <div role="status" className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 empty:hidden">
          {!isOpen(r) && <><StateBadge request={r} />{r.result && <span className="text-sm wrap-anywhere">{r.result}</span>}</>}
        </div>
      </div>
    </li>
  )
}
