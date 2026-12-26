// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { ReactNode } from "react"
import { Separator } from "@/components/ui/separator"
import { Spinner } from "@/components/ui/spinner"

/** Floats over the lower edge of a page, a short one too: the messages stay clear of that place (app.tsx). Shown while something
 *  waits for a decision: how many, then the buttons. */
export function FloatingBar({ label, name, n, busy, keepName, children }: {
  label: string; name: string; n: number; busy: boolean
  /** there is room for the word on a phone too */
  keepName?: boolean
  children: ReactNode
}) {
  return (
    <div role="region" aria-label={label} data-bar="bottom"
      className="sticky bottom-4 z-10 mx-auto mt-auto flex max-w-full animate-in items-center gap-1 rounded-xl border bg-popover p-1.5 shadow-lg duration-200 fade-in slide-in-from-bottom-2 max-sm:w-full max-sm:flex-wrap">
      <span role="status" className="flex items-center gap-2 px-2.5 text-sm font-medium whitespace-nowrap tabular-nums max-sm:mr-auto max-sm:px-1.5">
        {busy && <Spinner />}<span className={keepName ? undefined : "max-sm:sr-only"}>{name}</span><span className={keepName ? "-ml-1" : "sm:-ml-1"}>{n}</span>
      </span>
      <Separator orientation="vertical" className="data-[orientation=vertical]:h-5 max-sm:hidden" />
      {children}
    </div>
  )
}
