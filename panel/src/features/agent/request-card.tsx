// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { DownloadIcon, PaperclipIcon } from "lucide-react"
import { BusyButton } from "@/components/busy-button"
import { api, type AgentRequest } from "@/lib/api"
import { moment } from "@/lib/format"
import { tr } from "@/lib/lang"
import { AccountBadge, StateBadge } from "./agent-parts"
import { isOpen, kindOf } from "./requests"

export const cardId = (id: number) => `request-${id}`

/** What would go with the message, for the owner to open it first. The server gives it only while the request waits, so then the line
    stays where it was without a link. */
function FileLine({ request: r, file }: { request: AgentRequest; file: NonNullable<AgentRequest["file"]> }) {
  const words = <span className="min-w-0 wrap-anywhere">{file.name}, <span className="whitespace-nowrap">{file.size}</span></span>
  return (
    <p className="flex px-4 pb-4 text-sm @xl:px-5">
      {isOpen(r) ? (
        <a href={api.fileOf(r)} download={file.name} aria-label={tr(`Download the file: ${file.name}, ${file.size}`, `Завантажити файл: ${file.name}, ${file.size}`)}
          className="touch-target inline-flex min-w-0 items-start gap-2 rounded-sm font-medium text-brand underline-offset-4 outline-none hover:underline focus-visible:ring-[3px] focus-visible:ring-ring">
          <DownloadIcon aria-hidden className="mt-0.5 size-4 shrink-0" />{words}
        </a>
      ) : (
        <span className="inline-flex min-w-0 items-start gap-2 font-medium text-muted-foreground"><PaperclipIcon aria-hidden className="mt-0.5 size-4 shrink-0" />{words}</span>
      )}
    </p>
  )
}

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
        <span className="text-xs whitespace-nowrap text-muted-foreground tabular-nums">r{r.id}, {moment(r.at)}</span>
        <AccountBadge title={r.account} />
      </div>
      <p className="max-w-[90ch] px-4 pt-2 pb-4 text-sm leading-relaxed wrap-anywhere whitespace-pre-wrap @xl:px-5">{r.text}</p>
      {r.file && <FileLine request={r} file={r.file} />}
      <div className="flex min-h-15 items-center gap-3 border-t px-4 py-2.5 @xl:px-5">
        {isOpen(r) && (
          <>
            <BusyButton variant="outline" className="@max-lg:flex-1" busy={busy} onClick={() => onAnswer(false)}
              aria-label={tr(`Decline the request r${r.id}`, `Відхилити запит r${r.id}`)}>{tr("Decline", "Відхилити")}</BusyButton>
            <BusyButton variant={deletes ? "destructive" : "default"} className="@max-lg:flex-1" busy={busy} onClick={() => onAnswer(true)}
              aria-label={tr(`Confirm the request r${r.id}`, `Підтвердити запит r${r.id}`)}>{tr("Confirm", "Підтвердити")}</BusyButton>
          </>
        )}
        <div role="status" className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 empty:hidden">
          {!isOpen(r) && <><StateBadge request={r} />{r.result && <span className="text-sm wrap-anywhere">{r.result}</span>}</>}
        </div>
      </div>
    </li>
  )
}
