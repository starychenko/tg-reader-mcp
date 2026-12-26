// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { PlusIcon, SmartphoneIcon } from "lucide-react"
import { Nothing } from "@/components/nothing"
import { Button } from "@/components/ui/button"
import type { Account } from "@/lib/api"
import { openAccount } from "@/lib/account-url"
import { tr } from "@/lib/lang"

/** There is nothing to show data of: no accounts yet, or the one in the address is gone. */
export function NoAccount({ list, onConnect }: { list: Account[]; onConnect: () => void }) {
  if (!list.length) return (
    <Nothing icon={SmartphoneIcon} title={tr("No accounts yet", "Акаунтів ще немає")}
      text={tr("Connect a Telegram account, and its chats will appear here.", "Підключи акаунт Telegram, і тут зʼявляться його чати.")}>
      <Button onClick={onConnect}><PlusIcon /> {tr("Connect an account", "Підключити акаунт")}</Button>
    </Nothing>
  )
  return (
    <Nothing icon={SmartphoneIcon} title={tr("There is no such account or it is turned off", "Такого акаунта немає або його вимкнено")}
      text={tr("Choose another account.", "Вибери інший акаунт.")}>
      {list.map((a) => <Button key={a.id} variant="outline" onClick={() => openAccount(a.id)}>{a.title}</Button>)}
    </Nothing>
  )
}
