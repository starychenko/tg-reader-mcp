// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { Checkbox } from "@/components/ui/checkbox"
import { count, plural } from "@/lib/format"
import { tr } from "@/lib/lang"

export interface FolderPick {
  name: string
  picked: boolean
  /** renamed or deleted in Telegram: it can still be taken off */
  gone: boolean
  /** how many chats it holds, when that is known */
  n?: number
}

/** The folders of Telegram to choose from. While `still` they take no presses but keep the keyboard. */
export function FolderPicks({ labelledBy, folders, still = false, onPick }: {
  labelledBy: string; folders: FolderPick[]; still?: boolean; onPick: (name: string, on: boolean) => void
}) {
  if (!folders.length) return <p className="text-sm text-muted-foreground">{tr("There are no Telegram folders to show yet.", "Папок Telegram поки не видно.")}</p>
  return (
    <div role="group" aria-labelledby={labelledBy} className="flex flex-wrap gap-2">
      {folders.map(({ name, picked, gone, n }) => (
        <label key={name} className="flex min-h-9 max-w-full items-center gap-2.5 rounded-md border border-input px-3 py-1.5 text-sm transition-colors hover:bg-accent/50 has-aria-disabled:opacity-50 has-data-[state=checked]:border-primary/50 has-data-[state=checked]:bg-primary/6 touch:min-h-10 dark:has-data-[state=checked]:bg-primary/15">
          <Checkbox checked={picked} aria-disabled={still} onCheckedChange={(v) => { if (!still) onPick(name, v === true) }} />
          <span className="min-w-0 break-words">{name}</span>
          {gone ? <span className="text-xs text-muted-foreground">{tr("not in Telegram", "немає в Telegram")}</span>
            : n != null && <span className="text-xs text-muted-foreground tabular-nums">{tr(`${count(n)} ${plural(n, "chat", "chats")}`, `${count(n)} ${plural(n, "чат", "чати", "чатів")}`)}</span>}
        </label>
      ))}
    </div>
  )
}
