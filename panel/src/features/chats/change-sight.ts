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

/** What a chat hidden, closed or no longer saved has lost with that; empty: nothing. `direct`, `wakes`: in how many chats. */
export function takenBack(direct: number, wakes: number) {
  const lost = [[direct, tr("write at once", "писати одразу")], [wakes, tr("wake apps", "будити застосунки")]] as const
  const text = lost.map(([n, what]) => (n ? tr(`. Permission to ${what} taken back in ${n} ${plural(n, "chat", "chats")}`, `. Дозвіл ${what} знято, чатів: ${n}`) : "")).join("")
  return text && text + tr(". It does not come back by itself, you have to give it anew", ". Дозвіл сам не повернеться, його треба дати ще раз")
}

/** How long a message stays: nothing else on the page tells of what was lost. */
export const lasting = (lost: unknown) => ({ duration: lost ? 15_000 : 8_000 })

/** Says what has changed, and what went with it. */
export function sightChanged(text: string, { direct_off: off = 0, wake_off: wakes = 0, cancelled = 0 }: SightChanged) {
  toast.success(text + takenBack(off, wakes) + (cancelled ? tr(`. Scheduled messages being cancelled: ${cancelled}`, `. Скасовуються відкладені повідомлення: ${cancelled}`) : ""),
    lasting(off || wakes || cancelled))
}
