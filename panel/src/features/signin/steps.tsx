// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { EyeIcon, EyeOffIcon, LockKeyholeIcon, SmartphoneIcon, type LucideIcon } from "lucide-react"
import { useState } from "react"
import { Button } from "@/components/ui/button"
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"
import { tr } from "@/lib/lang"

// The fields are not controlled: what is typed lives only in the input (data-secret) until the form takes and clears it.

const ABOUT: { icon: LucideIcon; text: string }[] = [
  {
    icon: EyeIcon,
    text: tr("The server gets full access to the account, but it only reads until you allow it more.", "Сервер отримає повний доступ до акаунта, але лише читає, поки ти не дозволиш більше."),
  },
  {
    icon: SmartphoneIcon,
    text: tr("You can end the session in Telegram: Settings\u00a0>\u00a0Devices.", "Завершити сесію можна в Telegram: Налаштування\u00a0>\u00a0Пристрої."),
  },
  { icon: LockKeyholeIcon, text: tr("The password is not saved.", "Пароль не зберігається.") },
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
      {qr ? <img src={qr} alt={tr("QR code to sign in to Telegram", "QR-код для входу в Telegram")} className="w-full [image-rendering:pixelated]" />
        : (
          <span role="status" className="flex items-center gap-2 text-sm">
            <Spinner role="none" aria-hidden /> {tr("Preparing the code...", "Готую код...")}
          </span>
        )}
    </div>
    <ol className="grid list-decimal gap-1 pl-5 text-sm leading-relaxed marker:text-muted-foreground">
      <li>{tr("Open Telegram on your phone.", "Відкрий Telegram на телефоні.")}</li>
      <li>{tr("Settings > Devices > Link Desktop Device.", "Налаштування > Пристрої > Підключити пристрій.")}</li>
      <li>{tr("Point the camera at the code.", "Наведи камеру на код.")}</li>
    </ol>
  </div>
)

export const PhoneStep = ({ invalid }: { invalid: boolean }) => (
  <Field>
    <FieldLabel htmlFor="sign-in-phone">{tr("Phone number", "Номер телефону")}</FieldLabel>
    <Input id="sign-in-phone" data-secret aria-invalid={invalid} type="tel" inputMode="tel" maxLength={32} autoComplete="off"
      placeholder={tr("+44", "+380")} aria-describedby="sign-in-help" />
    <FieldDescription id="sign-in-help">
      {tr("Enter the number of this account with the country code. Telegram will send a code.",
        "Введи номер цього акаунта з кодом країни. Telegram надішле код.")}
    </FieldDescription>
  </Field>
)

export const CodeStep = ({ invalid }: { invalid: boolean }) => (
  <Field>
    <FieldLabel htmlFor="sign-in-code">{tr("Code", "Код")}</FieldLabel>
    <Input id="sign-in-code" data-secret aria-invalid={invalid} type="text" inputMode="numeric" maxLength={16} autoComplete="one-time-code" spellCheck={false}
      aria-describedby="sign-in-help" className="h-12! text-center text-xl! font-medium tracking-[0.3em] tabular-nums" />
    <FieldDescription id="sign-in-help">
      {tr("Enter the code Telegram has sent: to the app on another device or by SMS. No code? Cancel the sign-in and check the number.",
        "Введи код, який надіслав Telegram: у застосунок на іншому пристрої або в SMS. Код не прийшов? Скасуй вхід і перевір номер.")}
    </FieldDescription>
  </Field>
)

export function PasswordStep({ hint, invalid }: { hint: string; invalid: boolean }) {
  const [shown, setShown] = useState(false)
  const Icon = shown ? EyeOffIcon : EyeIcon
  return (
    <Field>
      <FieldLabel htmlFor="sign-in-password">{tr("Two-step verification password", "Пароль двоетапної перевірки")}</FieldLabel>
      <div className="relative">
        <Input id="sign-in-password" data-secret aria-invalid={invalid} type={shown ? "text" : "password"} maxLength={256} autoComplete="one-time-code" autoCapitalize="none"
          spellCheck={false} data-1p-ignore data-lpignore="true" aria-describedby="sign-in-help" className="pr-11" />
        <Button type="button" variant="ghost" size="icon-sm" onClick={() => setShown(!shown)}
          aria-label={shown ? tr("Hide the password", "Сховати пароль") : tr("Show the password", "Показати пароль")}
          className="absolute top-1/2 right-0.5 -translate-y-1/2 text-muted-foreground"><Icon /></Button>
      </div>
      <FieldDescription id="sign-in-help">
        {tr("The account is protected by a two-step verification password.", "Акаунт захищено паролем двоетапної перевірки.")}
        {hint && <> {tr("Hint:", "Підказка:")} <span className="font-medium wrap-anywhere text-foreground">{hint}</span></>}
      </FieldDescription>
    </Field>
  )
}

export const SavingStep = () => (
  <div role="status" className="grid justify-items-center gap-3 py-6 text-center">
    <Spinner role="none" aria-hidden className="size-7 text-brand" />
    <p className="font-medium">{tr("You are signed in", "Вхід виконано")}</p>
    <p className="text-sm text-muted-foreground">
      {tr("The collector is picking up the account, this takes up to a minute...", "Збирач приймає акаунт, це до хвилини...")}
    </p>
  </div>
)
