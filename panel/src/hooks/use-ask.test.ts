// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { toast } from "sonner"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { useAsk } from "./use-ask"

vi.mock("sonner", () => ({ toast: { error: vi.fn() } }))
const page = vi.hoisted(() => ({ current: true }))
vi.mock("@/hooks/use-shown", () => ({ useShown: () => page }))
// The state lives outside, as in use-draft.test.ts, and every look at the hook is a new drawing; `leave` is what runs when Activity hides the page.
const state = vi.hoisted(() => ({ values: [] as unknown[], at: 0, leave: [] as unknown[] }))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => { const i = state.at++; state.values[i] ??= first; return [state.values[i], (next: unknown) => { state.values[i] = next }] },
  useRef: (first: unknown) => (state.values[state.at++] ??= { current: first }),
  useEffect: (run: () => unknown) => { state.leave.push(run()) },
}))
const place = (name: string) => ({ isConnected: true, closest: () => null, focus: vi.fn(), name }) as unknown as HTMLElement
let at: HTMLElement

beforeEach(() => {
  Object.assign(state, { values: [], leave: [] }); page.current = true; at = place("button")
  vi.stubGlobal("document", { body: {}, get activeElement() { return at } })
})
afterEach(() => { vi.unstubAllGlobals(); vi.clearAllMocks() })

function now() {
  let it: ReturnType<typeof useAsk> | undefined
  state.at = 0
  renderToStaticMarkup(createElement(() => { it = useAsk(); return null }))
  return it!
}
const question = { title: "Сховати чат?", text: "Ще не надіслано: 3.", yes: "Сховати", tick: "Скасувати" }

it("waits for the answer, one for each question, and keeps the question while the window fades out", async () => {
  for (const [answer, want] of [[() => now().dialog.onYes(true), true], [() => now().dialog.onYes(undefined), undefined], [() => now().dialog.onClose(), null]] as const) {
    const said = now().ask(question)
    expect(now().dialog).toMatchObject({ open: true, question })
    answer(); now().dialog.onClose(); now().dialog.onYes(false)   // the window closes itself after a yes, and a double click is one
    expect(await said).toBe(want)
    expect(now().dialog).toMatchObject({ open: false, question })
  }
})

it("answers no when the page is left, and says that nothing is changed when it was left before the question", async () => {
  const said = now().ask(question)
  for (const f of state.leave) (f as undefined | (() => void))?.()
  expect([await said, now().dialog.open, vi.mocked(toast.error).mock.calls]).toEqual([null, false, []])
  page.current = false
  expect([await now().ask(question), now().dialog.open]).toEqual([null, false])
  expect(vi.mocked(toast.error).mock.calls[0]![0]).toBe("Нічого не змінено, питання лишилось без відповіді. Сховати чат? Ще не надіслано: 3.")
})

it("does not put a question in the place of another one, where a yes to that would be taken for it", async () => {
  const first = now().ask(question)
  expect(await now().ask({ ...question, title: "Закрити чат?" })).toBeNull()
  expect(vi.mocked(toast.error).mock.calls[0]![0]).toContain("Закрити чат?")
  expect(await now().ask({ ...question })).toBeNull()   // a double click: the same is being asked already, and nothing is wrong
  expect(toast.error).toHaveBeenCalledOnce()
  expect(now().dialog).toMatchObject({ open: true, question })
  now().dialog.onYes(true)
  expect(await first).toBe(true)
})

it("gives the keyboard back to what was pressed, or to the place named for when that is gone", async () => {
  const button = at, back = place("row"), closed = () => now().dialog.onCloseAutoFocus({ preventDefault: () => {} } as Event)
  const ask = async (instead?: () => HTMLElement) => { const said = now().ask(question, instead); now().dialog.onClose(); await said; closed() }
  await ask(() => back)
  expect([button, back].map((x) => vi.mocked(x.focus).mock.calls.length)).toEqual([1, 0])
  at = { ...place("gone"), isConnected: false }
  await ask(() => back)
  expect(vi.mocked(back.focus)).toHaveBeenCalledOnce()
})
