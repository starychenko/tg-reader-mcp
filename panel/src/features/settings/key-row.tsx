// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useRef, useState, type FormEvent } from "react"
import { BusyButton } from "@/components/busy-button"
import { ToneBadge } from "@/components/tone"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { FieldError } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"
import { useShown } from "@/hooks/use-shown"
import { answered, errorText, type ServiceKey } from "@/lib/api"
import { failedAway } from "@/lib/failed"
import { tr } from "@/lib/lang"
import { keyState } from "./draft"

/** The key stays in its input alone, never in the state, and leaves it as soon as it is saved. As a one-time code, for Chrome
    not to offer it to its passwords. */
export function KeyRow({ serviceKey: k, unsaved, onTyped, onSave, onDelete }: {
  serviceKey: ServiceKey
  /** the settings were saved without the key that stands here */
  unsaved: boolean
  /** is there anything in the input */
  onTyped: (typed: boolean) => void
  onSave: (value: string) => Promise<unknown>
  onDelete: () => void
}) {
  const input = useRef<HTMLInputElement>(null)
  const shown = useShown()
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState("")
  const id = `k-${k.name}`, state = keyState(k), note = error || (unsaved ? tr("The key is not saved yet", "Ключ ще не збережено") : "")

  async function save(e: FormEvent) {
    e.preventDefault()
    const row = e.currentTarget, field = input.current!, sent = field.value
    if (!sent.trim()) { field.focus(); return }
    setSaving(true)
    setError("")
    onTyped(false)   // on its way: leaving the page loses nothing
    try {
      await onSave(sent)
      if (field.value === sent) {   // another one, put in meanwhile, stays
        field.value = ""
        onTyped(false)
      }
    } catch (err) {
      onTyped(!!field.value.trim())
      if (shown.current) {
        setError(tr(`It did not work: ${errorText(err)}`, `Не вийшло: ${errorText(err)}`))
        // pasting again replaces it, unless something is being typed by now: here or in another field
        const at = document.activeElement, left = at && !row.contains(at) && !at.contains(row)
        if (field.value === sent && !left) field.select()
      } else failedAway(tr(`Key of ${k.title}`, `Ключ ${k.title}`), tr("saved", "збережено"), errorText(err), answered(err))
    }
    setSaving(false)
  }

  return (
    <form onSubmit={save} className="grid gap-3 px-4 py-3.5 @xl:px-5 grid-cols-[1fr_auto] items-center @3xl:grid-cols-[1fr_auto_auto]">
      <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1.5">
        <Label htmlFor={id} className="leading-snug">{k.title}</Label>
        <span id={`${id}-state`} className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
          {state ? <><ToneBadge tone={state.tone}>{state.text}</ToneBadge><span className="tabular-nums">...{k.hint}</span></>
            : <Badge variant="outline" className="text-muted-foreground">{tr("no key", "ключа немає")}</Badge>}
        </span>
      </div>
      {k.hint != null && <Button type="button" variant="ghost" size="sm" className="-mr-2 self-start text-destructive hover:text-destructive @3xl:mr-0 @3xl:self-center" onClick={onDelete}
        aria-label={tr(`Delete the key: ${k.title}`, `Видалити ключ: ${k.title}`)}>{tr("Delete", "Видалити")}</Button>}
      {/* as wide as the input with its button: a long error wraps and does not push them aside */}
      <div className="min-w-0 space-y-2 col-span-2 @3xl:col-span-1 @3xl:col-start-3 @3xl:w-min">
        <div className="flex items-center gap-2">
          <Input ref={input} id={id} type="password" onChange={(e) => onTyped(!!e.target.value.trim())} autoComplete="one-time-code" spellCheck={false} data-1p-ignore="" data-lpignore="true"
            placeholder={k.hint == null ? tr("Paste the key", "Встав ключ") : tr("New key", "Новий ключ")}
            aria-invalid={!!error} aria-describedby={`${id}-state${note ? ` ${id}-note` : ""}`} className="w-0 flex-1 @3xl:w-56 @3xl:flex-none" />
          <BusyButton type="submit" variant="outline" size="sm" className="h-9 touch:h-10" busy={saving}
            aria-label={tr(`Save the key: ${k.title}`, `Зберегти ключ: ${k.title}`)}>{saving && <Spinner />}{tr("Save", "Зберегти")}</BusyButton>
        </div>
        {note && <FieldError id={`${id}-note`} className={error ? undefined : "text-warning"}>{note}</FieldError>}
      </div>
    </form>
  )
}
