// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { EyeIcon, EyeOffIcon, XIcon } from "lucide-react"
import { BusyButton } from "@/components/busy-button"
import { FloatingBar } from "@/components/floating-bar"
import { tr } from "@/lib/lang"
import { cn } from "@/lib/utils"

export function BulkBar({ n, busy, only, onSave, onShow, onClear }: {
  n: number; busy: boolean
  /** the agent sees only the chats the owner has shown to it */
  only: boolean
  onSave: (save: boolean) => void; onShow: (show: boolean) => void; onClear: () => void
}) {
  if (!n) return null
  const clear = tr("Clear the selection", "Зняти вибір")
  return (
    <FloatingBar label={tr("Actions for the selected chats", "Дії з вибраними чатами")} name={tr("Selected:", "Вибрано:")} n={n} busy={busy}>
      <BusyButton size="sm" busy={busy} onClick={() => onSave(true)}>{tr("Save", "Зберігати")}</BusyButton>
      <BusyButton size="sm" variant="ghost" busy={busy} onClick={() => onSave(false)}>{tr("Stop saving", "Не зберігати")}</BusyButton>
      {/* on a phone these take a line of their own */}
      <span className={cn("contents", only && "max-sm:flex max-sm:w-full max-sm:items-center max-sm:justify-end max-sm:gap-1")}>
        {only && (
          <>
            <BusyButton size="sm" variant="ghost" busy={busy} onClick={() => onShow(true)}>
              <EyeIcon /><span>{tr(<>Show<span className="max-lg:sr-only"> to the agent</span></>, <>Показати<span className="max-lg:sr-only"> агентові</span></>)}</span>
            </BusyButton>
            <BusyButton size="sm" variant="ghost" busy={busy} onClick={() => onShow(false)}>
              <EyeOffIcon /><span>{tr(<>Hide<span className="max-lg:sr-only"> from the agent</span></>, <>Сховати<span className="max-lg:sr-only"> від агента</span></>)}</span>
            </BusyButton>
          </>
        )}
        <BusyButton size="icon-sm" variant="ghost" busy={busy} onClick={onClear} aria-label={clear} title={clear}><XIcon /></BusyButton>
      </span>
    </FloatingBar>
  )
}
