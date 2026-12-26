// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { EyeIcon, EyeOffIcon, LockKeyholeIcon, SmartphoneIcon, type LucideIcon } from "lucide-react"
import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"

// The fields are not controlled: what is typed lives only in the input (data-secret) until the form takes and clears it.

const ABOUT: { icon: LucideIcon; text: string }[] = [
  { icon: EyeIcon, text: "Сервер отримає повний доступ до акаунта, але цей сервіс лише читає." },
  { icon: SmartphoneIcon, text: "Завершити сесію можна в Telegram: Налаштування\u00a0>\u00a0Пристрої." },
  { icon: LockKeyholeIcon, text: "Пароль не зберігається." },
]

export const IntroStep = () => (
  <ul className="grid gap-3.5">
    {ABOUT.map(({ icon: Icon, text }) => (
      <li key={text} className="flex gap-3 text-sm leading-relaxed"><Icon aria-hidden className="mt-0.5 size-4.5 shrink-0 text-muted-foreground" />{text}</li>
    ))}
  </ul>
)

export const QrStep = ({ qr }: { qr: string }) => (
  <div className="grid justify-items-center gap-5">
    <div className="flex aspect-square w-full max-w-64 items-center justify-center rounded-xl border bg-white p-1 text-neutral-600">
      {qr ? <img src={qr} alt="QR-код для входу в Telegram" className="w-full [image-rendering:pixelated]" />
        : <span role="status" className="flex items-center gap-2 text-sm"><Spinner role="none" aria-hidden /> Готую код...</span>}
    </div>
    <ol className="grid list-decimal gap-1 pl-5 text-sm leading-relaxed marker:text-muted-foreground">
      <li>Відкрий Telegram на телефоні.</li>
      <li>Налаштування &gt; Пристрої &gt; Підключити пристрій.</li>
      <li>Наведи камеру на код.</li>
    </ol>
  </div>
)

export const PhoneStep = ({ invalid }: { invalid: boolean }) => (
  <Field>
    <FieldLabel htmlFor="sign-in-phone">Номер телефону</FieldLabel>
    <Input id="sign-in-phone" data-secret aria-invalid={invalid} type="tel" inputMode="tel" maxLength={32} autoComplete="off" placeholder="+380" aria-describedby="sign-in-help" />
    <FieldDescription id="sign-in-help">Введи номер цього акаунта з кодом країни. Telegram надішле код.</FieldDescription>
  </Field>
)

export const CodeStep = ({ invalid }: { invalid: boolean }) => (
  <Field>
    <FieldLabel htmlFor="sign-in-code">Код</FieldLabel>
    <Input id="sign-in-code" data-secret aria-invalid={invalid} type="text" inputMode="numeric" maxLength={16} autoComplete="one-time-code" spellCheck={false}
      aria-describedby="sign-in-help" className="h-12! text-center text-xl! font-medium tracking-[0.3em] tabular-nums" />
    <FieldDescription id="sign-in-help">Введи код, який надіслав Telegram: у застосунок на іншому пристрої або в SMS. Код не прийшов? Скасуй вхід і перевір номер.</FieldDescription>
  </Field>
)

export function PasswordStep({ hint, invalid }: { hint: string; invalid: boolean }) {
  const [shown, setShown] = useState(false)
  const Icon = shown ? EyeOffIcon : EyeIcon
  return (
    <Field>
      <FieldLabel htmlFor="sign-in-password">Пароль двоетапної перевірки</FieldLabel>
      <div className="relative">
        <Input id="sign-in-password" data-secret aria-invalid={invalid} type={shown ? "text" : "password"} maxLength={256} autoComplete="one-time-code" autoCapitalize="none"
          spellCheck={false} data-1p-ignore data-lpignore="true" aria-describedby="sign-in-help" className="pr-11" />
        <Button type="button" variant="ghost" size="icon-sm" onClick={() => setShown(!shown)} aria-label={shown ? "Сховати пароль" : "Показати пароль"}
          className="absolute top-1/2 right-0.5 -translate-y-1/2 text-muted-foreground"><Icon /></Button>
      </div>
      <FieldDescription id="sign-in-help">
        Акаунт захищено паролем двоетапної перевірки.{hint && <> Підказка: <span className="font-medium wrap-anywhere text-foreground">{hint}</span></>}
      </FieldDescription>
    </Field>
  )
}

export const SavingStep = () => (
  <div role="status" className="grid justify-items-center gap-3 py-6 text-center">
    <Spinner role="none" aria-hidden className="size-7 text-brand" />
    <p className="font-medium">Вхід виконано</p>
    <p className="text-sm text-muted-foreground">Збирач приймає акаунт, це до хвилини...</p>
  </div>
)
