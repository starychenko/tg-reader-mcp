// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Question } from "@/components/confirm-dialog"
import { ApiError } from "@/lib/api"
import { tr } from "@/lib/lang"

/** The owner takes something from agents, and messages that they have scheduled there are still to be sent: how many. The server has done
 *  nothing then, it asks whether to cancel them. 0: it is another error. */
export const stillAhead = (e: unknown) => (e instanceof ApiError && e.status === 409 && typeof e.data.scheduled === "number" ? e.data.scheduled : 0)

/** The same question, which also tells of `n` such messages and asks what to do with them. `where` they are: inChat() or IN_HIDDEN. */
export const withAhead = (question: Question, n: number, where = ""): Question => !n ? question : {
  ...question, no: tr("Leave as is", "Лишити як є"),
  // "these" would be far from what it is about, below the names of chats
  tick: question.text ? tr("Cancel the scheduled messages", "Скасувати відкладені повідомлення") : tr("Cancel these messages", "Скасувати ці повідомлення"),
  text: [question.text, tr(`Agents have scheduled messages${where}, not sent yet: ${n}. Unless they are cancelled, Telegram will send them at their time.`,
    `Агенти відклали повідомлення${where}, ще не надіслано: ${n}. Якщо їх не скасувати, Telegram надішле їх у призначений час.`)].filter(Boolean).join("\n\n"),
}
export const inChat = (title: string) => tr(` in "${title}"`, ` в чат "${title}"`)
export const IN_HIDDEN = tr(" in the chats that will be hidden", " у чати, які сховаються")

/** The question of them alone. */
export const aheadQuestion = (title: string, yes: string, n: number, where?: string) => withAhead({ title, text: "", yes, calm: true }, n, where)
