// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { ReactNode } from "react"
import { ToneBadge } from "@/components/tone"
import { Badge } from "@/components/ui/badge"
import { Spinner } from "@/components/ui/spinner"
import type { AgentRequest } from "@/lib/api"
import { stateOf } from "./requests"

export function StateBadge({ request }: { request: AgentRequest }) {
  const { tone, text } = stateOf(request)
  if (request.status === "approved") return <span className="flex items-center gap-2 text-sm font-medium text-warning"><Spinner role={undefined} aria-label={undefined} aria-hidden />{text}</span>
  return tone ? <ToneBadge tone={tone}>{text}</ToneBadge> : <Badge variant="outline" className="text-muted-foreground">{text}</Badge>
}

/** Whose Telegram it is about; nothing with one account. */
export const AccountBadge = ({ title }: { title: string | null }) =>
  title && <Badge variant="outline" title={title} className="max-w-full font-normal"><span className="truncate">{title}</span></Badge>

export const Heading = ({ id, children }: { id: string; children: ReactNode }) =>
  <h2 id={id} className="flex items-center gap-2 text-base font-semibold tracking-tight">{children}</h2>
