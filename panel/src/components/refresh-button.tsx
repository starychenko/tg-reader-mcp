// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { RotateCwIcon } from "lucide-react"
import { BusyButton } from "@/components/busy-button"
import { tr } from "@/lib/lang"

const NAME = tr("Refresh", "Оновити")

export function RefreshButton({ busy, onClick }: { busy: boolean; onClick: () => void }) {
  return (
    <BusyButton variant="outline" size="sm" onClick={onClick} busy={busy} aria-label={NAME} className="max-sm:w-10">
      <RotateCwIcon className={busy ? "animate-spin" : undefined} /><span className="max-sm:sr-only">{NAME}</span>
    </BusyButton>
  )
}
