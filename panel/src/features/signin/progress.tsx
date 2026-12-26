// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { CheckIcon } from "lucide-react"
import { tr } from "@/lib/lang"
import { cn } from "@/lib/utils"
import type { Step } from "./sign-in"

const PARTS = [tr("Sign-in", "Вхід"), tr("Password, if any", "Пароль, якщо є"), tr("Done", "Готово")]
const PART: Record<Step, number> = { intro: 0, qr: 0, phone: 0, code: 0, failed: 0, password: 1, saving: 2, done: 3 }

export function Progress({ step }: { step: Step }) {
  const at = PART[step]
  return (
    <ol className="flex gap-2" aria-label={tr("Steps of the sign-in", "Кроки входу")}>
      {PARTS.map((name, i) => (
        <li key={name} aria-current={i === at ? "step" : undefined} className="flex-1">
          <span className={cn("block h-1 rounded-full transition-colors", i <= at ? "bg-primary" : "bg-secondary")} />
          <span className={cn("mt-1.5 flex items-center gap-1 text-xs whitespace-nowrap", i === at ? "font-medium text-foreground" : "text-muted-foreground")}>
            {name}{i < at && <CheckIcon aria-label={tr("completed", "пройдено")} className="size-3" />}
          </span>
        </li>
      ))}
    </ol>
  )
}
