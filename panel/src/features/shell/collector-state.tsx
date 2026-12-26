// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { ToneDot } from "@/components/tone"
import { SidebarMenuItem, useSidebar } from "@/components/ui/sidebar"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import type { AccountsState } from "@/features/accounts/use-accounts"
import { healthOf, type Tone } from "@/features/status/health"
import type { StatusQuery } from "@/features/status/use-status"
import { tr } from "@/lib/lang"

/** Without an account the state is not asked for: what did not come then is the list. */
export function describeCollector(status: StatusQuery, accounts: AccountsState): { tone: Tone; text: string } {
  if (status.error || (accounts.current == null && accounts.error)) return { tone: "bad", text: tr("Could not load the data", "Не вдалося отримати дані") }
  return status.data ? healthOf(status.data, accounts.several) : { tone: "wait", text: tr("Loading...", "Завантаження...") }
}

/** The dot and the words at the foot of the sidebar; only the dot, with a tooltip, when it is narrow. */
export function CollectorState({ status, accounts }: { status: StatusQuery; accounts: AccountsState }) {
  const { tone, text } = describeCollector(status, accounts)
  const { state, isMobile } = useSidebar()
  return (
    <SidebarMenuItem>
      <Tooltip>
        <TooltipTrigger asChild>
          <p role="status" className="flex min-h-8 items-center gap-2 overflow-hidden px-2 py-1 text-sm leading-tight touch:group-data-[collapsible=icon]:px-3">
            <span className="flex size-4 shrink-0 items-center justify-center"><ToneDot tone={tone} /></span>
            <span className="group-data-[collapsible=icon]:sr-only">{text}</span>
          </p>
        </TooltipTrigger>
        <TooltipContent side="right" hidden={state !== "collapsed" || isMobile}>{text}</TooltipContent>
      </Tooltip>
    </SidebarMenuItem>
  )
}
