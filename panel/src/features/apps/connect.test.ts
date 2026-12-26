// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it } from "vitest"
import type { AppQuestion } from "@/lib/api"
import { doubtsOf, givenBy } from "./connect"

const question: AppQuestion = {
  id: "q", name: "Чат", host: "chat.example", to: "chat.example", loopback: false, accounts: [{ title: "Робочий", writes: "off", direct: 0 }], closed: 0, chosen: null,
}
const work = (writes: "off" | "self" | "send", direct = 0) => ({ title: "Робочий", writes, direct })

it("says what the app gets with a yes", () => {
  expect(givenBy(question)).toEqual([["Акаунт", "Робочий"], ["Чати", "читати всі"], ["У Telegram", "лише читати"]])
  const given = givenBy({ ...question, closed: 3, accounts: [work("send", 4), { title: "Крамниця", writes: "self", direct: 1 }] })
  expect(given.slice(0, 2)).toEqual([["Акаунти", "Робочий, Крамниця"], ["Чати", "читати всі, крім закритих для агента (3)"]])
  expect(given.slice(2).map(([name]) => name)).toEqual(["У Telegram, Робочий", "У Telegram, Крамниця"])
  expect(given[2]![1]).toContain("у 4 чатах одразу, в решті після твого підтвердження")
  expect(given[3]![1]).not.toMatch(/писати/)   // a level the owner has gone back from: the chats he chose for it mean nothing
})

it("names only the chosen chats while agents see no others", () => {
  expect([0, 5].map((chosen) => givenBy({ ...question, closed: 3, chosen })[1]![1])).toEqual(["читати лише вибрані тобою, зараз 0", "читати лише вибрані тобою, зараз 5"])
})

it("says one thing of all the accounts once", () => {
  expect(givenBy({ ...question, accounts: [work("self"), work("self", 2)] }).map(([name]) => name)).toEqual(["Акаунти", "Чати", "У Telegram"])
  expect([0, 1].map((n) => givenBy({ ...question, accounts: [work("send", n)] })[2]![1].split("; ")[1]))
    .toEqual(["писати іншим від твого імені після твого підтвердження", "писати іншим від твого імені: у 1 чаті одразу, в решті після твого підтвердження"])
  expect(givenBy({ ...question, accounts: [] })).toEqual([["Акаунти", "ще жодного не підключено"], ["Чати", "читати всі"]])
})

it("has nothing to warn of where the access goes to the site that asks", () => { expect(doubtsOf(question)).toEqual([]) })

it("warns of another site, of this computer and of letters that look like others", () => {
  expect(doubtsOf({ ...question, to: "other.example" })).toEqual([[expect.stringMatching(/інший сайт:$/), "other.example"]])
  expect(doubtsOf({ ...question, to: "localhost", loopback: true })).toEqual([[expect.stringMatching(/^Отримати доступ може будь-яка програма на цьому/), "localhost"]])
  expect(doubtsOf({ ...question, host: "xn--80aqu.example", to: "xn--80aqu.example" })).toEqual([[expect.stringMatching(/вдавати знайомий сайт:$/), "xn--80aqu.example"]])
  expect(doubtsOf({ ...question, to: "chat.xn--80aqu.example" })).toHaveLength(2)
  expect(doubtsOf({ ...question, host: "my-xn--80aqu.example", to: "my-xn--80aqu.example" })).toEqual([])
})
