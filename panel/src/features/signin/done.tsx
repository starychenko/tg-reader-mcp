// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { CircleCheckIcon } from "lucide-react"
import { tr } from "@/lib/lang"
import type { Connected, Outcome } from "./sign-in"

const saved = (a: Connected) => a.wasListed
  ? tr("Chats from the folders chosen in the settings will be saved automatically, you can turn on the others on the Chats page",
    "Чати з папок, вибраних у налаштуваннях, збережуться самі, решту увімкни на сторінці Чати")
  : tr("No chat is saved yet: turn on the ones you need on the Chats page", "Поки жоден чат не зберігається: увімкни потрібні на сторінці Чати")
const CONNECTED = tr("Account connected", "Акаунт підключено"), CONNECTED_AGAIN = tr("Account connected again", "Акаунт підключено знову")
const RENEWED = tr("Sign-in renewed", "Вхід оновлено")

export const connectedText = (a: Connected) => a.messages ? CONNECTED_AGAIN : `${CONNECTED}. ${saved(a)}`

function words(outcome: Outcome): [title: string, text: string] {
  switch (outcome.kind) {
    case "fresh": return outcome.account.messages ? [CONNECTED_AGAIN, outcome.account.title]
      : [CONNECTED, `${saved(outcome.account)}.`]
    case "again": return [RENEWED, tr("The collector reads the chats of this account again.", "Збирач знову читає чати цього акаунта.")]
    case "known": return [RENEWED, tr("This account is already connected.", "Цей акаунт уже підключено.")]
    case "unread": return [tr("You are signed in", "Вхід виконано"),
      tr("But the list of accounts could not be read: reload the page.", "Але список акаунтів не вдалося прочитати: онови сторінку.")]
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
