// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Question } from "@/components/confirm-dialog"
import type { Chat } from "@/lib/api"
import { day, messages, plural, size } from "@/lib/format"
import { tr } from "@/lib/lang"
import { aheadQuestion, IN_HIDDEN, inChat } from "@/lib/scheduled"

const KIND: Record<string, string> = {
  user: tr("private chat", "особистий"), group: tr("group", "група"), supergroup: tr("group", "група"), channel: tr("channel", "канал"), bot: tr("bot", "бот"),
}

export function originOf(c: Chat) {
  const kind = KIND[c.kind] ?? tr("other", "інше")
  if (c.closed) return kind   // neither the folder nor the rule counts
  return c.in_folder ? tr(`${kind}, from a saved folder`, `${kind}, з папки, що зберігається`) : c.saved ? tr(`${kind}, added by hand`, `${kind}, додано вручну`) : kind
}

/** What is going on with the chat or what the rule advises; null when there is nothing to say. `noLogin`: see needsLogin(). */
export function noteOf(c: Chat, noLogin = false): { text: string; about: "advice" | "progress" | "gone" | "closed" } | null {
  const advice = (text: string) => ({ text, about: "advice" as const }), progress = (text: string) => ({ text, about: "progress" as const })
  if (c.closed && !c.purging) return { text: tr("closed to the agent", "закрито для агента"), about: "closed" }
  if (c.gone && !c.purging) return { text: tr("no longer in Telegram", "немає в Telegram"), about: "gone" }   // nothing more will happen to it
  if (c.hint === "add") return advice(tr("you often talk, but it is not saved", "спілкуєтесь часто, але не зберігається"))
  if (c.hint === "drop") return advice(tr("you rarely talk, you can turn it off", "спілкуєтесь рідко, можна вимкнути"))
  if (c.purging) return progress(tr("deleting, up to a few minutes", "видаляється, до кількох хвилин"))
  if (c.pending && !c.saved) return progress(tr("turning off, up to a few minutes", "вимикається, до кількох хвилин"))
  if (c.pending) return progress(noLogin ? tr("will be saved once you sign in", "почне зберігатись після входу") : tr("turning on, up to a few minutes", "вмикається, до кількох хвилин"))
  if (c.saved && c.done === false) return progress(noLogin ? tr("history resumes once you sign in", "історія дочитається після входу") : tr("history is still being read", "історія ще дочитується"))
  return null
}

export const daysOf = (c: Chat) => (c.days == null ? "-" : `${c.days}${c.capped ? "+" : ""}`)

/** Only a chat that is off has something to delete by hand. */
export const canPurge = (c: Chat) => !c.saved && c.n > 0 && !c.purging

/** A chat that is gone from Telegram is never turned on again, a closed one has to be opened first. */
export const canSwitch = (c: Chat) => !c.closed && (!c.gone || c.saved)

export const purgeText = (c: Chat) =>
  `"${c.title}": ${messages(c.n)}${c.files ? tr(` and files, ${size(c.files)}`, ` і файли, ${size(c.files)}`) : ""}. `
  + (c.gone ? tr("This is deleted from the database for good and cannot be downloaded again: the chat is no longer in Telegram.",
    "З бази зникне назавжди, а завантажити знову не вийде: чату вже немає в Telegram.")
    : tr("This is deleted from the database for good, nothing changes in Telegram itself.", "З бази зникне назавжди, у самому Telegram нічого не зміниться."))
  + tr(" The daily backups keep the text until they expire, usually for about two weeks.",
    " У щоденних копіях бази текст лишатиметься, доки не мине строк їх зберігання, зазвичай близько двох тижнів.")

export const purgeQuestion = (c: Chat): Question => ({
  title: tr("Delete what is saved?", "Видалити збережене?"), text: purgeText(c), yes: tr("Delete", "Видалити"),
})

/** What the owner may do about the agent seeing this chat, while it sees `only` the chosen ones. "folder": nothing here, it is seen through a
 *  folder. A closed chat is opened first, and one that is gone from Telegram may only be taken off. */
export const sightOf = (c: Chat, only: boolean): "show" | "hide" | "folder" | null =>
  !only || c.closed ? null : c.by_folder != null ? "folder" : c.chosen ? "hide" : c.gone ? null : "show"

/** The agent sees the chat: said only where most of them are hidden. */
export const seeMark = (c: Chat, only: boolean) => !only || !c.sees ? null
  : c.by_folder != null ? tr(`seen through the folder "${c.by_folder}"`, `бачить через папку "${c.by_folder}"`) : tr("the agent sees it", "агент бачить")

/** Something new may come there from somebody else: to write at once and to wake apps is for such a chat. */
export const canAllow = (c: Chat) => !c.closed && !c.gone && !c.own

/** The agent writes in the chat at once. `noSend`: see useNoSend(). */
export const writeMark = (c: Chat, noSend: boolean) =>
  !c.direct || !canAllow(c) ? null : noSend ? { text: tr("write permission not active yet", "дозвіл писати ще не діє"), works: false }
    : { text: tr("the agent writes at once", "агент пише одразу"), works: true }

export const writeQuestion = (c: Chat, noSend: boolean): Question => ({
  title: tr("Allow writing here at once?", "Дозволити писати сюди одразу?"), yes: tr("Allow", "Дозволити"), calm: true,
  text: tr(
    `"${c.title}": when you ask, the agent will send, edit and forward messages here, react and mark the chat as read without a confirmation each time. You still confirm deletions, except of messages the agent itself wrote here at once.`,
    `"${c.title}": коли попросиш, агент надсилатиме, правитиме й пересилатиме сюди повідомлення, ставитиме реакції та "прочитано" без окремого підтвердження. Видалення й далі підтверджуєш ти, крім того, що агент сам тут написав одразу.`)
    + (noSend ? tr(' For now this changes nothing: messages are turned off, you can allow them on the Settings page.',
      ' Поки що це нічого не змінить: повідомлення вимкнено, дозволити їх можна на сторінці "Налаштування".') : ""),
})

/** Only what is true of this chat: who writes there, whether he is a stranger, and what the agent may do there. `noSend`: see useNoSend(). */
export function wakeQuestion(c: Chat, noSend: boolean): Question {
  const alone = c.kind === "user" || c.kind === "bot", open = c.username != null && (c.kind === "group" || c.kind === "supergroup")
  const from = c.kind === "user" ? tr("from this person", "цієї людини") : c.kind === "bot" ? tr("from this bot", "цього бота") : tr("here from anybody but you", "тут від будь-кого, крім тебе,")
  const often = alone ? "" : open ? tr(". The group is public: anybody can write here, and there may be many starts", ". Група публічна: писати сюди може будь-хто, тож запусків може бути багато")
    : tr(", and if much is written here, there will be many starts", ", а якщо тут багато пишуть, запусків буде багато")
  const where = c.direct ? tr("here, though you have allowed it", "сюди, хоч ти це й дозволив") : tr("where you have allowed it", "туди, де ти це дозволив")
  return {
    title: tr("Let this chat wake apps?", "Дозволити цьому чату будити застосунки?"), yes: tr("Allow", "Дозволити"), calm: true,
    text: tr(
      `"${c.title}": every new message ${from} will by itself start the agent of a connected app that has asked for it. It will read the chat, and what is written there may try to steer it. Each start uses up the limits of that app${often}.`,
      `"${c.title}": кожне нове повідомлення ${from} саме запускатиме агента в підключеному застосунку, який про це попросив. Він прочитає чат, а написане там може спробувати ним керувати. Кожен запуск витрачає ліміти застосунку${often}.`)
      + (noSend ? "" : tr(`\n\nSuch an app writes nothing to others at once, not even ${where}: you confirm each message.`,
        `\n\nІншим такий застосунок одразу не пише, навіть ${where}: кожне повідомлення підтверджуєш ти.`)),
  }
}

/** What the owner takes from agents: he closes the chat to them, hides one or many, or they write there at once no more. */
export type Take = "close" | "hide" | "take"

/** `n`: how many messages agents have scheduled there. */
export function takeQuestion(what: Take, chats: Chat[], n: number) {
  const where = chats.length > 1 ? IN_HIDDEN : inChat(chats[0]!.title)
  if (what === "close") return aheadQuestion(tr("Close the chat to the agent?", "Закрити чат для агента?"), tr("Close", "Закрити"), n, where)
  if (what === "take") return aheadQuestion(tr("Take back writing at once?", "Зняти дозвіл писати одразу?"), tr("Take back", "Зняти"), n, where)
  return aheadQuestion(chats.length > 1 ? tr("Hide the selected chats from the agent?", "Сховати вибрані чати від агента?") : tr("Hide the chat from the agent?", "Сховати чат від агента?"),
    tr("Hide", "Сховати"), n, where)
}

/** The numbers of a chat in words, line by line, for a narrow screen. */
export function factsOf(c: Chat) {
  const stored = [c.n > 0 && messages(c.n), c.files > 0 && size(c.files), c.since && tr(`since ${day(c.since)}`, `з ${day(c.since)}`)]
  const active = [
    c.days != null && tr(`${daysOf(c)} ${c.capped ? "days" : plural(c.days, "day", "days")} a month`,
      `${daysOf(c)} ${c.capped ? "днів" : plural(c.days, "день", "дні", "днів")} за місяць`),
    c.last && tr(`last on ${day(c.last)}`, `останнє ${day(c.last)}`),
  ]
  return [stored, active].map((line) => line.filter((fact) => typeof fact === "string")).filter((line) => line.length)
}
