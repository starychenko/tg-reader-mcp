// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useContext, type ReactNode } from "react"
import { Separator } from "@/components/ui/separator"
import { SidebarTrigger } from "@/components/ui/sidebar"
import { Waiting, waitingText } from "@/features/shell/waiting"

/** A page of the panel: the bar with its name and main action, then the content. */
export function Page({ title, about, action, children }: { title: string; about: string; action?: ReactNode; children: ReactNode }) {
  const waiting = useContext(Waiting)
  return (
    <>
      <header data-bar="top" className="sticky top-0 z-20 flex h-14 shrink-0 items-center gap-2 border-b bg-background px-3 md:rounded-t-xl md:px-5">
        <span className="relative flex">
          <SidebarTrigger className="size-8 touch:size-10" />
          {/* on a phone the menu with the number is behind this button */}
          {waiting > 0 && <span className="pointer-events-none absolute top-1.5 right-1.5 size-2 rounded-full bg-primary ring-2 ring-background md:hidden"><span className="sr-only">{waitingText(waiting)}</span></span>}
        </span>
        <Separator orientation="vertical" className="mr-2 data-[orientation=vertical]:h-4" />
        <h1 className="shrink-0 text-base font-semibold tracking-tight">{title}</h1>
        <p className="ml-2 hidden min-w-0 truncate text-sm text-muted-foreground lg:block">{about}</p>
        <div className="ml-auto flex shrink-0 items-center gap-2">{action}</div>
      </header>
      <div tabIndex={-1} className="@container mx-auto flex w-full max-w-7xl flex-1 flex-col gap-5 px-4 py-4 outline-none md:px-6 md:py-6">
        <p className="text-sm text-muted-foreground lg:hidden">{about}</p>
        {children}
      </div>
    </>
  )
}
