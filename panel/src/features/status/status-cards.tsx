// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { CalendarClockIcon, DatabaseBackupIcon, FilesIcon, HardDriveIcon, MessagesSquareIcon, type LucideIcon } from "lucide-react"
import { Card } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import type { Status } from "@/lib/api"
import { count, day, moment, size } from "@/lib/format"
import { cn } from "@/lib/utils"
import { backupIsOld } from "./health"

interface Stat { icon: LucideIcon; name: string; value: (s: Status) => string; about: (s: Status) => string; bad?: (s: Status) => boolean }

const STATS: Stat[] = [
  { icon: MessagesSquareIcon, name: "Повідомлення", value: (s) => count(s.messages), about: (s) => (s.since ? `з ${day(s.since)}` : "ще немає") },
  { icon: FilesIcon, name: "Файли і фото", value: (s) => size(s.files), about: (s) => `${count(s.nfiles)} шт.` },
  { icon: DatabaseBackupIcon, name: "Копія бази", value: (s) => moment(s.backup), about: (s) => (backupIsOld(s.backup) ? "давно не було" : "остання"), bad: (s) => backupIsOld(s.backup) },
  { icon: HardDriveIcon, name: "Вільно на диску", value: (s) => size(s.disk_free), about: (s) => `з ${size(s.disk_total)}`, bad: (s) => s.disk_free / s.disk_total < 0.1 },
  { icon: CalendarClockIcon, name: "Зберігання", value: (s) => `${s.text_days} / ${s.file_days} днів`, about: () => "текст / файли" },
]

// A phone gets one short list, so that the chats are on the first screen; a tablet 3 + 2 cards, a desktop one line.
const CARD = "flex-row items-center gap-x-2 rounded-none border-0 bg-transparent px-3 py-2 shadow-none "
  + "@lg:col-span-2 @lg:grid @lg:grid-cols-[1fr_auto] @lg:gap-1 @lg:rounded-lg @lg:border @lg:bg-card @lg:px-4 @lg:py-3 @4xl:col-span-1!"

function StatCard({ stat: { icon: Icon, name, value, about, bad }, status, className }: { stat: Stat; status: Status | undefined; className?: string }) {
  const alarm = status && bad?.(status)
  return (
    <Card className={cn(CARD, className, alarm && "@lg:border-destructive/40")}>
      <Icon aria-hidden className={cn("size-4 shrink-0 text-muted-foreground @lg:order-2", alarm && "text-destructive")} />
      <span className="mr-auto truncate text-sm text-muted-foreground @lg:order-1">{name}</span>
      {status ? (
        <>
          <span className="text-xs whitespace-nowrap text-muted-foreground tabular-nums @max-lg:order-1 @lg:order-4 @lg:col-span-2">{about(status)}</span>
          <span className={cn("order-2 text-sm font-semibold whitespace-nowrap tabular-nums @lg:order-3 @lg:col-span-2 @lg:text-xl @lg:tracking-tight", alarm && "text-destructive")}>{value(status)}</span>
        </>
      ) : <Skeleton className="h-5 w-24 @lg:order-3 @lg:col-span-2 @lg:my-1 @lg:h-10" />}
    </Card>
  )
}

export const StatusCards = ({ status }: { status: Status | undefined }) => (
  <section aria-label="Стан" aria-busy={!status} className="grid grid-cols-1 rounded-lg border @max-lg:divide-y @lg:grid-cols-6 @lg:gap-3 @lg:border-0 @4xl:grid-cols-5">
    {STATS.map((stat, i) => <StatCard key={stat.name} stat={stat} status={status} className={i > 2 ? "@lg:col-span-3" : undefined} />)}
  </section>
)
