// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { ReactNode } from "react"
import { Badge } from "@/components/ui/badge"
import type { Tone } from "@/features/status/health"
import { cn } from "@/lib/utils"

const DOT: Record<Tone, string> = { ok: "bg-green-500", wait: "bg-amber-500", bad: "bg-red-500" }
const BADGE: Record<Tone, string> = {
  ok: "bg-success/12 text-success", wait: "bg-warning/14 text-warning", bad: "bg-destructive/12 text-destructive",
}

export const ToneDot = ({ tone, className }: { tone: Tone; className?: string }) =>
  <span aria-hidden className={cn("size-2 shrink-0 rounded-full", DOT[tone], className)} />

export const ToneBadge = ({ tone, children }: { tone: Tone; children: ReactNode }) =>
  <Badge variant="secondary" className={cn("shrink whitespace-normal", BADGE[tone])}><ToneDot tone={tone} className="size-1.5" />{children}</Badge>
