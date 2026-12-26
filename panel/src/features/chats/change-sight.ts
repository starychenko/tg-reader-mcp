// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { toast } from "sonner"
import type { SightChanged } from "@/lib/api"
import { plural } from "@/lib/format"
import { tr } from "@/lib/lang"

/** Whatever changes what the agent sees goes through here, and only here: a chat closed, shown or hidden, alone or with others, a folder,
 *  the mode. What the owner has to be asked before something is hidden belongs here as well. Returns in how many chats the agent wrote at
 *  once and may do so no more. */
export async function changeSight(send: () => Promise<SightChanged>) {
  return (await send()).direct_off ?? 0
}

/** The end of a message about such a change. */
export const lostWriting = (n: number) => !n ? ""
  : tr(`. Permission to write at once taken back in ${n} ${plural(n, "chat", "chats")}. Showing a chat again does not bring it back, you have to give it anew`,
    `. Дозвіл писати одразу знято, чатів: ${n}. Коли покажеш чат знову, дозвіл сам не повернеться, його треба дати ще раз`)

/** Says what has changed. With a permission lost by it the message stays longer: nothing else on the page tells of that. */
export const sightChanged = (text: string, off: number) => { toast.success(text + lostWriting(off), { duration: off ? 15_000 : 8_000 }) }
