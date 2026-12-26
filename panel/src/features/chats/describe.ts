// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Question } from "@/components/confirm-dialog"
import type { Chat } from "@/lib/api"
import { day, messages, plural, size } from "@/lib/format"

const KIND: Record<string, string> = { user: "особистий", group: "група", supergroup: "група", channel: "канал", bot: "бот" }

export function originOf(c: Chat) {
  const kind = KIND[c.kind] ?? "інше"
  if (c.closed) return kind   // neither the folder nor the rule counts
  return c.in_folder ? `${kind}, з папки, що зберігається` : c.saved ? `${kind}, додано вручну` : kind
}

/** What is going on with the chat or what the rule advises; null when there is nothing to say. `noLogin`: see needsLogin(). */
export function noteOf(c: Chat, noLogin = false): { text: string; about: "advice" | "progress" | "gone" | "closed" } | null {
  const advice = (text: string) => ({ text, about: "advice" as const }), progress = (text: string) => ({ text, about: "progress" as const })
  if (c.closed && !c.purging) return { text: "закрито для агента", about: "closed" }
  if (c.gone && !c.purging) return { text: "немає в Telegram", about: "gone" }   // nothing more will happen to it
  if (c.hint === "add") return advice("спілкуєтесь часто, але не зберігається")
  if (c.hint === "drop") return advice("спілкуєтесь рідко, можна вимкнути")
  if (c.purging) return progress("видаляється, до кількох хвилин")
  if (c.pending && !c.saved) return progress("вимикається, до кількох хвилин")
  if (c.pending) return progress(noLogin ? "почне зберігатись після входу" : "вмикається, до кількох хвилин")
  if (c.saved && c.done === false) return progress(noLogin ? "історія дочитається після входу" : "історія ще дочитується")
  return null
}

export const daysOf = (c: Chat) => (c.days == null ? "-" : `${c.days}${c.capped ? "+" : ""}`)

/** Only a chat that is off has something to delete by hand. */
export const canPurge = (c: Chat) => !c.saved && c.n > 0 && !c.purging

/** A chat that is gone from Telegram is never turned on again, a closed one has to be opened first. */
export const canSwitch = (c: Chat) => !c.closed && (!c.gone || c.saved)

export const purgeText = (c: Chat) =>
  `"${c.title}": ${messages(c.n)}${c.files ? ` і файли, ${size(c.files)}` : ""}. З бази зникне назавжди, `
  + (c.gone ? "а завантажити знову не вийде: чату вже немає в Telegram." : "у самому Telegram нічого не зміниться.")
  + " У щоденних копіях бази текст лишатиметься, доки не мине строк їх зберігання, зазвичай близько двох тижнів."

export const purgeQuestion = (c: Chat): Question => ({ title: "Видалити збережене?", text: purgeText(c), yes: "Видалити" })

export const canAllow = (c: Chat) => !c.closed && !c.gone && !c.own

/** The agent writes in the chat at once. `noSend`: see useNoSend(). */
export const writeMark = (c: Chat, noSend: boolean) =>
  !c.direct || !canAllow(c) ? null : noSend ? { text: "дозвіл писати ще не діє", works: false } : { text: "агент пише одразу", works: true }

export const writeQuestion = (c: Chat, noSend: boolean): Question => ({
  title: "Дозволити писати сюди одразу?", yes: "Дозволити", calm: true,
  text: `"${c.title}": коли попросиш, агент надсилатиме, правитиме й пересилатиме сюди повідомлення, ставитиме реакції та "прочитано" без окремого підтвердження. Видалення й далі підтверджуєш ти, крім того, що агент сам тут написав одразу.`
    + (noSend ? ' Поки що це нічого не змінить: повідомлення вимкнено, дозволити їх можна на сторінці "Налаштування".' : ""),
})

/** The numbers of a chat in words, line by line, for a narrow screen. */
export function factsOf(c: Chat) {
  const stored = [c.n > 0 && messages(c.n), c.files > 0 && size(c.files), c.since && `з ${day(c.since)}`]
  const active = [c.days != null && `${daysOf(c)} ${c.capped ? "днів" : plural(c.days, "день", "дні", "днів")} за місяць`, c.last && `останнє ${day(c.last)}`]
  return [stored, active].map((line) => line.filter((fact) => typeof fact === "string")).filter((line) => line.length)
}
