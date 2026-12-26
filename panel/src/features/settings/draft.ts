// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Account, ServiceKey, Setting, Settings, SettingsGroup, SettingValue, Usage } from "@/lib/api"
import type { Question } from "@/components/confirm-dialog"
import type { Tone } from "@/features/status/health"
import { count } from "@/lib/format"

// What the owner changed lies apart from what the server sent: a refresh brings new values under the changes and never
// over them. A draft holds what stands in the control, so a half-typed number or list stays as it is typed.
export type Raw = boolean | string | string[]
export type Draft = Readonly<Record<string, Raw>>

/** It is typed letter by letter, so what stands in the control may be half of it. */
export const isTyped = (s: Setting) => s.kind === "int" || s.kind === "words"

export const rawOf = (s: Setting): Raw => (s.kind === "int" ? String(s.value) : s.kind === "words" ? s.value.join(", ") : s.value)

/** The limits of the server (settings.py), so that a mistake is named beside its control. */
export function read(s: Setting, raw: Raw): { value: SettingValue } | { error: string } {
  if (s.kind === "int") {
    const text = String(raw).trim(), n = Number(text)
    if (!text) return { error: "Впиши число" }
    return Number.isInteger(n) && n >= s.min && n <= s.max ? { value: n } : { error: `Ціле число від ${s.min} до ${s.max}` }
  }
  if (s.kind === "words") {
    const words = String(raw).split(",").map((w) => w.trim().toLowerCase()).filter(Boolean)
    if (!words.length) return { error: "Впиши хоча б одне слово" }
    if (words.length > 40) return { error: "Не більше 40 слів" }
    return words.some((w) => w.length > 60) ? { error: "Слово не довше 60 символів" } : { value: words }
  }
  return { value: raw }
}

const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b)

/** Is there anything to save in this control? A mistake counts: it waits for the owner too. */
export function isChanged(s: Setting, raw: Raw | undefined) {
  if (raw === undefined) return false
  const now = read(s, raw)
  return "error" in now || !same(now.value, s.value)
}

export function changesOf(groups: SettingsGroup[], draft: Draft) {
  const values: Record<string, SettingValue> = {}, errors: Record<string, string> = {}
  for (const s of groups.flatMap((g) => g.items)) {
    const raw = draft[s.key]
    if (raw === undefined || !isChanged(s, raw)) continue
    const now = read(s, raw)
    if ("error" in now) errors[s.key] = now.error; else values[s.key] = now.value
  }
  return { values, errors, n: Object.keys(values).length + Object.keys(errors).length }
}

export const without = <T>(all: Readonly<Record<string, T>>, keys: string[]): Record<string, T> =>
  Object.fromEntries(Object.entries(all).filter(([key]) => !keys.includes(key)))

/** The saved values stand in the page at once, even if the next answer of the server is late or lost. */
export const withValues = (settings: Settings, values: Record<string, SettingValue>): Settings => ({
  ...settings,
  groups: settings.groups.map((g) => ({ ...g, items: g.items.map((s) => (s.key in values ? { ...s, value: values[s.key] } as Setting : s)) })),
})

/** The folders of Telegram and those saved that are gone from it. */
export const folderList = (known: string[], saved: string[]) => [...new Set([...known, ...saved])]

/** The saved ones keep their order, new ones come after: ticking a folder off and on again is no change. */
export function toggleFolder(saved: string[], picked: string[], folder: string, on: boolean) {
  const now = new Set(picked)
  if (on) now.add(folder); else now.delete(folder)
  return [...saved.filter((f) => now.has(f)), ...[...now].filter((f) => !saved.includes(f))]
}

/** Whom a group of settings concerns; nothing to say with one account. Without the list the note is still true, only without a name. */
export function scopeNote(shared: boolean, list: Account[] | undefined, own: Account | undefined) {
  if (list && list.length < 2) return ""
  if (shared) return "Спільне для всіх акаунтів."
  return own ? `Лише для акаунта "${own.title}".` : "Лише для цього акаунта."
}

/** Would leaving the page lose a change? `sent` is on its way to the server and counts as saved, what was changed after that does not. */
export const isLost = (settings: Settings | undefined, draft: Draft, sent: Record<string, SettingValue>) =>
  settings !== undefined && changesOf(withValues(settings, sent).groups, draft).n > 0

/** What leaving the page now would lose; with nothing to lose the settings are still being saved. `unsure`: the answer to a saving
    was lost. `keys`: some key stands in its input, not saved with its own button. */
export function leaveQuestion({ lost, unsure, keys }: { lost: boolean; unsure: boolean; keys: boolean }): Question {
  const answers = { yes: "Піти", no: "Лишитись" }
  if (unsure) return {
    title: "Піти, не дочекавшись відповіді?", ...answers,
    text: "Сервер не відповів, тож невідомо, що збережено, а незбережене пропаде. Коли звʼязок повернеться, сторінка це покаже."
      + (keys ? " Вставлений ключ ще не збережено, він теж пропаде." : ""),
  }
  if (!lost && !keys) return { title: "Піти, не чекаючи?", text: "Налаштування ще зберігаються. Якщо не вийде, про це буде повідомлення.", ...answers }
  return {
    title: "Піти без збереження?", ...answers,
    text: lost && keys ? "Змінені налаштування і вставлений ключ ще не збережено, вони пропадуть."
      : keys ? "Вставлений ключ ще не збережено, він пропаде." : "Змінені налаштування ще не збережено, вони пропадуть.",
  }
}

const two = (x: number) => x.toFixed(2).replace(".", ",")

/** What recognition did, line by line. */
export function usageLines(kind: string, u: Usage) {
  const spent = [`Цього місяця: ${count(u.n)}`, `${kind === "voice" ? `${two(u.hours)} год, ` : ""}${two(u.usd)} $ за прайсом`]
  return u.waiting == null ? spent : [...spent, `у черзі ${count(u.waiting)}`]
}

export function keyState(k: ServiceKey): { tone: Tone; text: string } | null {
  if (k.hint == null) return null
  if (k.status === "ok") return { tone: "ok", text: "працює" }
  return k.status ? { tone: "bad", text: k.status } : { tone: "wait", text: "перевіряється" }
}

export const isChecking = (k: ServiceKey) => k.hint != null && !k.status
