// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { XIcon } from "lucide-react"
import { BusyButton } from "@/components/busy-button"
import { FloatingBar } from "@/components/floating-bar"

export function BulkBar({ n, busy, onSave, onClear }: { n: number; busy: boolean; onSave: (save: boolean) => void; onClear: () => void }) {
  if (!n) return null
  return (
    <FloatingBar label="Дії з вибраними чатами" name="Вибрано:" n={n} busy={busy}>
      <BusyButton size="sm" busy={busy} onClick={() => onSave(true)}>Зберігати</BusyButton>
      <BusyButton size="sm" variant="ghost" busy={busy} onClick={() => onSave(false)}>Не зберігати</BusyButton>
      <BusyButton size="icon-sm" variant="ghost" busy={busy} onClick={onClear} aria-label="Зняти вибір" title="Зняти вибір"><XIcon /></BusyButton>
    </FloatingBar>
  )
}
