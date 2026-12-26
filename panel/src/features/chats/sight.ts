// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Question } from "@/components/confirm-dialog"
import type { FolderPick } from "@/components/folder-picks"
import type { Chat, Opens, Sight } from "@/lib/api"
import { plural } from "@/lib/format"
import { tr } from "@/lib/lang"
import { aheadQuestion, IN_HIDDEN, withAhead } from "@/lib/scheduled"

/** What the owner changes: a folder, shown or taken off, or without its name the mode: only what is chosen, or all. */
export interface Step { folder: string | null; on: boolean }

/** What the agent is about to see; with several accounts each chat names its own. */
export type OpensList = Omit<Opens, "chats"> & { chats: (Opens["chats"][number] & { account?: string })[] }

/** Of all the accounts as one, those moved by the agent still first. */
export const together = (parts: { account: string; opens: Opens }[]): OpensList => ({
  n: parts.reduce((n, p) => n + p.opens.n, 0), by_agent: parts.reduce((n, p) => n + p.opens.by_agent, 0), scheduled: parts.reduce((n, p) => n + p.opens.scheduled, 0),
  chats: parts.flatMap((p) => p.opens.chats.map((c) => (parts.length > 1 ? { ...c, account: p.account } : c))).sort((a, b) => Number(b.by_agent) - Number(a.by_agent)),
})

/** The folders of Telegram, then the chosen ones that are gone from it. Without the list of Telegram none is called gone. */
export function foldersOf({ folders, all }: Sight): FolderPick[] {
  const chosen = new Map(folders.map((f) => [f.name.toLowerCase(), f]))
  return [
    ...[...new Set(all)].map((name) => ({ name, picked: chosen.has(name.toLowerCase()), gone: false, n: chosen.get(name.toLowerCase())?.n })),
    ...folders.filter((f) => !f.found).map((f) => ({ name: f.name, picked: true, gone: all.length > 0 })),
  ]
}

/** How many chats, where the agent writes at once now or which wake apps, will be hidden when it sees only what is chosen. */
export const wouldLose = (chats: Chat[], what: "direct" | "wakes") => chats.filter((c) => c[what] && !c.chosen && c.by_folder == null).length

const byAgent = (n: number) => !n ? "" : tr(
  `\n\nLook at the marked ones first (${n}): the agent has put them into a folder, unmuted them or taken them out of the archive, so they may be here because of that.`,
  `\n\nСпершу глянь на позначені (${n}): агент додав їх у папку, увімкнув у них звук або повернув з архіву, тож вони можуть бути тут через це.`)

export const folderQuestion = (name: string, { n, by_agent }: OpensList): Question => ({
  title: tr(`Show the folder "${name}" to the agent?`, `Показати агентові папку "${name}"?`), yes: tr("Show", "Показати"), calm: true,
  text: tr(`The agent will see ${n} more ${plural(n, "chat", "chats")}, and later everything that gets into this folder.`,
    `Агент побачить ще ${n} ${plural(n, "чат", "чати", "чатів")}, а згодом і все, що потрапить у цю папку.`) + byAgent(by_agent),
})

const ONLY = { title: tr("Show the agent only what is chosen?", "Показувати агентові лише вибране?"), yes: tr("Only what is chosen", "Лише вибране") }

/** direct, wakes: see wouldLose() */
export const onlyQuestion = ({ n, by_agent, scheduled }: OpensList, direct: number, wakes: number): Question => withAhead({
  ...ONLY, calm: true,
  text: (n ? tr(`The agent will see ${n} ${plural(n, "chat", "chats")} chosen before, and no others until you show them.`,
    `Агент бачитиме ${n} ${plural(n, "чат", "чати", "чатів")}, що ти вже вибрав раніше, а інші - лише коли покажеш.`)
    : tr("Nothing is chosen yet: the agent will see no chat until you show it one.", "Поки нічого не вибрано: агент не бачитиме жодного чату, доки не покажеш."))
    + byAgent(by_agent)
    + (direct || wakes ? "\n\n" : "")
    + (direct ? tr(`In ${direct} ${plural(direct, "chat", "chats")} that will be hidden it is allowed to write at once. `, `Йому дозволено писати одразу в чатах, які сховаються: ${direct}. `) : "")
    + (wakes ? tr(`${wakes} ${plural(wakes, "chat", "chats")} that will be hidden may wake apps. `, `Будити застосунки дозволено чатам, які сховаються: ${wakes}. `) : "")
    + (direct || wakes ? tr("That permission will be gone, and does not come back with the chat.", "Цей дозвіл зникне і разом з чатом не повернеться.") : ""),
}, scheduled, IN_HIDDEN)

/** The step hides chats, and nobody has been asked yet of `n` messages that agents have scheduled there. */
export const hideQuestion = ({ folder }: Step, n: number) => folder == null ? aheadQuestion(ONLY.title, ONLY.yes, n, IN_HIDDEN)
  : aheadQuestion(tr(`Hide the folder "${folder}" from the agent?`, `Сховати папку "${folder}" від агента?`), tr("Hide", "Сховати"), n, IN_HIDDEN)

/** n: how many chats are not closed */
export const allQuestion = (n: number, several: boolean): Question => ({
  title: tr("Show the agent all chats?", "Показати агентові всі чати?"), yes: tr("Show all", "Показати всі"), calm: true,
  text: tr(`The agent will see ${n} ${plural(n, "chat", "chats")}`, `Агент бачитиме ${n} ${plural(n, "чат", "чати", "чатів")}`)
    + (several ? tr(" in all your accounts", " в усіх твоїх акаунтах") : "") + tr(": all but the closed ones.", ": усі, крім закритих.")
    + tr(" New ones too. What you have chosen is kept, in case you change your mind.", " Нові теж. Твій вибір лишиться записаним, якщо передумаєш."),
})

export const doneText = ({ folder, on }: Step) => folder == null
  ? (on ? tr("The agent sees only what is chosen now", "Тепер агент бачить лише вибране") : tr("The agent sees every chat but the closed ones now", "Тепер агент бачить усі чати, крім закритих"))
  : on ? tr(`The folder "${folder}" is shown to the agent`, `Папку "${folder}" показано агентові`)
    : tr(`The folder "${folder}" is not shown to the agent any more`, `Папку "${folder}" агентові більше не показано`)
