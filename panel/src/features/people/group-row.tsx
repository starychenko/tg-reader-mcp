// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { EllipsisIcon, MergeIcon, PencilIcon, Trash2Icon } from "lucide-react"
import { Button } from "@/components/ui/button"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Spinner } from "@/components/ui/spinner"
import { useMenu } from "@/hooks/use-menu"
import type { PeopleGroup } from "@/lib/api"
import { GroupForm } from "./group-form"
import { tr } from "@/lib/lang"
import { GROUP_LIST } from "./group-filter"
import { persons } from "./groups"

/** What is being done with a group in its own row. */
export type RowEdit = "rename" | "merge"

export interface GroupRowProps {
  account: string
  group: PeopleGroup
  groups: PeopleGroup[]
  /** is the window there */
  open: boolean
  how: RowEdit | null
  /** it is being merged or deleted now */
  busy: boolean
  onOpen: (how: RowEdit | null) => void
  onMerge: (into: PeopleGroup) => void
  onDelete: () => void
}

function GroupMenu({ group, groups, busy, onOpen, onDelete }: GroupRowProps) {
  const menu = useMenu()
  return (
    <DropdownMenu {...menu} open={menu.open && !busy}>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon-sm" className="shrink-0" aria-disabled={busy} aria-label={tr(`Actions for the group ${group.name}`, `Дії з групою ${group.name}`)}>
          {busy ? <Spinner /> : <EllipsisIcon />}
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem onSelect={() => onOpen("rename")}><PencilIcon /> {tr("Rename", "Перейменувати")}</DropdownMenuItem>
        {groups.length > 1 && <DropdownMenuItem onSelect={() => onOpen("merge")}><MergeIcon /> {tr("Merge into another", "Обʼєднати з іншою")}</DropdownMenuItem>}
        <DropdownMenuSeparator />
        <DropdownMenuItem variant="destructive" onSelect={onDelete}><Trash2Icon /> {tr("Delete", "Видалити")}</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

/** Choosing the group asks at once: the question says what will happen. But after the key press is over: the same Enter that chose the
    group would press the button of the question, which has the focus by then. */
function MergeInto({ group, groups, onOpen, onMerge }: GroupRowProps) {
  const menu = useMenu()
  return (
    <div className="flex items-center gap-2">
      <Select {...menu} value="" onValueChange={(id) => { setTimeout(() => onMerge(groups.find((g) => String(g.id) === id)!)) }}>
        <SelectTrigger autoFocus aria-label={tr(`Merge ${group.name} into a group`, `Обʼєднати ${group.name} з групою`)} className="w-0 flex-1">
          <SelectValue placeholder={tr("Merge into a group...", "Обʼєднати з групою...")} />
        </SelectTrigger>
        <SelectContent className={GROUP_LIST}>{groups.filter((g) => g.id !== group.id).map((g) => <SelectItem key={g.id} value={String(g.id)}>{g.name}</SelectItem>)}</SelectContent>
      </Select>
      <Button variant="outline" onClick={() => onOpen(null)}>{tr("Cancel", "Скасувати")}</Button>
    </div>
  )
}

export function GroupRow(props: GroupRowProps) {
  const { group, how } = props
  if (how === "rename") return <li className="py-2"><GroupForm {...props} onClose={() => props.onOpen(null)} /></li>
  return (
    <li className="grid gap-2 py-2">
      <div className="flex min-h-8 items-center gap-3 touch:min-h-10">
        <span className="min-w-0 flex-1 text-sm font-medium wrap-anywhere">{group.name}</span>
        <span className="text-sm whitespace-nowrap text-muted-foreground tabular-nums">{group.count ? persons(group.count) : tr("nobody", "нікого")}</span>
        {!how && <GroupMenu {...props} />}
      </div>
      {how === "merge" && <MergeInto {...props} />}
    </li>
  )
}
