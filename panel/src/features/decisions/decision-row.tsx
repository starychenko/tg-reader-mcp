// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { BanIcon, EllipsisIcon, ExternalLinkIcon, PencilIcon, ReplaceIcon, Undo2Icon, type LucideIcon } from "lucide-react"
import { LongText } from "@/components/long-text"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Spinner } from "@/components/ui/spinner"
import { useMenu } from "@/hooks/use-menu"
import type { Decision } from "@/lib/api"
import { calendarDay } from "@/lib/format"
import { tr } from "@/lib/lang"
import { cn } from "@/lib/utils"
import { STATUS_NAME } from "./decisions"

export interface DecisionItemProps {
  decision: Decision
  /** its status is being changed */
  busy: boolean
  onEdit: () => void
  onStatus: (status: Decision["status"]) => void
}

const STEPS: { to: Decision["status"]; name: string; icon: LucideIcon }[] = [
  { to: "active", name: tr("Make active again", "Повернути в чинні"), icon: Undo2Icon },
  { to: "replaced", name: tr("Mark as replaced", "Позначити заміненою"), icon: ReplaceIcon },
  { to: "cancelled", name: tr("Mark as cancelled", "Позначити скасованою"), icon: BanIcon },
]

export function DecisionMenu({ decision: d, busy, onEdit, onStatus }: DecisionItemProps) {
  const menu = useMenu()
  return (
    <DropdownMenu {...menu} open={menu.open && !busy}>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon-sm" className="aria-disabled:opacity-50" aria-disabled={busy}
          aria-label={tr(`Actions for the decision: ${d.topic}`, `Дії з домовленістю: ${d.topic}`)}>
          {busy ? <Spinner /> : <EllipsisIcon />}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem onSelect={onEdit}><PencilIcon /> {tr("Edit", "Змінити")}</DropdownMenuItem>
        <DropdownMenuSeparator />
        {STEPS.filter((s) => s.to !== d.status).map(({ to, name, icon: Icon }) => <DropdownMenuItem key={to} onSelect={() => onStatus(to)}><Icon /> {name}</DropdownMenuItem>)}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

export function DecisionRow(props: DecisionItemProps) {
  const d = props.decision, on = d.status === "active"
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-4 px-4 py-3.5 @3xl:grid-cols-[6.5rem_minmax(0,1fr)_auto]">
      <time dateTime={d.decided_on} className="pt-0.5 text-sm text-muted-foreground tabular-nums @max-3xl:order-1 @max-3xl:self-center @max-3xl:pt-0 @max-3xl:text-xs">{calendarDay(d.decided_on)}</time>
      <div className="grid min-w-0 gap-1.5 @max-3xl:order-3 @max-3xl:col-span-2">
        <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
          <h2 className={cn("min-w-0 text-sm font-medium wrap-anywhere", !on && "text-muted-foreground")}>{d.topic}</h2>
          {!on && <Badge variant="outline" className="text-muted-foreground">{STATUS_NAME[d.status]}</Badge>}
        </div>
        <LongText text={d.text} className={on ? undefined : "text-muted-foreground"} />
        {d.note && <p className="max-w-[90ch] border-l-2 pl-3 text-sm wrap-anywhere whitespace-pre-wrap text-muted-foreground">{d.note}</p>}
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground empty:hidden">
          {d.who && <span className="wrap-anywhere">{d.who}</span>}
          {d.chat && <span className="wrap-anywhere">{tr(`chat "${d.chat}"`, `чат "${d.chat}"`)}</span>}
          {d.link && (
            <a href={d.link} target="_blank" rel="noreferrer" aria-label={tr(`Open in Telegram: ${d.topic}`, `Відкрити в Telegram: ${d.topic}`)}
              className="touch-target inline-flex items-center gap-1 rounded-sm font-medium text-brand underline-offset-4 outline-none hover:underline focus-visible:ring-[3px] focus-visible:ring-ring">
              {tr("Open in Telegram", "Відкрити в Telegram")}<ExternalLinkIcon aria-hidden className="size-3" />
            </a>
          )}
        </div>
      </div>
      <div className="-my-1 @max-3xl:order-2"><DecisionMenu {...props} /></div>
    </li>
  )
}
