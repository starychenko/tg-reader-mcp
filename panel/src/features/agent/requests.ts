// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { DatabaseIcon, ForwardIcon, MessageCircleQuestionMarkIcon, PencilIcon, SendIcon, SlidersHorizontalIcon, SmilePlusIcon, Trash2Icon, Undo2Icon, type LucideIcon } from "lucide-react"
import type { AgentRequest, AgentWork } from "@/lib/api"
import type { Tone } from "@/features/status/health"
import { moment } from "@/lib/format"

interface Kind { name: string; icon: LucideIcon; deletes?: true }
const KIND: Record<AgentRequest["kind"], Kind> = {
  send: { name: "Надіслати повідомлення", icon: SendIcon }, forward: { name: "Переслати повідомлення", icon: ForwardIcon },
  edit: { name: "Змінити повідомлення", icon: PencilIcon }, delete: { name: "Видалити повідомлення", icon: Trash2Icon, deletes: true },
  react: { name: "Поставити реакцію", icon: SmilePlusIcon }, undo: { name: "Скасувати зміну", icon: Undo2Icon },
  setting: { name: "Змінити налаштування", icon: SlidersHorizontalIcon }, purge: { name: "Видалити збережене", icon: DatabaseIcon, deletes: true },
}
export const kindOf = (kind: AgentRequest["kind"]): Kind => Object.hasOwn(KIND, kind) ? KIND[kind] : { name: "Запит", icon: MessageCircleQuestionMarkIcon }

/** Can it still be answered? */
export const isOpen = (r: AgentRequest) => r.status === "waiting" && !r.late
export const countOpen = (work: AgentWork | undefined) => work?.requests.filter(isOpen).length ?? 0

/** What stands on top, each with its whole text: the requests that wait and those of `held`, which waited there a moment ago. The
    oldest come first and an answered one stays where it was, so that the button under the pointer is never one of another request. */
export const cardsOf = (requests: AgentRequest[], held: ReadonlySet<number>) =>
  requests.filter((r) => isOpen(r) || held.has(r.id)).sort((a, b) => a.id - b.id)

const answeredAt = (r: AgentRequest) => r.decided_at ?? r.at

export const answeredOf = (requests: AgentRequest[], held: ReadonlySet<number>) =>
  requests.filter((r) => !isOpen(r) && !held.has(r.id)).sort((a, b) => Date.parse(answeredAt(b)) - Date.parse(answeredAt(a)))

const STATE: Record<AgentRequest["status"], { tone: Tone | null; text: string }> = {
  waiting: { tone: "wait", text: "чекає на тебе" }, approved: { tone: "wait", text: "виконується" }, done: { tone: "ok", text: "виконано" },
  failed: { tone: "bad", text: "не вдалося" }, declined: { tone: null, text: "відхилено" }, expired: { tone: null, text: "строк минув" },
}
/** Without a tone there is nothing good or bad in it. */
export const stateOf = (r: AgentRequest) => STATE[r.status === "waiting" && r.late ? "expired" : r.status]

const WHERE: Record<string, string> = { panel: "у панелі", bot: "у боті", terminal: "у терміналі", client: "у програмі агента" }
export const whenOf = (r: AgentRequest) => [moment(answeredAt(r)), r.decided_by && WHERE[r.decided_by]].filter(Boolean).join(", ")

/** The last request to undo this change in Telegram: a click on "Скасувати" makes one, already confirmed, and the collector does it. */
export const undoOf = (requests: AgentRequest[], change: number) =>
  requests.filter((r) => r.change === change).sort((a, b) => b.id - a.id)[0]

const DOING_MS = 5 * 60_000

/** How soon the page asks again. A request confirmed long ago and still not done waits for a collector that stands still: one that
    works gives up by itself after 10 minutes. */
export function askAgainIn(work: AgentWork | undefined, now = Date.now()) {
  const doing = work?.requests.some((r) => r.status === "approved" && now - Date.parse(answeredAt(r)) < DOING_MS)
  return doing ? 2_500 : 10_000
}
