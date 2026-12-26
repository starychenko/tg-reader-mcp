// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import type { PeopleGroup } from "@/lib/api"
import { GroupRow, type GroupRowProps } from "./group-row"

const seen = vi.hoisted(() => ({ choose: (() => {}) as (id: string) => void, items: [] as unknown[] }))
vi.mock("@/components/ui/select", () => {
  const Part = ({ children }: { children?: ReactNode }) => children
  return {
    Select: ({ onValueChange, children }: { onValueChange: typeof seen.choose; children: ReactNode }) => { seen.choose = onValueChange; return children },
    SelectItem: ({ children }: { children: ReactNode }) => { seen.items.push(children); return children },
    SelectContent: Part, SelectTrigger: Part, SelectValue: () => null,
  }
})

const groups: PeopleGroup[] = [{ id: 1, name: "Apple", count: 1 }, { id: 2, name: "Склад", count: 0 }, { id: 3, name: "Garmin", count: 5 }]
const row = (more: Partial<GroupRowProps>) => renderToStaticMarkup(createElement(GroupRow, {
  account: "1", group: groups[0]!, groups, open: true, how: null, busy: false, onOpen: vi.fn(), onMerge: vi.fn(), onDelete: vi.fn(), ...more,
}))

it("says how many people a group has", () => {
  expect(groups.map((group) => />(\d+ люд[^<]*|нікого)</.exec(row({ group }))?.[1])).toEqual(["1 людина", "нікого", "5 людей"])
})

it("asks about a merge only after the key press that chose the group: the same Enter would answer the question", async () => {
  const onMerge = vi.fn()
  seen.items = []
  row({ how: "merge", onMerge })
  expect(seen.items).toEqual(["Склад", "Garmin"])   // not into itself
  seen.choose("3")
  expect(onMerge).not.toHaveBeenCalled()
  await new Promise((r) => setTimeout(r))
  expect(onMerge).toHaveBeenCalledExactlyOnceWith(groups[2])
})
