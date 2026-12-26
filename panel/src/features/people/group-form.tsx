// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { useEffect, useRef, useState, type FormEvent } from "react"
import { toast } from "sonner"
import { BusyButton } from "@/components/busy-button"
import { Button } from "@/components/ui/button"
import { FieldError } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"
import { useShown } from "@/hooks/use-shown"
import { answered, api, ApiError, errorText, type PeopleGroup } from "@/lib/api"
import { failedAway } from "@/lib/failed"
import { tr } from "@/lib/lang"
import { GROUP, NEW_NAME, tidy } from "./groups"

/** The name of a group: a new one, or another name for `group`, in the place of its row. */
export function GroupForm({ account, group, groups, open, onClose, onMerge }: {
  account: string; group?: PeopleGroup; groups: PeopleGroup[]
  /** is the window with the form there */
  open: boolean
  onClose?: () => void
  /** the name belongs to that group already */
  onMerge?: (into: PeopleGroup) => void
}) {
  const client = useQueryClient()
  const shown = useShown(open)
  const form = useRef<HTMLFormElement>(null), input = useRef<HTMLInputElement>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<{ text: string; taken?: unknown } | null>(null)
  const id = `group-${group?.id ?? "new"}`, into = group && groups.find((g) => g.id === error?.taken)
  useEffect(() => { form.current?.scrollIntoView({ block: "nearest" }) }, [error])   // in the last row the buttons would stay below the edge

  async function save(e: FormEvent) {
    e.preventDefault()
    const sent = input.current!.value, name = tidy(sent)
    if (!name) {
      setError({ text: tr("Enter a name", "Впиши назву") })
      input.current!.focus()
      return
    }
    setSaving(true)
    setError(null)
    try {
      if (group) await api.renameGroup(account, group.id, name); else await api.createGroup(account, name)
      toast.success(group ? tr("The name is saved", "Назву збережено") : tr(`Group "${name}" created`, `Групу "${name}" створено`))
      if (input.current?.value === sent) input.current.value = ""   // the next name, typed meanwhile, stays
      onClose?.()
    } catch (err) {
      if (shown.current && !(group && err instanceof ApiError && err.status === 404)) {   // a group that is gone takes its row and this form away
        setError({
          text: tr(`It did not work: ${errorText(err)}`, `Не вийшло: ${errorText(err)}`),
          taken: err instanceof ApiError && err.status === 409 ? err.data.id : undefined,
        })
        input.current?.focus()
      } else failedAway(tr(`Group "${group?.name ?? name}"`, `Група "${group?.name ?? name}"`),
        group ? tr("renamed", "перейменовано") : tr("created", "створено"), errorText(err), answered(err))
    }
    void client.invalidateQueries({ queryKey: ["people"] })   // without an answer it may be done too
    setSaving(false)
  }

  const field = (
    <Input ref={input} id={id} defaultValue={group?.name} maxLength={GROUP.name} autoComplete="off" autoFocus={!!group} onChange={() => setError(null)}
      placeholder={group ? undefined : NEW_NAME} aria-label={group ? tr(`New name for the group ${group.name}`, `Нова назва групи ${group.name}`) : NEW_NAME}
      aria-invalid={!!error} aria-describedby={error ? `${id}-error` : undefined} className={group ? undefined : "w-0 flex-1"} />
  )
  const button = (
    <BusyButton type="submit" variant={group ? "default" : "outline"} size={group ? "sm" : "default"} busy={saving}>
      {saving && <Spinner />}{group ? tr("Save", "Зберегти") : tr("Create", "Створити")}
    </BusyButton>
  )
  return (
    <form ref={form} onSubmit={save} noValidate className="grid scroll-mb-3 gap-2">
      {group ? field : <div className="flex gap-2">{field}{button}</div>}
      {error && <FieldError id={`${id}-error`} className="wrap-anywhere">{error.text}</FieldError>}
      {group && (
        <div className="flex flex-wrap gap-2">
          {button}
          <Button type="button" variant="outline" size="sm" onClick={onClose}>{tr("Cancel", "Скасувати")}</Button>
          {into && into.id !== group.id && (
            <Button type="button" variant="outline" size="sm" onClick={() => onMerge?.(into)}>{tr("Merge into it", "Обʼєднати з нею")}</Button>
          )}
        </div>
      )}
    </form>
  )
}
