// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { CheckIcon, ChevronsUpDownIcon, PlusIcon } from "lucide-react"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { SidebarMenu, SidebarMenuButton, SidebarMenuItem, useSidebar } from "@/components/ui/sidebar"
import { Skeleton } from "@/components/ui/skeleton"
import { AccountAvatar } from "@/features/accounts/account-avatar"
import type { AccountsState } from "@/features/accounts/use-accounts"
import { STATE_TEXT, STATE_TONE, stateOf } from "@/features/status/health"
import { ToneDot } from "@/components/tone"
import type { Account } from "@/lib/api"
import { openAccount } from "@/lib/account-url"
import { tr } from "@/lib/lang"

function Name({ account }: { account: Account }) {
  const state = stateOf(account)
  return (
    <span className="grid min-w-0 flex-1 text-left leading-tight">
      <span className="truncate text-sm font-medium">{account.title}</span>
      <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <ToneDot tone={STATE_TONE[state]} className="size-1.5" /><span className="truncate">{STATE_TEXT[state]}</span>
      </span>
    </span>
  )
}

/** A menu, not a list box: the arrows only move, Enter or a click loads the page of the account. */
export function AccountSwitcher({ accounts, disabled, onConnect }: { accounts: AccountsState; disabled: boolean; onConnect: () => void }) {
  const { isMobile } = useSidebar()
  const { own, list } = accounts
  return (
    <SidebarMenu>
      <SidebarMenuItem>
        <DropdownMenu>
          <DropdownMenuTrigger asChild disabled={disabled}>
            <SidebarMenuButton size="lg" aria-label={tr("Telegram account", "Акаунт Telegram") + (own ? `: ${own.title}, ${STATE_TEXT[stateOf(own)]}` : "")}
              className="data-[state=open]:bg-sidebar-accent data-[state=open]:text-sidebar-accent-foreground">
              <AccountAvatar title={own?.title ?? ""} current />
              {own ? <Name account={own} />
                : list ? (
                  <span className="flex-1 truncate font-medium">{list.length ? tr("Choose an account", "Вибери акаунт") : tr("No accounts yet", "Акаунтів ще немає")}</span>
                ) : accounts.error ? <span className="flex-1 truncate">{tr("Accounts are not available", "Акаунти недоступні")}</span>
                  : <span className="flex-1 space-y-1.5"><Skeleton className="h-3.5 w-28" /><Skeleton className="h-3 w-16" /></span>}
              <ChevronsUpDownIcon className="ml-auto text-muted-foreground" />
            </SidebarMenuButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent side={isMobile ? "bottom" : "right"} align="start" sideOffset={isMobile ? 4 : 12}
            className="w-(--radix-dropdown-menu-trigger-width) min-w-64">
            <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">{tr("Telegram accounts", "Акаунти Telegram")}</DropdownMenuLabel>
            {list?.map((a) => (
              <DropdownMenuItem key={a.id} className="gap-2.5" aria-current={a === own ? "true" : undefined} onSelect={() => { if (a !== own) openAccount(a.id) }}>
                <AccountAvatar title={a.title} current={a === own} />
                <Name account={a} />
                {a === own && <CheckIcon className="text-foreground" />}
              </DropdownMenuItem>
            ))}
            <DropdownMenuSeparator />
            <DropdownMenuItem className="gap-2.5" onSelect={onConnect}>
              <span className="flex size-8 items-center justify-center rounded-md border"><PlusIcon /></span>
              {tr("Connect an account", "Підключити акаунт")}
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </SidebarMenuItem>
    </SidebarMenu>
  )
}
