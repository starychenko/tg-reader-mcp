// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { XIcon } from "lucide-react"
import { BusyButton } from "@/components/busy-button"
import { FloatingBar } from "@/components/floating-bar"
import { tr } from "@/lib/lang"

export function BulkBar({ n, busy, onSave, onClear }: { n: number; busy: boolean; onSave: (save: boolean) => void; onClear: () => void }) {
  if (!n) return null
  const clear = tr("Clear the selection", "Зняти вибір")
  return (
    <FloatingBar label={tr("Actions for the selected chats", "Дії з вибраними чатами")} name={tr("Selected:", "Вибрано:")} n={n} busy={busy}>
      <BusyButton size="sm" busy={busy} onClick={() => onSave(true)}>{tr("Save", "Зберігати")}</BusyButton>
      <BusyButton size="sm" variant="ghost" busy={busy} onClick={() => onSave(false)}>{tr("Stop saving", "Не зберігати")}</BusyButton>
      <BusyButton size="icon-sm" variant="ghost" busy={busy} onClick={onClear} aria-label={clear} title={clear}><XIcon /></BusyButton>
    </FloatingBar>
  )
}
