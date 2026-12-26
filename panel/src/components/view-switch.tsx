// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { Badge } from "@/components/ui/badge"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs"
import { useMenu } from "@/hooks/use-menu"
import { count } from "@/lib/format"
import { cn } from "@/lib/utils"

export const Count = ({ n, active }: { n: number | undefined; active: boolean }) => n == null ? <Skeleton className="h-5 w-7 rounded-full bg-foreground/7" />
  : <Badge variant="secondary" className={cn("h-5 min-w-5 px-1.5 tabular-nums", active ? "bg-primary/10 text-brand dark:bg-primary/25" : "bg-foreground/7 text-muted-foreground")}>{count(n)}</Badge>

/** The views of a list with their counts: tabs, or a select where they do not fit. */
export function ViewSwitch<Id extends string>({ label, panel, views, counts, value, onChange }: {
  label: string
  /** the id of the element that shows the chosen view */
  panel: string
  views: readonly { id: Id; name: string }[]
  counts: Record<Id, number> | undefined
  value: Id
  onChange: (id: Id) => void
}) {
  const menu = useMenu(), n = views.length
  const [tabs, select] = n > 8 ? ["@min-[77rem]:block", "@min-[77rem]:hidden"] : n > 7 ? ["@min-[69rem]:block", "@min-[69rem]:hidden"]
    : n > 6 ? ["@5xl:block", "@5xl:hidden"] : ["@3xl:block", "@3xl:hidden"]
  return (
    <>
      <Tabs value={value} onValueChange={(v) => onChange(v as Id)} className={cn("hidden", tabs)}>
        <TabsList aria-label={label}>
          {views.map(({ id, name }) => <TabsTrigger key={id} value={id} aria-controls={panel} className={n > 8 ? "px-1.5" : "px-2"}>{name}<Count n={counts?.[id]} active={id === value} /></TabsTrigger>)}
        </TabsList>
      </Tabs>
      <Select {...menu} value={value} onValueChange={(v) => onChange(v as Id)}>
        <SelectTrigger aria-label={label} className={cn("min-w-0 flex-1 @xl:max-w-64", select)}><SelectValue /></SelectTrigger>
        <SelectContent>
          {views.map(({ id, name }) => <SelectItem key={id} value={id}>{name}<Count n={counts?.[id]} active={id === value} /></SelectItem>)}
        </SelectContent>
      </Select>
    </>
  )
}
