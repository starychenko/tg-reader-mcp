// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { ArrowDownUpIcon } from "lucide-react"
import type { Ref } from "react"
import { SearchInput } from "@/components/search-input"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuLabel, DropdownMenuRadioGroup, DropdownMenuRadioItem, DropdownMenuSeparator, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { ViewSwitch } from "@/components/view-switch"
import { useMenu } from "@/hooks/use-menu"
import { tr } from "@/lib/lang"
import { chosenSort, COLUMNS, directionsOf, viewsOf, type Sort, type SortKey, type ViewId } from "./views"

interface Props {
  view: ViewId
  counts: Record<ViewId, number> | undefined
  query: string
  search: Ref<HTMLInputElement>
  sort: Sort
  /** the table with its sortable headers is on screen */
  wide: boolean
  /** the agent sees only the chats the owner has shown to it */
  only: boolean
  /** see ChatList */
  wakeOn: boolean
  onView: (view: ViewId) => void
  onQuery: (query: string) => void
  onClear: () => void
  onSort: (sort: Sort) => void
}

function SortMenu({ sort, onSort }: Pick<Props, "sort" | "onSort">) {
  const [down, up] = directionsOf(sort.key), menu = useMenu()
  return (
    <DropdownMenu {...menu}>
      <DropdownMenuTrigger asChild><Button variant="outline" size="icon" aria-label={tr("Sort the chats", "Порядок чатів")}><ArrowDownUpIcon /></Button></DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-52">
        <DropdownMenuLabel>{tr("Sort by", "Порядок")}</DropdownMenuLabel>
        <DropdownMenuRadioGroup value={sort.key} onValueChange={(key) => onSort(chosenSort(sort, key as SortKey))}>
          {COLUMNS.map(({ key, name }) => <DropdownMenuRadioItem key={key} value={key}>{name}</DropdownMenuRadioItem>)}
        </DropdownMenuRadioGroup>
        <DropdownMenuSeparator />
        <DropdownMenuRadioGroup value={String(sort.down)} onValueChange={(v) => onSort({ ...sort, down: v === "true" })}>
          <DropdownMenuRadioItem value="true">{down}</DropdownMenuRadioItem>
          <DropdownMenuRadioItem value="false">{up}</DropdownMenuRadioItem>
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

export function ChatsToolbar({ view, counts, query, search, sort, wide, only, wakeOn, onView, onQuery, onClear, onSort }: Props) {
  const find = tr("Search by name", "Пошук за назвою")
  return (
    <div className="flex flex-wrap items-center gap-2">
      <ViewSwitch label={tr("Which chats to show", "Які чати показати")} panel="chats-view" views={viewsOf(only, wakeOn)} counts={counts} value={view} onChange={onView} />
      {!wide && <div className="@xl:order-last"><SortMenu sort={sort} onSort={onSort} /></div>}
      <SearchInput ref={search} value={query} onChange={onQuery} onClear={onClear} placeholder={find} label={find} />
    </div>
  )
}
