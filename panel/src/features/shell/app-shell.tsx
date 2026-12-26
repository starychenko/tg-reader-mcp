// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useState, type ReactNode } from "react"
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar"
import type { AccountsState } from "@/features/accounts/use-accounts"
import type { StatusQuery } from "@/features/status/use-status"
import { AppSidebar } from "./app-sidebar"
import { Waiting } from "./waiting"
import type { Page } from "./use-page"

const KEY = "sidebar"

function wasOpen() {
  try { const v = localStorage.getItem(KEY); if (v) return v === "open" } catch { /* private mode */ }
  return window.innerWidth >= 1024   // a tablet starts with the narrow one
}

export interface ShellProps {
  page: Page
  accounts: AccountsState
  status: StatusQuery
  /** chats are being saved: leaving the page now would cut that off */
  saving: boolean
  /** how many requests of the agent wait for the owner */
  waiting: number
  onConnect: () => void
}

export function AppShell({ children, ...props }: ShellProps & { children: ReactNode }) {
  const [open, setOpen] = useState(wasOpen)
  const keep = (value: boolean) => {
    setOpen(value)
    try { localStorage.setItem(KEY, value ? "open" : "closed") } catch { /* private mode: for this visit only */ }
  }
  return (
    <SidebarProvider open={open} onOpenChange={keep}>
      <AppSidebar {...props} />
      <SidebarInset tabIndex={-1} className="min-w-0 outline-none md:border"><Waiting value={props.waiting}>{children}</Waiting></SidebarInset>
    </SidebarProvider>
  )
}
