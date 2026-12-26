// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useState } from "react"
import { tr } from "@/lib/lang"
import { cn } from "@/lib/utils"

/** Does the text surely take more than the lines a list shows of it, on the widest page too? */
export const isLong = (text: string) => text.length > 600 || text.split("\n").length > 7

/** A text written by somebody, as it is written; of a long one the first lines, until the rest is asked for. */
export function LongText({ text, className }: { text: string; className?: string }) {
  const [open, setOpen] = useState(false), long = isLong(text)
  return (
    <div className={className}>
      <p className={cn("max-w-[90ch] text-sm wrap-anywhere whitespace-pre-wrap", long && !open && "line-clamp-4")}>{text}</p>
      {long && (
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
          className="touch-target mt-1 rounded-sm text-sm font-medium text-brand underline-offset-4 outline-none hover:underline focus-visible:ring-[3px] focus-visible:ring-ring">
          {open ? tr("Show less", "Згорнути") : tr("Show in full", "Показати повністю")}
        </button>
      )}
    </div>
  )
}
