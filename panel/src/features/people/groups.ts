// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Question } from "@/components/confirm-dialog"
import type { PeopleGroup, Person } from "@/lib/api"
import { count, plural } from "@/lib/format"
import { tr } from "@/lib/lang"

/** The same limits as on the server. */
export const GROUP = { name: 60, perPerson: 20 }

export const NEW_NAME = tr("Name of a new group", "Назва нової групи")

export const tidy = (name: string) => name.trim().replace(/\s+/g, " ")
const same = (a: string, b: string) => a.toLowerCase() === b.toLowerCase()

/** What the field of a person's groups offers for what is typed in it. */
export interface Offer {
  found: string[]
  /** a name that no group has */
  create: string | null
  /** the typed name is among the chosen ones */
  chosen: string | null
}

export function offerGroups(groups: PeopleGroup[], chosen: string[], typed: string): Offer {
  const name = tidy(typed), q = name.toLowerCase(), has = chosen.find((c) => same(c, name)) ?? null
  if (chosen.length >= GROUP.perPerson) return { found: [], create: null, chosen: has }
  const found = groups.filter((g) => !chosen.includes(g.name) && g.name.toLowerCase().includes(q))
    .sort((a, b) => Number(same(b.name, name)) - Number(same(a.name, name)) || b.count - a.count).map((g) => g.name)
  return { found, create: name && !has && !groups.some((g) => same(g.name, name)) ? name : null, chosen: has }
}

/** The groups to save while something is still typed in the field. The name of a group counts as chosen; null for anything else: to lose
    it silently is as bad as to make a group of half a word. */
export function withTyped(groups: PeopleGroup[], chosen: string[], typed: string): string[] | null {
  const name = tidy(typed)
  if (!name || chosen.some((c) => same(c, name))) return chosen
  const known = groups.find((g) => same(g.name, name))
  return known ? [...chosen, known.name] : null
}

export const persons = (n: number) =>
  tr(`${count(n)} ${plural(n, "person", "people")}`, `${count(n)} ${plural(n, "людина", "людини", "людей")}`)

export function mergeQuestion(from: PeopleGroup, into: PeopleGroup, people: Person[]): Question {
  const all = people.filter((p) => p.groups.includes(from.name)), there = all.filter((p) => p.groups.includes(into.name)).length, n = all.length - there
  const move = !n ? tr(`Everybody in the group "${from.name}" is in the group "${into.name}" already.`, `Усі з групи "${from.name}" вже є в групі "${into.name}".`)
    : there ? tr(`${persons(n)} will move from the group "${from.name}" to the group "${into.name}", ${count(there)} more ${plural(there, "is", "are")} there already.`,
      `У групу "${into.name}" ${plural(n, "перейде", "перейдуть", "перейдуть")} ${persons(n)} з групи "${from.name}", ще ${count(there)} уже там.`)
      : tr(`${persons(n)} will move from the group "${from.name}" to the group "${into.name}".`,
        `У групу "${into.name}" ${plural(n, "перейде", "перейдуть", "перейдуть")} ${persons(n)} з групи "${from.name}".`)
  return {
    title: tr("Merge the groups of people?", "Обʼєднати групи людей?"), yes: tr("Merge", "Обʼєднати"),
    text: all.length ? move + tr(` The group "${from.name}" will be gone.`, ` Групи "${from.name}" більше не буде.`)
      : tr(`There is nobody in the group "${from.name}". The group will be gone.`, `У групі "${from.name}" нікого немає. Її більше не буде.`),
  }
}

export const deleteQuestion = (g: PeopleGroup): Question => ({
  title: tr("Delete the group of people?", "Видалити групу людей?"), yes: tr("Delete", "Видалити"),
  text: g.count ? tr(`The group "${g.name}" will be gone. Its people (${count(g.count)}) stay in the directory.`,
    `Групи "${g.name}" більше не буде. Її люди (${count(g.count)}) лишаться в довіднику.`)
    : tr(`The group "${g.name}" will be gone. There is nobody in it.`, `Групи "${g.name}" більше не буде. У ній нікого немає.`),
})
