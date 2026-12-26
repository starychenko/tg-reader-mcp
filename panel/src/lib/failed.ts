// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { toast } from "sonner"
import { tr } from "@/lib/lang"

/** Says what did not work. It stays longer than the 4 s of a success: nothing else on the page tells about it. */
export const failed = (text: string) => { toast.error(text, { duration: 15_000 }) }

/** The same for a form that is gone by now, with nothing left to look at. Without an answer the server may have done it. `done` is a
 *  participle: tr("saved", "збережено"). */
export const failedAway = (what: string, done: string, error: string, answered: boolean) =>
  failed(answered ? tr(`${what}: not ${done}, ${error}`, `${what}: не ${done}, ${error}`)
    : tr(`${what}: it is not known whether it was ${done} (${error}). Open it and check`, `${what}: невідомо, чи ${done} (${error}). Відкрий і перевір`))
