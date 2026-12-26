// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { toast } from "sonner"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import type { ConfirmDialog } from "@/components/confirm-dialog"
import { api, ApiError, type PeopleGroup, type Person } from "@/lib/api"
import { GroupForm } from "./group-form"
import type { GroupRowProps } from "./group-row"
import { GroupsDialog } from "./groups-dialog"

const seen = vi.hoisted(() => ({ state: [] as unknown[], at: 0, rows: [] as GroupRowProps[], asked: {} as Parameters<typeof ConfirmDialog>[0] }))
// As in saving-forms.test.ts: the state lives outside, and every look at the window is a new drawing.
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => {
    const i = seen.at++
    if (!(i in seen.state)) seen.state[i] = first
    return [seen.state[i], (next: unknown) => { seen.state[i] = typeof next === "function" ? (next as (now: unknown) => unknown)(seen.state[i]) : next }]
  },
}))
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
vi.mock("./group-row", () => ({ GroupRow: (props: GroupRowProps) => { seen.rows.push(props); return null } }))
vi.mock("./group-form", async (original) => ({ GroupForm: vi.fn((await original<typeof import("./group-form")>()).GroupForm) }))
vi.mock("@/components/confirm-dialog", () => ({ ConfirmDialog: (props: typeof seen.asked) => { seen.asked = props; return null } }))
vi.mock("@/components/ui/dialog", () => {
  const Part = ({ children }: { children?: ReactNode }) => children
  return { Dialog: Part, DialogContent: Part, DialogDescription: Part, DialogHeader: Part, DialogTitle: Part }
})

const GROUPS: PeopleGroup[] = [{ id: 1, name: "Apple", count: 2 }, { id: 2, name: "Склад", count: 1 }]
const PEOPLE = [{ id: 1, groups: ["Apple"] }, { id: 2, groups: ["Apple", "Склад"] }] as Person[]
const nothing = vi.fn()

function draw(groups = GROUPS) {
  Object.assign(seen, { at: 0, rows: [] })
  return renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(GroupsDialog, {
    account: "1", people: PEOPLE, groups, open: true, onClose: nothing, onCloseAutoFocus: nothing,
  })))
}

beforeEach(() => {
  seen.state = []
  vi.stubGlobal("document", { activeElement: null })
  vi.spyOn(api, "mergeGroup").mockResolvedValue({})
  vi.spyOn(api, "deleteGroup").mockResolvedValue({})
})
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); vi.mocked(toast.success).mockClear(); vi.mocked(toast.error).mockClear() })

it("merges only after a yes to a question that says how many people move", async () => {
  draw()
  seen.rows[0]!.onMerge(GROUPS[1]!)
  draw()
  expect([seen.asked.open, seen.asked.question!.text]).toEqual([true, 'У групу "Склад" перейде 1 людина з групи "Apple", ще 1 уже там. Групи "Apple" більше не буде.'])
  expect(api.mergeGroup).not.toHaveBeenCalled()
  seen.asked.onYes(true)
  expect(api.mergeGroup).toHaveBeenCalledExactlyOnceWith("1", 1, 2)
  draw()
  expect(seen.rows.map((r) => r.busy)).toEqual([true, false])
  await vi.waitFor(() => { draw(); expect(seen.rows[0]!.busy).toBe(false) })
  expect(toast.success).toHaveBeenCalledOnce()
})

it("deletes only after a yes, and tells what did not work", async () => {
  vi.mocked(api.deleteGroup).mockRejectedValue(new ApiError("такої групи вже немає", 404))
  draw()
  seen.rows[1]!.onDelete()
  draw()
  expect(seen.asked.question!.text).toBe('Групи "Склад" більше не буде. Її люди (1) лишаться в довіднику.')
  seen.asked.onClose()
  draw()
  expect([seen.asked.open, vi.mocked(api.deleteGroup).mock.calls]).toEqual([false, []])
  seen.rows[1]!.onDelete()
  draw()
  seen.asked.onYes(true)
  expect(api.deleteGroup).toHaveBeenCalledExactlyOnceWith("1", 2)
  await vi.waitFor(() => expect(toast.error).toHaveBeenCalledOnce())
  expect(vi.mocked(toast.error).mock.lastCall![0]).toBe("Не вийшло: такої групи вже немає")
})

it("opens one row at a time", () => {
  draw()
  seen.rows[0]!.onOpen("rename")
  draw()
  expect(seen.rows.map((r) => r.how)).toEqual(["rename", null])
  seen.rows[1]!.onOpen("merge")
  draw()
  expect(seen.rows.map((r) => r.how)).toEqual([null, "merge"])
  seen.rows[1]!.onOpen(null)
  draw()
  expect(seen.rows.map((r) => r.how)).toEqual([null, null])
})

it("says what groups are for while there are none, with the field of a new one beside", () => {
  const html = draw([])
  expect(html).toContain("Груп людей ще немає")
  expect(html).toContain("Створити")
  expect(draw()).not.toContain("Груп людей ще немає")
  expect(vi.mocked(GroupForm)).toHaveBeenCalled()
})
