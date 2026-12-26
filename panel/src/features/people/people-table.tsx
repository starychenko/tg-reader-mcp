// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { count } from "@/lib/format"
import { tr } from "@/lib/lang"
import { cn } from "@/lib/utils"
import { keyOf } from "./people"
import { EditButton, GroupBadges, PersonAvatar, PersonFlags, type PersonItemProps } from "./person-parts"

const HEAD = "h-10 px-2.5 text-xs font-medium text-muted-foreground"
const Text = ({ children }: { children: string }) =>
  <TableCell className={cn("px-2.5 break-words whitespace-normal", !children && "text-muted-foreground")}>{children || "-"}</TableCell>

function PersonRow(props: PersonItemProps) {
  const p = props.person
  return (
    <TableRow>
      <TableCell className="py-2 pl-4 whitespace-normal">
        <div className="flex items-center gap-3">
          <PersonAvatar name={p.name} />
          <div className="min-w-0 space-y-0.5">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1"><span className="min-w-0 font-medium wrap-anywhere">{p.name}</span><PersonFlags person={p} /></div>
            {(p.username || p.note) && <div className="text-xs break-words text-muted-foreground">{[p.username && `@${p.username}`, p.note].filter(Boolean).join(" · ")}</div>}
          </div>
        </div>
      </TableCell>
      <Text>{p.role}</Text>
      <TableCell className={cn("px-2.5 whitespace-normal", !p.groups.length && "text-muted-foreground")}>
        {p.groups.length ? <div className="flex flex-wrap gap-1"><GroupBadges groups={p.groups} /></div> : "-"}
      </TableCell>
      <TableCell className={cn("px-2.5 text-right tabular-nums", !p.n && "text-muted-foreground")}>{p.n ? count(p.n) : "-"}</TableCell>
      <TableCell className="pr-3 pl-1 text-right"><EditButton {...props} /></TableCell>
    </TableRow>
  )
}

export function PeopleTable({ items }: { items: PersonItemProps[] }) {
  return (
    <div className="overflow-hidden rounded-lg border">
      <Table className="table-fixed">
        <TableHeader className="bg-muted/50">
          <TableRow className="hover:bg-transparent">
            <TableHead className={cn(HEAD, "pl-4")}>{tr("Person", "Людина")}</TableHead>
            <TableHead className={cn(HEAD, "w-[18%]")}>{tr("Role", "Роль")}</TableHead>
            <TableHead className={cn(HEAD, "w-[22%]")}>{tr("Groups of people", "Групи людей")}</TableHead>
            <TableHead className={cn(HEAD, "w-27 text-right leading-tight whitespace-normal")}>{tr("Messages a month", "Повідомлень за місяць")}</TableHead>
            <TableHead className="w-32 pr-3"><span className="sr-only">{tr("Actions", "Дії")}</span></TableHead>
          </TableRow>
        </TableHeader>
        <TableBody data-rows>{items.map((item) => <PersonRow key={keyOf(item.person)} {...item} />)}</TableBody>
      </Table>
    </div>
  )
}
