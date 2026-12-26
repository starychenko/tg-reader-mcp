// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { useRef, useState, type FormEvent } from "react"
import { toast } from "sonner"
import { BusyButton } from "@/components/busy-button"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Field, FieldError, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"
import { Textarea } from "@/components/ui/textarea"
import { SHEET } from "@/features/people/person-dialog"
import { useShown } from "@/hooks/use-shown"
import { answered, api, errorText, type Decision } from "@/lib/api"
import { failedAway } from "@/lib/failed"
import { tr } from "@/lib/lang"
import { changeOf, formOf, LIMIT, mistakeIn, type DecisionForm } from "./decisions"

/** One window for one decision: the caller gives each opening its own key, so a late answer finds only its own window. */
export function DecisionDialog({ account, decision, open, onClose, onSaved, onCloseAutoFocus }: {
  account: string; decision: Decision; open: boolean; onClose: () => void; onSaved: () => void; onCloseAutoFocus: (e: Event) => void
}) {
  const client = useQueryClient()
  const shown = useShown(open)
  const topic = useRef<HTMLInputElement>(null), text = useRef<HTMLTextAreaElement>(null)
  const [form, setForm] = useState(() => formOf(decision))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<{ text: string; of?: "topic" | "text" } | null>(null)
  const set = (part: Partial<DecisionForm>) => setForm((now) => ({ ...now, ...part }))

  async function save(e: FormEvent) {
    e.preventDefault()
    const mistake = mistakeIn(form), change = changeOf(decision, form)
    if (mistake) {
      setError(mistake)
      ;(mistake.of === "topic" ? topic : text).current?.focus()
      return
    }
    if (!change) { onClose(); return }
    setSaving(true)
    setError(null)
    try {
      await api.saveDecision(account, decision.id, change)
      toast.success(tr("Decision saved", "Домовленість збережено"))
      onClose()
      await client.invalidateQueries({ queryKey: ["decisions"] })
      onSaved()
    } catch (err) {
      if (shown.current) setError({ text: tr(`It did not work: ${errorText(err)}`, `Не вийшло: ${errorText(err)}`) })
      else failedAway(tr(`Decision "${decision.topic}"`, `Домовленість "${decision.topic}"`), tr("saved", "збережено"), errorText(err), answered(err))
      void client.invalidateQueries({ queryKey: ["decisions"] })   // without an answer it may be saved too
    }
    setSaving(false)
  }
  /** What names the mistake of a field to a screen reader. */
  const wrong = (of: "topic" | "text") => ({ "aria-invalid": error?.of === of, "aria-describedby": error?.of === of ? "decision-error" : undefined })

  return (
    <Dialog open={open} onOpenChange={(v) => { if (!v) onClose() }}>
      <DialogContent className={`max-h-[92dvh] overflow-y-auto sm:max-w-xl ${SHEET}`} onCloseAutoFocus={onCloseAutoFocus} onInteractOutside={(e) => e.preventDefault()}>
        <form onSubmit={save} noValidate className="grid min-w-0 gap-5 max-md:gap-4">
          <DialogHeader className="text-left">
            <DialogTitle>{tr("Edit decision", "Змінити домовленість")}</DialogTitle>
            <DialogDescription>{tr("The agent relies on this record when you ask what was decided. For it, there are no records from chats it does not see.",
              "Агент спирається на цей запис, коли питаєш, про що домовились. Записів з чатів, яких він не бачить, для нього немає.")}</DialogDescription>
          </DialogHeader>
          <div className="grid min-w-0 gap-4">
            <Field data-invalid={error?.of === "topic"} className="gap-2">
              <FieldLabel htmlFor="decision-topic">{tr("Topic", "Тема")}</FieldLabel>
              <Input id="decision-topic" ref={topic} value={form.topic} onChange={(e) => set({ topic: e.target.value })} maxLength={LIMIT.topic} autoComplete="off" required {...wrong("topic")} />
              {error?.of === "topic" && <FieldError id="decision-error">{error.text}</FieldError>}
            </Field>
            <Field data-invalid={error?.of === "text"} className="gap-2">
              <FieldLabel htmlFor="decision-text">{tr("What was decided", "Про що домовились")}</FieldLabel>
              <Textarea id="decision-text" ref={text} value={form.text} onChange={(e) => set({ text: e.target.value })} maxLength={LIMIT.text} rows={5} required {...wrong("text")} className="max-h-[40dvh]" />
              {error?.of === "text" && <FieldError id="decision-error">{error.text}</FieldError>}
            </Field>
            <Field className="gap-2">
              <FieldLabel htmlFor="decision-note">{tr("Note", "Нотатка")}</FieldLabel>
              <Textarea id="decision-note" value={form.note} onChange={(e) => set({ note: e.target.value })} maxLength={LIMIT.note} rows={2} className="max-h-[20dvh]" />
            </Field>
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
