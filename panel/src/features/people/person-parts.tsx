// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { BellRingIcon, PencilIcon, UserPlusIcon, UsersIcon } from "lucide-react"
import { Avatar, AvatarFallback } from "@/components/ui/avatar"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import type { Person } from "@/lib/api"
import { initials } from "@/lib/format"
import { tr } from "@/lib/lang"

/** What a row of the table and a card of the narrow list get. */
export interface PersonItemProps { person: Person; onEdit: () => void }

export const PersonAvatar = ({ name }: { name: string }) =>
  <Avatar aria-hidden className="size-8"><AvatarFallback className="text-xs font-medium text-muted-foreground">{initials(name)}</AvatarFallback></Avatar>

export function PersonFlags({ person: p }: { person: Person }) {
  return (
    <>
      {p.team && <Badge variant="secondary" className="text-muted-foreground"><UsersIcon />{tr("my team", "моя команда")}</Badge>}
      {p.alert && <Badge variant="secondary" className="bg-primary/10 text-brand dark:bg-primary/20"><BellRingIcon />{tr("urgent alerts", "термінові сповіщення")}</Badge>}
    </>
  )
}

/** The first groups of a person and how many more there are: a row stays a row. */
export function GroupBadges({ groups, most = 3 }: { groups: string[]; most?: number }) {
  const rest = groups.slice(most).join(", ")
  return (
    <>
      {groups.slice(0, most).map((g) => <Badge key={g} variant="outline" title={g} className="max-w-full font-normal"><span className="truncate">{g}</span></Badge>)}
      {rest && (
        <Badge variant="outline" title={rest} className="text-muted-foreground">
          <span aria-hidden>+{groups.length - most}</span><span className="sr-only">{tr(`and also: ${rest}`, `і ще: ${rest}`)}</span>
        </Badge>
      )}
    </>
  )
}

/** On a narrow screen the pencil is enough; putting a name to a stranger is said in words everywhere. */
export function EditButton({ person: p, onEdit, narrow }: PersonItemProps & { narrow?: boolean }) {
  const fresh = p.id == null, text = fresh ? tr("Add", "Підписати") : tr("Edit", "Змінити")
  if (narrow && !fresh) return <Button variant="ghost" size="icon-sm" className="text-muted-foreground" onClick={onEdit} aria-label={`${text}: ${p.name}`}><PencilIcon /></Button>
  return (
    <Button variant={fresh ? "outline" : "ghost"} size="sm" className={fresh ? undefined : "font-normal text-muted-foreground"} onClick={onEdit} aria-label={`${text}: ${p.name}`}>
      {fresh ? <UserPlusIcon /> : <PencilIcon />}{text}
    </Button>
  )
}
