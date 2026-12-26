// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Question } from "@/components/confirm-dialog"
import { ApiError } from "@/lib/api"
import { tr } from "@/lib/lang"

/** The owner takes something from agents, and messages that they have scheduled there are still to be sent: how many. The server has done
 *  nothing then, it asks whether to cancel them. 0: it is another error. */
export const stillAhead = (e: unknown) => (e instanceof ApiError && e.status === 409 && typeof e.data.scheduled === "number" ? e.data.scheduled : 0)

/** `chat`: the title of the only chat it is about. */
export function aheadQuestion(title: string, yes: string, n: number, chat?: string): Question {
  const where = chat == null ? "" : tr(` in "${chat}"`, ` в чат "${chat}"`)
  return {
    title, yes, no: tr("Leave as is", "Лишити як є"), calm: true, tick: tr("Cancel these messages", "Скасувати ці повідомлення"),
    text: tr(`Agents have scheduled messages${where} that are not sent yet: ${n}. Unless they are cancelled, Telegram will send them at their time.`,
      `Агенти відклали повідомлення${where}, ще не надіслано: ${n}. Якщо їх не скасувати, Telegram надішле їх у призначений час.`),
  }
}
