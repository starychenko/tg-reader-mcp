// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { locale, tr } from "@/lib/lang"

const numbers = new Intl.NumberFormat(locale)
/** In English the month is a word: 05.06 is the 5th of June for some and the 6th of May for others. */
const DATE = { day: tr<"numeric" | "2-digit">("numeric", "2-digit"), month: tr<"short" | "2-digit">("short", "2-digit") }
const formats = (timeZone: string) => ({
  days: new Intl.DateTimeFormat(locale, { ...DATE, year: "numeric", timeZone }),
  moments: new Intl.DateTimeFormat(locale, { ...DATE, hour: "2-digit", minute: "2-digit", timeZone }),
})
let zone = "Europe/Kyiv", times = formats(zone)
const calendar = formats("UTC").days

/** Every date below is of this zone: TZ_NAME of the server, which counts days in it. */
export function showTimesOf(timeZone: string | null) {
  if (!timeZone || timeZone === zone) return
  try {
    times = formats(timeZone)
    zone = timeZone
  } catch { /* an old browser does not know it: the zone of before */ }
}

export const count = (n: number) => numbers.format(n)
const forms = new Intl.PluralRules(locale)
/** The word after a number: (1, 2, 5) => "день", "дні", "днів"; in English two forms, (1, 2) => "day", "days". */
export function plural(n: number, one: string, few: string, many = few) {
  const form = forms.select(n)
  return form === "one" ? one : form === "few" ? few : many
}
export const messages = (n: number) =>
  tr(`${count(n)} ${plural(n, "message", "messages")}`, `${count(n)} ${plural(n, "повідомлення", "повідомлення", "повідомлень")}`)
export const day = (iso: string | null) => (iso ? times.days.format(new Date(iso)) : "-")
/** Of a date without a time: no zone moves it to the next day. */
export const calendarDay = (date: string) => calendar.format(new Date(date))
export const moment = (iso: string | null) => (iso ? times.moments.format(new Date(iso)) : tr("not yet", "ще не було"))

/** 4.3 in English, 4,3 in Ukrainian. */
export const decimal = (x: number, digits: number) => x.toFixed(digits).replace(".", tr(".", ","))

export function size(bytes: number) {
  if (!bytes) return tr("0 MB", "0 МБ")
  if (bytes >= 1e9) return decimal(bytes / 1e9, bytes >= 1e10 ? 0 : 1) + tr(" GB", " ГБ")
  return bytes >= 1e6 ? Math.round(bytes / 1e6) + tr(" MB", " МБ") : tr("under 1 MB", "до 1 МБ")
}

/** One or two letters for an avatar. */
export function initials(title: string) {
  const words = title.match(/[\p{L}\p{N}]+/gu) ?? []
  return words.slice(0, 2).map((w) => [...w][0]).join("").toUpperCase() || "?"
}
