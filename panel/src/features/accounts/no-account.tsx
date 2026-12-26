// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { PlusIcon, SmartphoneIcon } from "lucide-react"
import { Nothing } from "@/components/nothing"
import { Button } from "@/components/ui/button"
import type { Account } from "@/lib/api"
import { openAccount } from "@/lib/account-url"

/** There is nothing to show data of: no accounts yet, or the one in the address is gone. */
export function NoAccount({ list, onConnect }: { list: Account[]; onConnect: () => void }) {
  if (!list.length) return (
    <Nothing icon={SmartphoneIcon} title="Акаунтів ще немає" text="Підключи акаунт Telegram, і тут зʼявляться його чати.">
      <Button onClick={onConnect}><PlusIcon /> Підключити акаунт</Button>
    </Nothing>
  )
  return (
    <Nothing icon={SmartphoneIcon} title="Такого акаунта немає або його вимкнено" text="Вибери інший акаунт.">
      {list.map((a) => <Button key={a.id} variant="outline" onClick={() => openAccount(a.id)}>{a.title}</Button>)}
    </Nothing>
  )
}
