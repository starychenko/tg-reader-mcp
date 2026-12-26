// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
const numbers = new Intl.NumberFormat("uk-UA")
const formats = (timeZone: string) => ({
  days: new Intl.DateTimeFormat("uk-UA", { day: "2-digit", month: "2-digit", year: "numeric", timeZone }),
  moments: new Intl.DateTimeFormat("uk-UA", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit", timeZone }),
})
let zone = "Europe/Kyiv", times = formats(zone)

/** Every date below is of this zone: TZ_NAME of the server, which counts days in it. */
export function showTimesOf(timeZone: string | null) {
  if (!timeZone || timeZone === zone) return
  try {
    times = formats(timeZone)
    zone = timeZone
  } catch { /* an old browser does not know it: the zone of before */ }
}

export const count = (n: number) => numbers.format(n)
const forms = new Intl.PluralRules("uk-UA")
/** The word after a number: (1, 2, 5) => "день", "дні", "днів". */
export function plural(n: number, one: string, few: string, many: string) {
  const form = forms.select(n)
  return form === "one" ? one : form === "few" ? few : many
}
export const messages = (n: number) => `${count(n)} ${plural(n, "повідомлення", "повідомлення", "повідомлень")}`
export const day = (iso: string | null) => (iso ? times.days.format(new Date(iso)) : "-")
/** Of a date without a time: no zone moves it to the next day. */
export const calendarDay = (date: string) => date.split("-").reverse().join(".")
export const moment = (iso: string | null) => (iso ? times.moments.format(new Date(iso)) : "ще не було")

export function size(bytes: number) {
  if (!bytes) return "0 МБ"
  if (bytes >= 1e9) return (bytes / 1e9).toFixed(bytes >= 1e10 ? 0 : 1).replace(".", ",") + " ГБ"
  return bytes >= 1e6 ? Math.round(bytes / 1e6) + " МБ" : "до 1 МБ"
}

/** One or two letters for an avatar. */
export function initials(title: string) {
  const words = title.match(/[\p{L}\p{N}]+/gu) ?? []
  return words.slice(0, 2).map((w) => [...w][0]).join("").toUpperCase() || "?"
}
