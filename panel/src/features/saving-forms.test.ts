// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createElement, isValidElement, type ComponentProps, type ReactElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { toast } from "sonner"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { BusyButton } from "@/components/busy-button"
import { Button } from "@/components/ui/button"
import { FieldError } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { RenameDialog } from "@/features/accounts/rename-dialog"
import { DecisionDialog } from "@/features/decisions/decision-dialog"
import { GroupForm } from "@/features/people/group-form"
import { GroupPicker } from "@/features/people/group-picker"
import { PersonDialog } from "@/features/people/person-dialog"
import { KeyRow } from "@/features/settings/key-row"
import { api, ApiError, type Account, type Decision, type PeopleGroup, type Person } from "@/lib/api"

const page = vi.hoisted(() => ({ current: true }))
vi.mock("@/hooks/use-shown", () => ({ useShown: () => page }))
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

// As in use-draft.test.ts: the state lives outside, and every look at a form is a new drawing.
const state = vi.hoisted(() => ({ values: [] as unknown[], at: 0 }))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => {
    const i = state.at++
    if (!(i in state.values)) state.values[i] = typeof first === "function" ? (first as () => unknown)() : first
    return [state.values[i], (next: unknown) => { state.values[i] = typeof next === "function" ? (next as (now: unknown) => unknown)(state.values[i]) : next }]
  },
}))

let refuse: (e?: Error) => void
const answer = () => new Promise<never>((_, reject) => { refuse = (e = new Error("не зараз")) => reject(e) })
beforeEach(() => {
  page.current = true
  state.values = []
  vi.stubGlobal("document", { activeElement: { contains: () => false } })
  vi.spyOn(api, "savePerson").mockImplementation(answer)
  vi.spyOn(api, "renameAccount").mockImplementation(answer)
  vi.spyOn(api, "createGroup").mockImplementation(answer)
  vi.spyOn(api, "renameGroup").mockImplementation(answer)
  vi.spyOn(api, "saveDecision").mockImplementation(answer)
})
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

const window_ = { open: true, onClose: vi.fn(), onCloseAutoFocus: vi.fn() }
const GROUPS: PeopleGroup[] = [{ id: 1, name: "Apple", count: 5 }, { id: 2, name: "Склад", count: 2 }]
const group = { account: "1", open: true, groups: GROUPS, onMerge: vi.fn(), onClose: vi.fn() }
const DECISION: Decision = { id: 4, decided_on: "2026-12-24", topic: "Ціни", text: "Знижка 10%", who: "", status: "active", note: "", chat: null, link: null }
const FORMS: Record<string, () => ReactNode> = {
  person: () => PersonDialog({ ...window_, account: "1", person: { id: "7", name: "Олена", role: "", groups: ["Склад"], note: "", team: false, alert: false } as unknown as Person, groups: GROUPS, onSaved: vi.fn() }),
  group: () => GroupForm({ ...group, group: GROUPS[1] }),
  "new group": () => GroupForm(group),
  account: () => RenameDialog({ ...window_, account: { id: 1, title: "Робочий", label: "", name: "" } as Account }),
  key: () => KeyRow({ serviceKey: { name: "openai", title: "OpenAI", hint: null, status: null }, unsaved: false, onTyped: vi.fn(), onSave: answer, onDelete: vi.fn() }),
  decision: () => DecisionDialog({ ...window_, account: "1", decision: DECISION, onSaved: vi.fn() }),
}

type Props = Record<string, unknown> & { children?: ReactNode }
function* all(node: ReactNode): Generator<ReactElement<Props>> {
  if (Array.isArray(node)) for (const n of node as ReactNode[]) yield* all(n)
  else if (isValidElement<Props>(node)) { yield node; yield* all(node.props.children) }
}

/** The form as it is drawn now, with a field that has something in it. */
function draw(form: () => ReactNode) {
  let tree: ReactNode
  const Probe = () => { tree = form(); return null }
  state.at = 0
  renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(Probe)))
  const parts = [...all(tree)], button = parts.find((p) => p.props.type === "submit")!
  for (const p of parts) if (p.type === Input && p.props.ref) (p.props.ref as { current: unknown }).current = { value: "x", focus: vi.fn(), select: vi.fn() }
  return {
    /** what the browser gets for the button; Enter presses it too, and not prevented that sends the form */
    button: button.type === BusyButton ? BusyButton(button.props as unknown as ComponentProps<typeof BusyButton>).props : button.props,
    send: () => (parts.find((p) => p.type === "form")!.props.onSubmit as (e: object) => Promise<void>)({ preventDefault: vi.fn(), currentTarget: { contains: () => true } }),
    errors: parts.filter((p) => p.type === FieldError).length,
    parts,
  }
}

/** What an unchanged form would not send. */
const change = (name: string) => {
  if (name === "decision") (draw(FORMS.decision!).parts.find((p) => p.props.id === "decision-text")!.props.onChange as (e: object) => void)({ target: { value: " Знижка 15% " } })
}

it.each(Object.keys(FORMS))("keeps the keyboard on the button of a form being saved: %s", async (name) => {
  change(name)
  const form = FORMS[name]!, sent = draw(form).send(), { button } = draw(form), press = { preventDefault: vi.fn() }
  expect([button["aria-disabled"], button.disabled]).toEqual([true, undefined])   // a disabled one would lose the focus
  button.onClick(press)
  expect(press.preventDefault).toHaveBeenCalledOnce()   // once at a time
  refuse()
  await sent
  const after = draw(form)
  expect([after.button["aria-disabled"], after.errors]).toEqual([false, 1])
})

it.each(Object.entries({ person: "Олена", group: 'Група "Склад"', "new group": 'Група "x"', account: "Робочий", key: "Ключ OpenAI", decision: 'Домовленість "Ціни"' }))("tells a refusal from a lost answer when the form is gone: %s", async (name, what) => {
  page.current = false
  change(name)
  for (const [lost, said] of [[false, `${what}: не `], [true, `${what}: невідомо, чи `]] as const) {
    const sent = draw(FORMS[name]!).send()
    refuse(new ApiError("чому", 0, {}, lost))
    await sent
    expect(vi.mocked(toast.error).mock.lastCall![0]).toMatch(said)
  }
})

it("offers to merge a group whose new name belongs to another one, and only then", async () => {
  const offer = () => draw(FORMS.group!).parts.find((p) => p.type === Button && p.props.children === "Обʼєднати з нею")
  const fail = async (e: Error) => { const sent = draw(FORMS.group!).send(); refuse(e); await sent }
  await fail(new ApiError("задовга назва", 400))
  expect(offer()).toBeUndefined()
  await fail(new ApiError('група "Apple" вже є', 409, { id: 1 }))
  ;(offer()!.props.onClick as () => void)()
  expect(group.onMerge).toHaveBeenCalledExactlyOnceWith(GROUPS[0])
  ;(draw(FORMS.group!).parts.find((p) => p.type === Input)!.props.onChange as () => void)()
  expect(offer()).toBeUndefined()   // another name is being typed
})

it("tells that a group is gone also outside its form: the row goes away with it", async () => {
  const sent = draw(FORMS.group!).send()
  refuse(new ApiError("такої групи вже немає", 404))
  await sent
  expect(vi.mocked(toast.error).mock.lastCall![0]).toContain('Група "Склад"')
})

/** The field of the groups in the window of a person. */
const groupsOf = () => draw(FORMS.person!).parts.find((p) => p.type === GroupPicker)!.props as unknown as ComponentProps<typeof GroupPicker>

it("saves the chosen groups, and the typed name of a group without waiting for Enter", async () => {
  groupsOf().onChange(["Склад", "Нова"])
  groupsOf().onTyped("apple")
  void draw(FORMS.person!).send()
  expect(api.savePerson).toHaveBeenCalledExactlyOnceWith("1", expect.objectContaining({ groups: ["Склад", "Нова", "Apple"] }))
})

it("does not save a person while half a name stands in the field of the groups: nothing typed is lost or created silently", async () => {
  groupsOf().onTyped("App")
  await draw(FORMS.person!).send()
  expect(api.savePerson).not.toHaveBeenCalled()
  expect(groupsOf().error).toContain('Групи "App" ще немає')
  groupsOf().onTyped("")
  expect(groupsOf().error).toBeUndefined()
})

it("sends of a decision only what was changed, and nothing without a change or with an empty field", async () => {
  window_.onClose.mockClear()
  await draw(FORMS.decision!).send()
  expect([vi.mocked(api.saveDecision).mock.calls, window_.onClose.mock.calls.length]).toEqual([[], 1])
  change("decision")
  void draw(FORMS.decision!).send()
  expect(api.saveDecision).toHaveBeenCalledExactlyOnceWith("1", 4, { text: "Знижка 15%" })
  ;(draw(FORMS.decision!).parts.find((p) => p.props.id === "decision-topic")!.props.onChange as (e: object) => void)({ target: { value: " " } })
  await draw(FORMS.decision!).send()
  expect([vi.mocked(api.saveDecision).mock.calls.length, draw(FORMS.decision!).errors]).toEqual([1, 1])
})
