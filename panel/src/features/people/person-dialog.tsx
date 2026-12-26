// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { useRef, useState, type FormEvent, type ReactNode } from "react"
import { toast } from "sonner"
import { BusyButton } from "@/components/busy-button"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Field, FieldError, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"
import { Textarea } from "@/components/ui/textarea"
import { useShown } from "@/hooks/use-shown"
import { answered, api, errorText, type PeopleGroup, type Person } from "@/lib/api"
import { failedAway } from "@/lib/failed"
import { tr } from "@/lib/lang"
import { GroupPicker } from "./group-picker"
import { tidy, withTyped } from "./groups"
import { changeOf, formOf, LIMIT, type PersonForm } from "./people"

/** On a phone the window is a sheet from the lower edge. By CSS alone: turning the phone keeps what is typed. */
export const SHEET = "max-md:top-auto max-md:bottom-0 max-md:max-w-none max-md:translate-y-0 max-md:rounded-b-none max-md:border-x-0 max-md:border-b-0 "
  + "max-md:data-[state=closed]:slide-out-to-bottom max-md:data-[state=closed]:zoom-out-100 max-md:data-[state=open]:slide-in-from-bottom max-md:data-[state=open]:zoom-in-100"

const Flag = ({ id, checked, onChange, children }: { id: string; checked: boolean; onChange: (on: boolean) => void; children: ReactNode }) => (
  <div className="flex items-center gap-2.5 touch:min-h-10">
    <Checkbox id={id} checked={checked} onCheckedChange={(v) => onChange(v === true)} />
    <FieldLabel htmlFor={id} className="font-normal">{children}</FieldLabel>
  </div>
)

/** One window for one person: the caller gives each opening its own key, so a late answer finds only its own window. */
export function PersonDialog({ account, person, groups, open, onClose, onSaved, onCloseAutoFocus }: {
  account: string; person: Person; groups: PeopleGroup[]; open: boolean
  onClose: () => void; onSaved: () => void; onCloseAutoFocus: (e: Event) => void
}) {
  const client = useQueryClient()
  const shown = useShown(open)
  const name = useRef<HTMLInputElement>(null), typing = useRef<HTMLInputElement>(null)
  const [form, setForm] = useState(() => formOf(person))
  const [typed, setTyped] = useState("")   // in the field of the groups
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<{ text: string; of?: "name" | "groups" } | null>(null)
  const set = (part: Partial<PersonForm>) => setForm((now) => ({ ...now, ...part }))
  const type = (text: string) => { setTyped(text); if (error?.of === "groups") setError(null) }

  async function save(e: FormEvent) {
    e.preventDefault()
    if (!form.name.trim()) {
      setError({ text: tr("Enter a name", "Впиши імʼя"), of: "name" })
      name.current?.focus()
      return
    }
    const chosen = withTyped(groups, form.groups, typed)
    if (!chosen) {
      setError({
        text: tr(`There is no group "${tidy(typed)}" yet: create it with the button below or clear the field`,
          `Групи "${tidy(typed)}" ще немає: створи її кнопкою нижче або очисти поле`), of: "groups",
      })
      typing.current?.focus()
      return
    }
    setSaving(true)
    setError(null)
    try {
      await api.savePerson(account, changeOf(person, { ...form, groups: chosen }))
      toast.success(tr(`${form.name.trim()}: saved`, `${form.name.trim()}: збережено`))
      onClose()
      await client.invalidateQueries({ queryKey: ["people"] })
      onSaved()
    } catch (err) {
      if (shown.current) setError({ text: tr(`It did not work: ${errorText(err)}`, `Не вийшло: ${errorText(err)}`) })
      else failedAway(form.name.trim(), tr("saved", "збережено"), errorText(err), answered(err))
      void client.invalidateQueries({ queryKey: ["people"] })   // without an answer it may be saved too
    }
    setSaving(false)
  }

  return (
    <Dialog open={open} onOpenChange={(v) => { if (!v) onClose() }}>
      <DialogContent className={`max-h-[92dvh] overflow-y-auto sm:max-w-md ${SHEET}`} onCloseAutoFocus={onCloseAutoFocus} onInteractOutside={(e) => e.preventDefault()}
        onEscapeKeyDown={(e) => { if (typed) { e.preventDefault(); type("") } }}>
        <form onSubmit={save} noValidate className="grid gap-5 max-md:gap-4">
          <DialogHeader className="text-left">
            <DialogTitle>{person.id == null ? tr("Add a person", "Підписати людину") : tr("Edit", "Змінити")}</DialogTitle>
            <DialogDescription>{person.username ? `@${person.username}. ` : ""}{tr("This tells the agent who is writing.", "За цими даними агент знає, хто пише.")}</DialogDescription>
          </DialogHeader>
          <div className="grid gap-4">
            <Field data-invalid={error?.of === "name"} className="gap-2">
              <FieldLabel htmlFor="person-name">{tr("Name", "Імʼя")}</FieldLabel>
              <Input id="person-name" ref={name} value={form.name} onChange={(e) => set({ name: e.target.value })} maxLength={LIMIT.name} autoComplete="off"
                required aria-invalid={error?.of === "name"} aria-describedby={error?.of === "name" ? "person-error" : undefined} />
              {error?.of === "name" && <FieldError id="person-error">{error.text}</FieldError>}
            </Field>
            <Field className="gap-2">
              <FieldLabel htmlFor="person-role">{tr("Role", "Роль")}</FieldLabel>
              <Input id="person-role" value={form.role} onChange={(e) => set({ role: e.target.value })} maxLength={LIMIT.role} autoComplete="off"
                placeholder={tr("for example, head of purchasing", "наприклад, керівник закупівель")} />
            </Field>
            <GroupPicker {...{ groups, typed }} chosen={form.groups} input={typing} error={error?.of === "groups" ? error.text : undefined}
              onChange={(groups) => set({ groups })} onTyped={type} />
            <Field className="gap-2">
              <FieldLabel htmlFor="person-note">{tr("Note", "Нотатка")}</FieldLabel>
              <Textarea id="person-note" value={form.note} onChange={(e) => set({ note: e.target.value })} maxLength={LIMIT.note} rows={3} />
            </Field>
            <div className="grid gap-3 touch:gap-0">
              <Flag id="person-team" checked={form.team} onChange={(team) => set({ team })}>{tr("On my team", "З моєї команди")}</Flag>
              <Flag id="person-alert" checked={form.alert} onChange={(alert) => set({ alert })}>
                {tr("Urgent alerts about their messages", "Терміново сповіщати про повідомлення")}
              </Flag>
            </div>
          </div>
          {error && !error.of && <FieldError>{error.text}</FieldError>}
          <DialogFooter className="max-md:flex-row max-md:*:flex-1">
            <Button type="button" variant="outline" onClick={onClose}>{tr("Cancel", "Скасувати")}</Button>
            <BusyButton type="submit" busy={saving}>{saving && <Spinner />} {tr("Save", "Зберегти")}</BusyButton>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
