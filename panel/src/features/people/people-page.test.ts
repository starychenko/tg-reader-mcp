// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { beforeEach, expect, it, vi } from "vitest"
import type { AccountsState } from "@/features/accounts/use-accounts"
import type { PeopleGroup, Person } from "@/lib/api"
import type { GroupFilter } from "./group-filter"
import type { PeopleView } from "./people"
import { PeoplePage } from "./people-page"
import type { PersonItemProps } from "./person-parts"

const seen = vi.hoisted(() => ({
  items: [] as PersonItemProps[], state: [] as unknown[], at: 0, focused: [] as string[],
  views: {} as { onChange: (view: PeopleView) => void }, filter: undefined as Parameters<typeof GroupFilter>[0] | undefined, search: {} as { onChange: (query: string) => void; onClear: () => void }, button: {} as { onClick: () => void },
}))
// The state lives outside, as in use-draft.test.ts: every look at the page is a new drawing.
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => {
    const i = seen.at++
    if (!(i in seen.state)) seen.state[i] = first
    return [seen.state[i], (next: unknown) => { seen.state[i] = typeof next === "function" ? (next as (now: unknown) => unknown)(seen.state[i]) : next }]
  },
}))
vi.mock("./people-list", () => ({ PeopleList: ({ items }: { items: PersonItemProps[] }) => { seen.items = items; return null } }))
vi.mock("@/components/page", () => ({ Page: ({ children }: { children: ReactNode }) => children }))
vi.mock("@/components/view-switch", async (original) => {
  const { ViewSwitch } = await original<typeof import("@/components/view-switch")>()
  return { ViewSwitch: (props: Parameters<typeof ViewSwitch<PeopleView>>[0]) => { seen.views = props; return ViewSwitch(props) } }
})
vi.mock("./group-filter", () => ({ GroupFilter: (props: typeof seen.filter) => { seen.filter = props; return null } }))
vi.mock("@/components/search-input", () => ({ SearchInput: (props: typeof seen.search) => { seen.search = props; return null } }))
vi.mock("@/components/ui/button", () => ({ Button: (props: typeof seen.button & { children: ReactNode }) => { seen.button = props; return props.children } }))
vi.mock(import("@/lib/keep-focus"), async (original) => ({
  ...await original(), inRow: (_, row, part) => ({ focus: () => { seen.focused.push(`${part} of row ${row}`) } }) as HTMLElement,
}))

beforeEach(() => { seen.state = []; seen.focused = [] })

/** The page with that many people in the directory, each second one in the group: the rows it draws and its words. */
function drawn(n: number, groups: PeopleGroup[] = [], more: Partial<Person>[] = []) {
  const client = new QueryClient()
  const people = Array.from({ length: n }, (_, i) => ({ id: i + 1, name: `Людина ${i + 1}`, team: true, n: n - i, groups: groups[0] && i % 2 ? [groups[0].name] : [] }))
  client.setQueryData(["people", "1"], { people: [...people, ...more], groups })
  Object.assign(seen, { at: 0, items: [], filter: undefined })
  const page = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(PeoplePage, {
    accounts: { current: "1" } as AccountsState, onConnect: vi.fn(),
  })))
  return { names: seen.items.map((x) => x.person.name), more: /Показати ще[^<]*/.exec(page)?.[0], page }
}

it("draws the first hundred people alone and says how many are left, counting all of them on the tab", () => {
  const { names, more, page } = drawn(250)
  expect([names.length, names[0], names[99]]).toEqual([100, "Людина 1", "Людина 100"])
  expect(more).toBe("Показати ще (150)")
  expect(page).toContain("250")
  expect([drawn(100).names.length, drawn(100).more]).toEqual([100, undefined])
})

it("adds more people on request, and begins from the first hundred in another view or search", () => {
  const rows = () => drawn(450).names.length
  const more = () => { rows(); seen.button.onClick(); return rows() }
  expect([more(), seen.focused]).toEqual([300, ["button of row 100"]])   // the keyboard goes on from the first of the new ones
  seen.views.onChange("team")
  expect([rows(), more()]).toEqual([100, 300])
  seen.search.onChange("людина")
  expect([rows(), more()]).toEqual([100, 300])
  seen.search.onClear()
  expect(rows()).toBe(100)
})

it("shows the people of one group, counts them once on the tabs, and begins from the first hundred", () => {
  const stock = { id: 7, name: "Склад", count: 225 }, empty = { id: 8, name: "Порожня", count: 0 }
  expect([drawn(450).page.includes("450"), seen.filter]).toEqual([true, undefined])   // no groups: nothing to choose from
  const now = (groups = [stock, empty]) => drawn(450, groups)
  now(); seen.button.onClick()
  expect([now().names.length, seen.filter!.value, seen.filter!.all, seen.filter!.counts.get("Склад")]).toEqual([300, null, 450, 225])
  seen.filter!.onChange(7)
  expect([now().names.length, now().names[0], now().more]).toEqual([100, "Людина 2", "Показати ще (125)"])
  expect(now().page).toContain("225")
  expect([seen.filter!.value, seen.filter!.all]).toEqual([7, 450])
  expect(now([{ ...stock, name: "Склади" }]).names[0]).toBe("Людина 2")   // the same group under a new name
  expect(now([empty]).names[0]).toBe("Людина 1")   // deleted: nothing is hidden for a reason nobody sees
  seen.filter!.onChange(8)
  expect(now().page).toContain("У цій групі нікого немає")
})

it("keeps the filter by a group away from those who are not in the directory", () => {
  const stock = { id: 7, name: "Склад", count: 1 }, stranger = { id: null, person_id: "9", name: "Гість", n: 3, groups: [] }
  drawn(2, [stock], [stranger])
  seen.filter!.onChange(7)
  seen.views.onChange("fresh")
  expect([drawn(2, [stock], [stranger]).names, seen.filter]).toEqual([["Гість"], undefined])
  seen.views.onChange("all")
  expect([drawn(2, [stock], [stranger]).names, seen.filter!.value]).toEqual([["Людина 2"], 7])
})
