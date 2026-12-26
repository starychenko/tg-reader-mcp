// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { toast } from "sonner"

/** Says what did not work. It stays longer than the 4 s of a success: nothing else on the page tells about it. */
export const failed = (text: string) => { toast.error(text, { duration: 15_000 }) }

/** The same for a form that is gone by now, with nothing left to look at. Without an answer the server may have done it. */
export const failedAway = (what: string, done: string, error: string, answered: boolean) =>
  failed(answered ? `${what}: не ${done}, ${error}` : `${what}: невідомо, чи ${done} (${error}). Відкрий і перевір`)
