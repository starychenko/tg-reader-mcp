// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { CircleAlertIcon } from "lucide-react"
import { useEffect, useRef, useSyncExternalStore, type FormEvent } from "react"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Spinner } from "@/components/ui/spinner"
import { tr } from "@/lib/lang"
import { Done } from "./done"
import type { SignIn, Step } from "./sign-in"
import { CodeStep, IntroStep, PasswordStep, PhoneStep, QrStep, SavingStep } from "./steps"
import { Progress } from "./progress"

const SHOW_QR = tr("Show QR code", "Показати QR-код"), SIGN_IN = tr("Sign in", "Увійти")
const GO: Partial<Record<Step, string>> = {
  intro: SHOW_QR, phone: tr("Send code", "Надіслати код"), code: SIGN_IN, password: SIGN_IN, failed: tr("Try again", "Спробувати ще раз"),
}

export function SignInContent({ signIn, onClose, onCloseAutoFocus }: { signIn: SignIn; onClose: () => void; onCloseAutoFocus: (e: Event) => void }) {
  const client = useQueryClient()
  const now = useSyncExternalStore(signIn.subscribe, signIn.get)
  const { step, sending, attempt, outcome } = now
  const form = useRef<HTMLFormElement>(null), title = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    const next = form.current?.querySelector<HTMLElement>(step === "failed" ? "[type=submit]" : "[data-secret]")
    ;(next ?? title.current)?.focus()
  }, [step, attempt])
  useEffect(() => {
    if (outcome && outcome.kind !== "fresh") void client.invalidateQueries()   // the account may be the one on the page
  }, [outcome, client])

  function submit(e: FormEvent) {
    e.preventDefault()
    if (sending) return
    if (step === "intro" || step === "failed") return void signIn.start()
    const input = form.current?.querySelector<HTMLInputElement>("[data-secret]")
    if (!input || (step !== "phone" && step !== "code" && step !== "password")) return
    const value = step === "password" ? input.value : input.value.trim()
    if (!value) return input.focus()
    if (step !== "phone") input.value = ""   // a wrong number is corrected, a code or a password is typed again
    void signIn.answer(step, value)
  }

  return (
    <DialogContent className="max-h-[calc(100dvh-2rem)] gap-0 overflow-y-auto p-0 sm:max-w-md" aria-describedby={undefined} onCloseAutoFocus={onCloseAutoFocus}
      onOpenAutoFocus={(e) => { e.preventDefault(); title.current?.focus() }} onInteractOutside={(e) => e.preventDefault()}>
      <form ref={form} onSubmit={submit} noValidate className="grid min-w-0">
        <DialogHeader className="gap-4 border-b p-5 pb-4 text-left sm:p-6 sm:pb-4">
          <DialogTitle ref={title} tabIndex={-1} className="pr-8 leading-snug wrap-anywhere outline-none">
            {signIn.of ? tr(`Sign in again: ${signIn.of.title}`, `Увійти знову: ${signIn.of.title}`) : tr("Connect an account", "Підключити акаунт")}
          </DialogTitle>
          <Progress step={step} />
        </DialogHeader>
        <div className="grid gap-4 p-5 sm:p-6">
          {step === "intro" && <IntroStep />}
          {step === "qr" && <QrStep qr={now.qr} />}
          {step === "phone" && <PhoneStep invalid={!!now.error} />}
          {step === "code" && <CodeStep invalid={!!now.error} />}
          {step === "password" && <PasswordStep hint={now.hint} invalid={!!now.error} />}
          {step === "saving" && <SavingStep />}
          {step === "done" && outcome && <Done outcome={outcome} />}
          <div role="alert" className="empty:hidden">
            {now.error && <Alert role="none" variant="destructive" className="border-destructive/40 bg-destructive/6"><CircleAlertIcon /><AlertDescription className="text-destructive!"><p className="first-letter:uppercase">{now.error}</p></AlertDescription></Alert>}
          </div>
        </div>
        <DialogFooter className="px-5 pb-5 sm:px-6 sm:pb-6">
          {now.canChoose && (
            <Button type="button" variant="ghost" className="sm:mr-auto sm:-ml-2 sm:px-2" disabled={sending} onClick={() => signIn.choose(step === "qr")}>
              {step === "qr" ? tr("Sign in by phone number", "Увійти за номером") : SHOW_QR}
            </Button>
          )}
          {step === "done" ? <DoneButton signIn={signIn} onClose={onClose} />
            : <Button type="button" variant="outline" onClick={onClose}>{step === "saving" ? tr("Close", "Закрити") : tr("Cancel", "Скасувати")}</Button>}
          {GO[step] && <Button type="submit" disabled={sending}>{sending && <Spinner />}{sending ? tr("Wait...", "Зачекай...") : GO[step]}</Button>}
        </DialogFooter>
      </form>
    </DialogContent>
  )
}

function DoneButton({ signIn, onClose }: { signIn: SignIn; onClose: () => void }) {
  const kind = signIn.get().outcome?.kind
  if (kind === "fresh") return <Button type="button" onClick={() => signIn.openNew()}>{tr("Open the chats", "Відкрити чати")}</Button>
  if (kind === "unread") return <Button type="button" onClick={() => location.reload()}>{tr("Reload the page", "Оновити сторінку")}</Button>
  return <Button type="button" onClick={onClose}>{tr("Done", "Готово")}</Button>
}
