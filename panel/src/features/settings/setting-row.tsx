// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { InfoIcon } from "lucide-react"
import { useState } from "react"
import { FieldError } from "@/components/ui/field"
import { Label } from "@/components/ui/label"
import type { Setting } from "@/lib/api"
import { tr } from "@/lib/lang"
import { cn } from "@/lib/utils"
import { isChanged, rawOf, read, type Raw } from "./draft"
import { controlId, SettingControl } from "./setting-control"

const CHANGED = tr("Changed", "Змінено")

export function SettingRow({ setting: s, raw: typed, tried, folders, onChange, onLeave }: {
  setting: Setting
  /** what the owner put in, if anything */
  raw: Raw | undefined
  /** saving was asked for: mistakes are named even in the control being typed in */
  tried: boolean
  folders: string[]
  onChange: (raw: Raw) => void
  onLeave: () => void
}) {
  const [inside, setInside] = useState(false)
  const id = controlId(s.key), raw = typed ?? rawOf(s), now = read(s, raw), changed = isChanged(s, typed)
  const error = "error" in now && (tried || !inside) ? now.error : ""
  const help = [s.help, s.kind === "int" && tr(`From ${s.min} to ${s.max}.`, `Від ${s.min} до ${s.max}.`)].filter(Boolean).join(" ")
  const several = s.kind === "folders" || s.kind === "level"   // one name for a group of controls
  const below = several || s.kind === "words"   // long: under its name, not beside it
  const none = s.key === "folders" && Array.isArray(raw) && !raw.length
  const describedBy = [help && `${id}-help`, error && `${id}-error`].filter(Boolean).join(" ") || undefined
  return (
    <div onFocus={() => setInside(true)} onBlur={() => setInside(false)}
      className={cn("grid gap-3 px-4 py-3.5 @xl:px-5", below ? "grid-cols-[minmax(0,1fr)]" : (s.kind === "bool" ? "grid-cols-[1fr_auto] items-center" : "grid-cols-[minmax(0,1fr)] @xl:grid-cols-[1fr_auto] @xl:items-center @xl:gap-6"))}>
      <div className="min-w-0 space-y-1">
        <div className="flex items-center gap-2">
          {several ? <span id={`${id}-label`} className="text-sm leading-snug font-medium">{s.label}</span>
            : <Label htmlFor={id} className="leading-snug">{s.label}</Label>}
          {changed && <span className="size-1.5 shrink-0 rounded-full bg-primary" title={CHANGED}><span className="sr-only">{CHANGED}</span></span>}
        </div>
        {help && <p id={`${id}-help`} className="max-w-prose text-sm text-muted-foreground">{help}</p>}
      </div>
      <div className={cn("grid min-w-0 grid-cols-[minmax(0,1fr)] gap-2", !below && "@xl:justify-items-end")}>
        <SettingControl setting={s} raw={raw} onChange={onChange} onLeave={onLeave} folders={folders} describedBy={describedBy} invalid={!!error} />
        {error && <FieldError id={`${id}-error`}>{error}</FieldError>}
        {none && (
          <p role="status" className="flex gap-2 text-sm text-warning">
            <InfoIcon aria-hidden className="mt-0.5 size-4 shrink-0" />
            {tr('No folder: only the chats that you turn on one by one on the page "Chats" will be saved.',
              'Жодної папки: зберігатимуться лише чати, які ти ввімкнеш по одному на сторінці "Чати".')}
          </p>
        )}
      </div>
    </div>
  )
}
