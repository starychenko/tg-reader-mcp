// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement, isValidElement, type ReactElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { beforeEach, expect, it, vi } from "vitest"
import { Input } from "@/components/ui/input"
import type { PeopleGroup } from "@/lib/api"
import { GroupPicker } from "./group-picker"

// As in saving-forms.test.ts: the state lives outside, and every look at the field is a new drawing.
const state = vi.hoisted(() => ({ values: [] as unknown[], at: 0 }))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => {
    const i = state.at++
    if (!(i in state.values)) state.values[i] = first
    return [state.values[i], (next: unknown) => { state.values[i] = next }]
  },
}))
vi.mock(import("react-dom"), async (original) => ({ ...await original(), flushSync: ((f: () => void) => f()) as never }))

const groups: PeopleGroup[] = ["Apple", "Apple Львів", "Логістика", "Склад"].map((name, i) => ({ id: i + 1, name, count: 4 - i }))
const field = { chosen: [] as string[], typed: "" }
beforeEach(() => {
  state.values = []
  Object.assign(field, { chosen: [], typed: "" })
  vi.stubGlobal("matchMedia", () => ({ matches: false }))
  vi.stubGlobal("document", { getElementById: () => null })
})

type Props = Record<string, unknown> & { children?: ReactNode }
function* all(node: ReactNode): Generator<ReactElement<Props>> {
  if (Array.isArray(node)) for (const n of node as ReactNode[]) yield* all(n)
  else if (isValidElement<Props>(node)) { yield node; yield* all(node.props.children) }
}
const textOf = (node: ReactNode): string => Array.isArray(node) ? node.map(textOf).join("") : isValidElement<Props>(node) ? textOf(node.props.children) : typeof node === "string" ? node : ""

function draw(list = groups) {
  let tree: ReactNode
  const Probe = () => {
    tree = GroupPicker({
      groups: list, ...field, input: { current: null }, error: undefined,
      onChange: (chosen) => { field.chosen = chosen }, onTyped: (typed) => { field.typed = typed },
    })
    return tree
  }
  state.at = 0
  const html = renderToStaticMarkup(createElement(Probe)), parts = [...all(tree)], input = parts.find((p) => p.type === Input)!.props
  const options = parts.filter((p) => p.props.role === "option"), id = input["aria-activedescendant"]
  return {
    html, options: options.map((o) => textOf(o.props.children)), marked: options.findIndex((o) => o.props.id === id),
    buttons: parts.filter((p) => typeof p.props.onClick === "function" && p.props.role !== "option"),
    choose: (i: number) => (options[i]!.props.onClick as () => void)(),
    type: (value: string) => { (input.onChange as (e: object) => void)({ target: { value } }) },
    /** True: the key is taken, the form does not get it. */
    press: (key: string) => { const e = { key, preventDefault: vi.fn(), nativeEvent: {} }; (input.onKeyDown as (e: object) => void)(e); return e.preventDefault.mock.calls.length > 0 },
  }
}

it("chooses several groups by the keyboard: a typed name with Enter, the others by the arrows", () => {
  draw().type("склад")
  expect([draw().options, draw().marked]).toEqual([["Склад"], 0])
  expect(draw().press("Enter")).toBe(true)
  expect(field).toEqual({ chosen: ["Склад"], typed: "" })
  expect([draw().options, draw().marked]).toEqual([["Apple", "Apple Львів", "Логістика"], -1])
  draw().press("ArrowDown"); draw().press("ArrowDown")
  expect(draw().marked).toBe(1)
  draw().press("Enter")
  expect(field.chosen).toEqual(["Склад", "Apple Львів"])
  expect(draw().marked).toBe(-1)
  draw().press("ArrowUp")
  expect(draw().marked).toBe(1)   // from the end
})

it("leaves Enter in the empty field to the form", () => {
  expect(draw().press("Enter")).toBe(false)
  expect(field.chosen).toEqual([])
})

it("creates a group right there, and takes the existing one for its name in another case", () => {
  draw().type("  Нова   пошта ")
  expect(draw().options).toEqual(['Створити групу "Нова пошта"'])
  draw().choose(0)
  draw().type("APPLE")
  expect(draw().options).toEqual(["Apple", "Apple Львів"])
  draw().press("Enter")
  expect(field.chosen).toEqual(["Нова пошта", "Apple"])
  draw().type("apple")
  expect(draw().marked).toBe(-1)   // Enter would take the other one for a name that is chosen already
  expect(draw().html).toContain("вже вибрано")
  draw().press("Enter")
  expect(field).toEqual({ chosen: ["Нова пошта", "Apple"], typed: "" })
})

it("removes a chosen group with one click", () => {
  field.chosen = ["Apple", "Склад"]
  const chosen = draw().buttons.find((b) => b.props["aria-label"] === "Прибрати групу Apple")!
  ;(chosen.props.onClick as (e: object) => void)({})
  expect(field.chosen).toEqual(["Склад"])
  expect(draw().options).toContain("Apple")
})

it("shows a few of many groups, the rest on request", () => {
  const many = Array.from({ length: 30 }, (_, i) => ({ id: i + 1, name: `Група ${i + 1}`, count: 30 - i }))
  expect(draw(many).options).toHaveLength(8)
  const more = draw(many).buttons.find((b) => textOf(b.props.children).startsWith("Показати ще"))!
  ;(more.props.onClick as () => void)()
  expect([draw(many).options.length, draw(many).html.includes("Показати ще")]).toEqual([30, false])
})

it("says that there can be no more groups in place of offering them", () => {
  field.chosen = Array.from({ length: 20 }, (_, i) => `Група ${i + 1}`)
  expect(draw().options).toEqual([])
  expect(draw().html).toContain("Це вже 20 груп")
})
