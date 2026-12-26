// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { UserIcon } from "lucide-react"
import { Avatar, AvatarFallback } from "@/components/ui/avatar"
import { initials } from "@/lib/format"
import { cn } from "@/lib/utils"

/** Initials on a tile; filled for the account this tab shows. */
export function AccountAvatar({ title, current, size }: { title: string; current?: boolean; size?: "lg" }) {
  return (
    <Avatar aria-hidden size={size} className="rounded-md">
      <AvatarFallback className={cn("rounded-md text-xs font-semibold group-data-[size=lg]/avatar:text-sm",
        current ? "bg-primary text-primary-foreground" : "bg-secondary text-secondary-foreground")}>
        {title ? initials(title) : <UserIcon className="size-4 text-current!" />}
      </AvatarFallback>
    </Avatar>
  )
}
