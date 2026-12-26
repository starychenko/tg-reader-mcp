// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { CircleCheckIcon } from "lucide-react"
import type { Connected, Outcome } from "./sign-in"

const saved = (a: Connected) => a.wasListed
  ? "Чати з папок, вибраних у налаштуваннях, збережуться самі, решту увімкни на вкладці Чати"
  : "Поки жоден чат не зберігається: увімкни потрібні на вкладці Чати"

export const connectedText = (a: Connected) => a.messages ? "Акаунт підключено знову" : `Акаунт підключено. ${saved(a)}`

function words(outcome: Outcome): [title: string, text: string] {
  switch (outcome.kind) {
    case "fresh": return outcome.account.messages ? ["Акаунт підключено знову", outcome.account.title]
      : ["Акаунт підключено", `${saved(outcome.account)}.`]
    case "again": return ["Вхід оновлено", "Збирач знову читає чати цього акаунта."]
    case "known": return ["Вхід оновлено", "Цей акаунт уже підключено."]
    case "unread": return ["Вхід виконано", "Але список акаунтів не вдалося прочитати: онови сторінку."]
  }
}

export function Done({ outcome }: { outcome: Outcome }) {
  const [title, text] = words(outcome)
  return (
    <div role="status" className="grid justify-items-center gap-3 py-6 text-center">
      <CircleCheckIcon aria-hidden className="size-9 text-success" />
      <p className="font-medium">{title}</p>
      <p className="max-w-xs text-sm text-balance wrap-anywhere text-muted-foreground">{text}</p>
    </div>
  )
}
