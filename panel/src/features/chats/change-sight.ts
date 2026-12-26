// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { toast } from "sonner"
import type { Question } from "@/components/confirm-dialog"
import type { Ask, Said } from "@/hooks/use-ask"
import type { SightChanged } from "@/lib/api"
import { plural } from "@/lib/format"
import { tr } from "@/lib/lang"
import { stillAhead } from "@/lib/scheduled"

/** Whatever changes what the agent sees goes through here, and only here: a chat closed, shown or hidden, alone or with others, a folder,
 *  the mode; and writing at once, given and taken back. When messages that agents have scheduled there would be left behind, the server has
 *  changed nothing yet and tells how many: `ahead` makes a question of that number, and the owner says what to do with them. `said`: what he has
 *  said of them already. Null: he wants none of it, and nothing is changed. */
export async function changeSight(send: (cancel?: boolean) => Promise<SightChanged>, ask: Ask, ahead: (n: number) => Question, said?: Said): Promise<SightChanged | null> {
  if (said === null) return null
  try {
    return await send(said)
  } catch (e) {
    const n = stillAhead(e)
    if (!n) throw e
    const cancel = await ask(ahead(n))
    return cancel === null ? null : send(cancel)
  }
}

/** Says what has changed, and what went with it: nothing else on the page tells of that, so the message stays longer then. */
export function sightChanged(text: string, { direct_off: off = 0, cancelled = 0 }: SightChanged) {
  toast.success(text
    + (off ? tr(`. Permission to write at once taken back in ${off} ${plural(off, "chat", "chats")}. It does not come back by itself with the chat, you have to give it anew`,
      `. Дозвіл писати одразу знято, чатів: ${off}. Разом з чатом дозвіл сам не повернеться, його треба дати ще раз`) : "")
    + (cancelled ? tr(`. Scheduled messages being cancelled: ${cancelled}`, `. Скасовуються відкладені повідомлення: ${cancelled}`) : ""),
  { duration: off || cancelled ? 15_000 : 8_000 })
}
