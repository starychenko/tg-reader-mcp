// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { useRef, useState, type FormEvent } from "react"
import { toast } from "sonner"
import { BusyButton } from "@/components/busy-button"
import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Field, FieldDescription, FieldError, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"
import { useShown } from "@/hooks/use-shown"
import { answered, api, errorText, type Account } from "@/lib/api"
import { failedAway } from "@/lib/failed"
import { tr } from "@/lib/lang"

/** One window for one account: the caller gives each opening its own key, so a late answer finds only its own window. */
export function RenameDialog({ account, open, onClose, onCloseAutoFocus }: {
  account: Account; open: boolean; onClose: () => void; onCloseAutoFocus: (e: Event) => void
}) {
  const client = useQueryClient()
  const shown = useShown(open)
  const input = useRef<HTMLInputElement>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState("")

  async function save(e: FormEvent) {
    e.preventDefault()
    setSaving(true)
    setError("")
    try {
      await api.renameAccount(account.id, input.current!.value)
      toast.success(tr("Name saved", "Назву збережено"))
      onClose()
      void client.invalidateQueries({ queryKey: ["accounts"] })
    } catch (err) {
      if (shown.current) {
        setError(tr(`It did not work: ${errorText(err)}`, `Не вийшло: ${errorText(err)}`))
        input.current?.focus()
      } else failedAway(account.title, tr("renamed", "перейменовано"), errorText(err), answered(err))
      void client.invalidateQueries({ queryKey: ["accounts"] })   // without an answer it may be renamed too
    }
    setSaving(false)
  }

  return (
    <Dialog open={open} onOpenChange={(v) => { if (!v) onClose() }}>
      <DialogContent className="sm:max-w-md" onCloseAutoFocus={onCloseAutoFocus} onInteractOutside={(e) => e.preventDefault()}>
        <form onSubmit={save} className="grid gap-5">
          <DialogHeader className="text-left">
            <DialogTitle>{tr("Rename the account", "Перейменувати акаунт")}</DialogTitle>
            <DialogDescription>{tr("The agent picks the account by this name.", "За цією назвою акаунт вибирає агент.")}</DialogDescription>
          </DialogHeader>
          <Field data-invalid={!!error}>
            <FieldLabel htmlFor="account-label">{tr("Name", "Назва")}</FieldLabel>
            <Input id="account-label" ref={input} defaultValue={account.label} placeholder={account.name} maxLength={40} autoComplete="off"
              aria-describedby="account-label-help" aria-invalid={!!error} />
            <FieldDescription id="account-label-help">
              {tr("Leave it empty to use the name from Telegram.", "Порожня назва повертає імʼя з Telegram.")}
            </FieldDescription>
            {error && <FieldError>{error}</FieldError>}
          </Field>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>{tr("Cancel", "Скасувати")}</Button>
            <BusyButton type="submit" busy={saving}>{saving && <Spinner />} {tr("Save", "Зберегти")}</BusyButton>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
