// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it } from "vitest"
import { accountOf, sameDocument, withAccount } from "./account-url"
import { calendarDay, count, day, initials, messages, moment, plural, showTimesOf, size } from "./format"

const plain = (s: string) => s.replace(/\s/g, " ")

it("formats numbers, sizes and Kyiv time", () => {
  expect(plain(count(12345))).toBe("12 345")
  expect([0, 5, 3_400_000, 4_260_000_000, 52_000_000_000].map(size)).toEqual(["0 МБ", "до 1 МБ", "3 МБ", "4,3 ГБ", "52 ГБ"])
  expect(day("2026-12-23T22:30:00Z")).toBe("24.12.2026")
  expect(moment("2026-07-01T09:05:00Z")).toBe("01.07, 12:05")
  expect([day(null), moment(null)]).toEqual(["-", "ще не було"])
})

it("shows times of the zone the server counts days in", () => {
  try {
    showTimesOf("America/New_York")
    expect([day("2026-12-23T02:30:00Z"), plain(moment("2026-07-01T09:05:00Z"))]).toEqual(["22.12.2026", "01.07, 05:05"])
    showTimesOf("Mars/Olympus")   // one that this browser does not know: the last one stays
    expect(day("2026-12-23T02:30:00Z")).toBe("22.12.2026")
  } finally {
    showTimesOf("Europe/Kyiv")
  }
})

it("leaves a day of the calendar the same in every zone", () => {
  try {
    showTimesOf("America/New_York")
    expect(calendarDay("2026-12-24")).toBe("24.12.2026")
  } finally {
    showTimesOf("Europe/Kyiv")
  }
})

it("puts the word after a number in its form", () => {
  const days = (n: number) => `${n} ${plural(n, "день", "дні", "днів")}`
  expect([1, 2, 4, 5, 11, 12, 21, 23, 25, 111, 121].map(days))
    .toEqual(["1 день", "2 дні", "4 дні", "5 днів", "11 днів", "12 днів", "21 день", "23 дні", "25 днів", "111 днів", "121 день"])
  expect([1, 34, 1200].map(messages).map(plain)).toEqual(["1 повідомлення", "34 повідомлення", "1 200 повідомлень"])
})

it("makes initials", () => {
  expect(["Тест Основний", "їжак", "@work 2", "", "🎉"].map(initials)).toEqual(["ТО", "Ї", "W2", "?", "?"])
})

it("keeps the account in the address", () => {
  expect([accountOf("?account=2&x=1"), accountOf("")]).toEqual(["2", null])
  expect(withAccount("http://p/?x=1&account=1#people", 2)).toBe("http://p/?x=1&account=2#people")
  expect(withAccount("http://p/", 2, "#chats")).toBe("http://p/?account=2#chats")
  expect(sameDocument("http://p/?account=2#a", "http://p/?account=2")).toBe(true)
  expect(sameDocument("http://p/?account=2", "http://p/?account=1")).toBe(false)
})
