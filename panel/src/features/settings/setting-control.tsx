// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { RadioGroup as Radio } from "radix-ui"
import { FolderPicks } from "@/components/folder-picks"
import { RadioItem } from "@/components/radio-item"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Switch } from "@/components/ui/switch"
import { Textarea } from "@/components/ui/textarea"
import type { Setting } from "@/lib/api"
import { cn } from "@/lib/utils"
import { folderList, rawOf, toggleFolder, type Raw } from "./draft"
import { LEVELS } from "./level"

export interface ControlProps {
  setting: Setting
  raw: Raw
  onChange: (raw: Raw) => void
  /** the control is left: what is typed is complete */
  onLeave: () => void
  /** the folders there are in Telegram now */
  folders: string[]
  /** ids of the texts that belong to the control */
  describedBy: string | undefined
  invalid: boolean
}

export const controlId = (key: string) => `s-${key}`

function Folders({ setting, raw, onChange, folders }: ControlProps) {
  const saved = rawOf(setting) as string[], picked = raw as string[]
  return (
    <FolderPicks labelledBy={`${controlId(setting.key)}-label`} onPick={(f, on) => onChange(toggleFolder(saved, picked, f, on))}
      folders={folderList(folders, saved).map((f) => ({ name: f, picked: picked.includes(f), gone: folders.length > 0 && !folders.includes(f) }))} />
  )
}

function Levels({ setting, raw, onChange, describedBy }: ControlProps) {
  const id = controlId(setting.key)
  return (
    <Radio.Root value={String(raw)} onValueChange={onChange} aria-labelledby={`${id}-label`} aria-describedby={describedBy} className="grid gap-2">
      {LEVELS.map((l) => (
        <label key={l.id} className="flex items-start gap-3 rounded-md border border-input px-3 py-2.5 text-sm transition-colors hover:bg-accent/50 has-data-[state=checked]:border-primary/50 has-data-[state=checked]:bg-primary/6 dark:has-data-[state=checked]:bg-primary/15">
          <RadioItem value={l.id} aria-describedby={`${id}-${l.id}`} className="mt-0.5" />
          <span className="min-w-0"><span className="block leading-snug font-medium">{l.name}</span><span id={`${id}-${l.id}`} className="block text-muted-foreground">{l.about}</span></span>
        </label>
      ))}
    </Radio.Root>
  )
}

export function SettingControl(props: ControlProps) {
  const { setting: s, raw, onChange, onLeave, describedBy, invalid } = props, id = controlId(s.key)
  switch (s.kind) {
    case "bool": return <Switch id={id} checked={raw === true} onCheckedChange={onChange} aria-describedby={describedBy} />
    case "choice": return (
      <Select value={String(raw)} onValueChange={onChange}>
        <SelectTrigger id={id} aria-describedby={describedBy} className="w-full *:data-[slot=select-value]:block *:data-[slot=select-value]:truncate @xl:w-fit @xl:min-w-56"><SelectValue /></SelectTrigger>
        <SelectContent align="end">{Object.entries(s.options).map(([value, name]) => <SelectItem key={value} value={value}>{name}</SelectItem>)}</SelectContent>
      </Select>
    )
    case "folders": return <Folders {...props} />
    case "level": return <Levels {...props} />
    case "words": return (
      <Textarea id={id} rows={2} value={String(raw)} onChange={(e) => onChange(e.target.value)} onBlur={onLeave} aria-invalid={invalid} aria-describedby={describedBy} />
    )
    case "int": return (
      <div className={cn("flex h-9 w-44 items-center rounded-md border border-input shadow-xs transition-[color,box-shadow] focus-within:border-ring focus-within:ring-[3px] focus-within:ring-ring touch:h-10 dark:bg-input/30",
        invalid && "border-destructive focus-within:border-destructive focus-within:ring-destructive")}>
        <input id={id} type="number" inputMode="numeric" min={s.min} max={s.max} step={1} value={String(raw)} onChange={(e) => onChange(e.target.value)}
          onBlur={onLeave} onWheel={(e) => e.currentTarget.blur()} aria-invalid={invalid} aria-describedby={describedBy}
          className="h-full w-0 min-w-0 flex-1 [appearance:textfield] bg-transparent pl-3 text-sm tabular-nums outline-none touch:text-base [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none" />
        <label htmlFor={id} className="shrink-0 cursor-text pr-3 pl-2 text-sm text-muted-foreground">{s.unit}</label>
      </div>
    )
  }
}
