// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { BotIcon, HandshakeIcon, MessagesSquareIcon, SettingsIcon, SmartphoneIcon, UsersIcon, type LucideIcon } from "lucide-react"
import type { MouseEvent } from "react"
import { Badge } from "@/components/ui/badge"
import {
  Sidebar, SidebarContent, SidebarFooter, SidebarGroup, SidebarGroupContent, SidebarHeader, SidebarMenu, SidebarMenuButton, SidebarMenuItem,
  SidebarRail, useSidebar,
} from "@/components/ui/sidebar"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { tr } from "@/lib/lang"
import { AccountSwitcher } from "./account-switcher"
import type { ShellProps } from "./app-shell"
import { CollectorState } from "./collector-state"
import { ThemeMenu } from "./theme-menu"
import { PAGE_NAME, PAGES, pages, type Page } from "./use-page"
import { waitingText } from "./waiting"

const ICON: Record<Page, LucideIcon> = {
  chats: MessagesSquareIcon, agent: BotIcon, people: UsersIcon, decisions: HandshakeIcon, accounts: SmartphoneIcon, settings: SettingsIcon,
}

/** The number of requests at the item of the agent; a dot where the menu is narrow. The link says it in words. */
const WaitingBadge = ({ n }: { n: number }) => (
  <span aria-hidden className="pointer-events-none absolute inset-y-0 right-2 flex items-center group-data-[collapsible=icon]:inset-auto group-data-[collapsible=icon]:top-1 group-data-[collapsible=icon]:right-1">
    <Badge className="h-5 min-w-5 px-1.5 tabular-nums group-data-[collapsible=icon]:hidden">{n}</Badge>
    <span className="hidden size-2 rounded-full bg-primary group-data-[collapsible=icon]:block" />
  </span>
)

const AUTHOR = "Yevhenii Starychenko", SOURCE = "https://github.com/starychenko/tg-reader-mcp"

/** The legal notice of the program, also the way to its source: NOTICE. Where the menu is narrow, the sign alone, with the rest in a tooltip. */
const Author = () => (
  <>
    <p className="px-2 pb-1 text-xs whitespace-nowrap text-muted-foreground group-data-[collapsible=icon]:hidden">
      © 2026 <a href={SOURCE} target="_blank" rel="noreferrer" className="touch-target underline-offset-4 hover:underline">{AUTHOR}</a>
    </p>
    <Tooltip>
      <TooltipTrigger asChild>
        <a href={SOURCE} target="_blank" rel="noreferrer" aria-label={`© 2026 ${AUTHOR}`}
          className="hidden h-8 items-center justify-center rounded-md text-sm text-muted-foreground ring-sidebar-ring outline-hidden hover:bg-sidebar-accent focus-visible:ring-2 touch:h-11 group-data-[collapsible=icon]:flex">©</a>
      </TooltipTrigger>
      <TooltipContent side="right">© 2026 {AUTHOR}</TooltipContent>
    </Tooltip>
  </>
)

export function AppSidebar({ page, accounts, status, saving, waiting, onConnect }: ShellProps) {
  const { setOpenMobile } = useSidebar()
  const none = accounts.list?.length === 0   // then no state is asked for, and the line would say "Loading..." for ever
  const go = (e: MouseEvent, to: Page) => {
    const elsewhere = e.ctrlKey || e.metaKey || e.shiftKey || e.altKey   // another tab or window: this page stays
    if (!elsewhere && pages().asks(to)) e.preventDefault()
    setOpenMobile(false)
  }
  return (
    <Sidebar variant="inset" collapsible="icon">
      <SidebarHeader>
        <AccountSwitcher accounts={accounts} disabled={saving} onConnect={() => { setOpenMobile(false); onConnect() }} />
      </SidebarHeader>
      <SidebarContent>
        <SidebarGroup>
          <SidebarGroupContent>
            <nav aria-label={tr("Pages", "Розділи")}>
              <SidebarMenu>
                {PAGES.map((to) => {
                  const Icon = ICON[to], calls = to === "agent" && waiting > 0
                  return (
                    <SidebarMenuItem key={to}>
                      <SidebarMenuButton asChild isActive={to === page} tooltip={calls ? waitingText(waiting) : PAGE_NAME[to]} className="h-9 touch:h-11">
                        <a href={`#${to}`} aria-current={to === page ? "page" : undefined} aria-label={calls ? waitingText(waiting) : undefined} onClick={(e) => go(e, to)}>
                          <Icon /><span>{PAGE_NAME[to]}</span>
                        </a>
                      </SidebarMenuButton>
                      {calls && <WaitingBadge n={waiting} />}
                    </SidebarMenuItem>
                  )
                })}
              </SidebarMenu>
            </nav>
          </SidebarGroupContent>
        </SidebarGroup>
      </SidebarContent>
      <SidebarFooter>
        <SidebarMenu>
          {!none && <CollectorState status={status} accounts={accounts} />}
          <ThemeMenu />
        </SidebarMenu>
        <Author />
      </SidebarFooter>
      <SidebarRail />
    </Sidebar>
  )
}
