// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Directory, Person, PersonChange } from "@/lib/api"
import { locale, tr } from "@/lib/lang"

export type PeopleView = "all" | "team" | "fresh"

export const PEOPLE_VIEWS: { id: PeopleView; name: string; test: (p: Person) => boolean; about: string }[] = [
  {
    id: "all", name: tr("Directory", "У довіднику"), test: (p) => p.id != null,
    about: tr("The agent sees a person's role and groups next to their messages. To correct them, press the pencil next to the person.",
      "Агент бачить роль і групи людини поруч з її повідомленнями. Щоб виправити, натисни олівець біля людини."),
  },
  { id: "team", name: tr("My team", "Моя команда"), test: (p) => p.team, about: tr("The people on your team.", "Люди з твоєї команди.") },
  {
    id: "fresh", name: tr("Not added", "Не підписані"), test: (p) => p.id == null,
    about: tr("They wrote in the saved chats in the last month, but the agent does not know who they are. Those who write most come first.",
      "Писали у збережених чатах за останній місяць, але агент не знає, хто це. Спершу ті, хто пише найбільше."),
  },
]

/** The same limits as on the server. */
export const LIMIT = { name: 80, role: 80, note: 300 }

/** The same person before and after getting into the directory, so that the row stays the row. */
export const keyOf = (p: Person) => p.person_id ?? `d${p.id}`

export function matchesPerson(p: Person, query: string) {
  const q = query.trim().toLowerCase().replace(/^@/, "")
  return !q || [p.name, p.username, p.role, p.note, ...p.groups].some((x) => (x ?? "").toLowerCase().includes(q))
}

/** Somebody who is not in the directory is in no group either: the filter is not for them. */
const inGroup = (p: Person, group?: string) => !group || p.id == null || p.groups.includes(group)

export function countPeople(people: Person[], query: string, group?: string) {
  const found = people.filter((p) => inGroup(p, group) && matchesPerson(p, query))
  return Object.fromEntries(PEOPLE_VIEWS.map((v) => [v.id, found.filter(v.test).length])) as Record<PeopleView, number>
}

export function peopleOf(people: Person[], view: PeopleView, query: string, group?: string) {
  const test = PEOPLE_VIEWS.find((v) => v.id === view)!.test
  return people.filter((p) => test(p) && inGroup(p, group) && matchesPerson(p, query)).sort((a, b) => b.n - a.n || a.name.localeCompare(b.name, locale))
}

/** How many of those in the view each group would leave there: a person of two groups is in both. */
export function countGroups(people: Person[], view: PeopleView, query: string) {
  const n = new Map<string, number>()
  for (const p of peopleOf(people, view, query)) for (const g of p.groups) n.set(g, (n.get(g) ?? 0) + 1)
  return n
}

export type PersonForm = Pick<Person, "name" | "role" | "groups" | "note" | "team" | "alert">

export const formOf = ({ name, role, groups, note, team, alert }: Person): PersonForm => ({ name, role, groups, note, team, alert })
/** With what the window was opened with: the server saves only what differs from it. */
export const changeOf = (p: Person, form: PersonForm): PersonChange => ({ id: p.id, person_id: p.person_id, ...form, was: formOf(p) })

const byName = (a: string, b: string) => a.localeCompare(b, locale)

/** The database sorts by the numbers of the letters: Ґ, Є, І and Ї would come after Я. */
export const inAlphabet = ({ people, groups }: Directory): Directory => ({
  people: people.map((p) => ({ ...p, groups: [...p.groups].sort(byName) })),
  groups: [...groups].sort((a, b) => byName(a.name, b.name)),
})
