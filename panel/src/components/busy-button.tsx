// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { ComponentProps } from "react"
import { Button } from "@/components/ui/button"
import { cn } from "@/lib/utils"

/** While busy it takes no presses but keeps the focus: `disabled` would throw the keyboard to the top of the page. Nor does it send its
    form: Enter in a field presses it as well. */
export const BusyButton = ({ busy, onClick, className, ...props }: ComponentProps<typeof Button> & { busy: boolean }) =>
  <Button {...props} aria-disabled={busy} onClick={busy ? (e) => e.preventDefault() : onClick} className={cn("aria-disabled:pointer-events-none aria-disabled:opacity-50", className)} />
