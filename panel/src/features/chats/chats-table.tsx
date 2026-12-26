// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { ArrowDownIcon, ArrowUpIcon } from "lucide-react"
import { Checkbox } from "@/components/ui/checkbox"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { count, day, size } from "@/lib/format"
import { tr } from "@/lib/lang"
import { cn } from "@/lib/utils"
import { ChatMenu, ChatNote, KindIcon, PickBox, SaveSwitch, SeeMark, WakeMark, WriteMark, type ChatItemProps } from "./chat-parts"
import { daysOf, originOf } from "./describe"
import { COLUMNS, nextSort, type Sort } from "./views"

const isNumber = (key: string) => key !== "title" && key !== "saved"

function Num({ children }: { children: string }) {
  return <TableCell className={cn("px-2.5 text-right tabular-nums", children === "-" && "text-muted-foreground")}>{children}</TableCell>
}

function ChatRow(props: ChatItemProps) {
  const { chat: c, picked } = props
  return (
    <TableRow data-state={picked ? "selected" : undefined} className="data-[state=selected]:bg-primary/6 dark:data-[state=selected]:bg-primary/12">
      <TableCell className="w-10 pl-4"><PickBox {...props} /></TableCell>
      <TableCell className="w-full max-w-0 py-2 pl-3">
        <div className="flex items-center gap-3">
          <KindIcon kind={c.kind} />
          <div className="min-w-0">
            <div className="truncate font-medium" title={c.title}>{c.title}</div>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground"><span>{originOf(c)}</span><ChatNote {...props} /><SeeMark {...props} /><WriteMark {...props} /><WakeMark {...props} /></div>
          </div>
        </div>
      </TableCell>
      <Num>{c.n ? count(c.n) : "-"}</Num>
      <Num>{c.files ? size(c.files) : "-"}</Num>
      <Num>{day(c.since)}</Num>
      <Num>{daysOf(c)}</Num>
      <Num>{day(c.last)}</Num>
      <TableCell className="px-2.5"><div className="flex justify-center"><SaveSwitch {...props} /></div></TableCell>
      <TableCell className="w-11 pr-3 pl-0"><div className="flex h-8 items-center"><ChatMenu {...props} /></div></TableCell>
    </TableRow>
  )
}

export function ChatsTable({ items, sort, onSort, all, onPickAll }: {
  items: ChatItemProps[]
  sort: Sort
  onSort: (sort: Sort) => void
  /** are the shown chats picked */
  all: boolean | "indeterminate"
  onPickAll: (picked: boolean) => void
}) {
  return (
    <div className="overflow-hidden rounded-lg border">
      <Table>
        <TableHeader className="bg-muted/50">
          <TableRow className="hover:bg-transparent">
            <TableHead className="w-10 pl-4"><Checkbox checked={all} onCheckedChange={(v) => onPickAll(v === true)} aria-label={tr("Select all the chats shown", "Вибрати всі показані чати")} /></TableHead>
            {COLUMNS.map(({ key, name }) => {
              const active = sort.key === key, Arrow = sort.down ? ArrowDownIcon : ArrowUpIcon
              return (
                <TableHead key={key} aria-sort={active ? (sort.down ? "descending" : "ascending") : undefined} className={cn("px-0", isNumber(key) && "text-right", key === "saved" && "text-center")}>
                  <button type="button" onClick={() => onSort(nextSort(sort, key))}
                    className={cn("group inline-flex h-10 items-center gap-1 rounded-sm px-2.5 text-xs font-medium outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-inset",
                      isNumber(key) && "flex-row-reverse", active ? "text-foreground" : "text-muted-foreground")}>
                    {name}<Arrow aria-hidden className={cn("size-3.5", !active && "opacity-0 group-hover:opacity-50")} />
                  </button>
                </TableHead>
              )
            })}
            <TableHead className="w-11 pr-3 pl-0"><span className="sr-only">{tr("Actions", "Дії")}</span></TableHead>
          </TableRow>
        </TableHeader>
        <TableBody data-rows>{items.map((item) => <ChatRow key={item.chat.id} {...item} />)}</TableBody>
      </Table>
    </div>
  )
}
