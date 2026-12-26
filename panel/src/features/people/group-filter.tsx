// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Count } from "@/components/view-switch"
import { useMenu } from "@/hooks/use-menu"
import type { PeopleGroup } from "@/lib/api"
import { tr } from "@/lib/lang"

/** A long name takes two lines: a list wider than a phone would be cut at its edge. */
export const GROUP_LIST = "max-w-[min(28rem,calc(100vw-1.25rem))] wrap-anywhere"

/** Leaves the people of one group in the list. */
export function GroupFilter({ groups, counts, all, value, onChange }: {
  groups: PeopleGroup[]
  /** how many of the shown people each group has, by its name */
  counts: ReadonlyMap<string, number>
  /** how many there are without the filter: a person of two groups is one */
  all: number
  value: number | null
  onChange: (id: number | null) => void
}) {
  const menu = useMenu()
  return (
    <Select {...menu} value={String(value)} onValueChange={(v) => onChange(v === "null" ? null : Number(v))}>
      <SelectTrigger aria-label={tr("Group of people", "Група людей")} className="min-w-0 flex-1 *:data-[slot=select-value]:min-w-0 @xl:max-w-52">
        <SelectValue />
      </SelectTrigger>
      <SelectContent className={GROUP_LIST}>
        <SelectItem value="null">{tr("All groups", "Усі групи")}<Count n={all} active={value == null} /></SelectItem>
        {groups.map(({ id, name }) => <SelectItem key={id} value={String(id)}><span className="min-w-0 [[data-slot=select-value]_&]:truncate">{name}</span><Count n={counts.get(name) ?? 0} active={id === value} /></SelectItem>)}
      </SelectContent>
    </Select>
  )
}
