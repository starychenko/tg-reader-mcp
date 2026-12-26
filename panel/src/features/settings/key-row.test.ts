// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement, isValidElement, type ReactElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { afterEach, expect, it, vi } from "vitest"
import { Input } from "@/components/ui/input"
import { KeyRow } from "./key-row"

vi.mock("sonner", () => ({ toast: { error: vi.fn() } }))
vi.mock("@/hooks/use-shown", () => ({ useShown: () => ({ current: true }) }))
afterEach(() => { vi.unstubAllGlobals() })

const rowOf = (unsaved: boolean) => renderToStaticMarkup(createElement(KeyRow, {
  serviceKey: { name: "openai", title: "OpenAI", hint: null, status: null }, unsaved, onTyped: vi.fn(), onSave: vi.fn(), onDelete: vi.fn(),
}))
const inputOf = (html: string) => /<input[^>]*>/.exec(html)?.[0] ?? ""

it("names a key that the general saving left in its input", () => {
  expect(rowOf(true)).toContain("Ключ ще не збережено")
  expect(inputOf(rowOf(true))).toContain('aria-describedby="k-openai-state k-openai-note"')
  expect(rowOf(false)).not.toContain("Ключ ще не збережено")
})

it("keeps the password managers of the browser away from a key", () => {
  expect(inputOf(rowOf(false))).toContain('autoComplete="one-time-code"')
  expect(inputOf(rowOf(false))).toContain('data-lpignore="true"')
})

type InputProps = { ref: { current: unknown }; onChange: (e: { target: { value: string } }) => void }
function find(node: ReactNode, type: unknown): ReactElement<InputProps> | undefined {
  if (Array.isArray(node)) return node.map((n: ReactNode) => find(n, type)).find(Boolean)
  if (!isValidElement<{ children?: ReactNode }>(node)) return undefined
  return node.type === type ? node as ReactElement<InputProps> : find(node.props.children, type)
}

/** Presses the button of a key that stands in the input; returns what the page was told of the input, by the answer and after it.
    `meanwhile`: what is typed there while the key is on its way. The focus is in the row, or `elsewhere` by the answer. */
async function saveOf(answer: () => Promise<unknown>, { meanwhile, elsewhere = false }: { meanwhile?: string; elsewhere?: boolean } = {}) {
  const told: boolean[] = [], field = { value: "sk-demo", focus: vi.fn(), select: vi.fn() }
  const row = { contains: () => !elsewhere }
  vi.stubGlobal("document", { activeElement: { contains: () => false } })
  let form: ReactElement<{ onSubmit: (e: object) => Promise<void> }> | undefined, before: boolean[] = []
  const Probe = () => (form = KeyRow({
    serviceKey: { name: "openai", title: "OpenAI", hint: null, status: null }, unsaved: false, onTyped: (on) => told.push(on), onDelete: vi.fn(),
    onSave: () => {
      before = [...told]
      if (meanwhile != null) { field.value = meanwhile; find(form, Input)!.props.onChange({ target: field }) }
      return answer()
    },
  }))
  renderToStaticMarkup(createElement(Probe))
  find(form, Input)!.props.ref.current = field
  await form!.props.onSubmit({ preventDefault: vi.fn(), currentTarget: row })
  return { before, after: told.at(-1), value: field.value, selected: field.select.mock.calls.length > 0 }
}
const accept = async () => {}, refuse = async () => { throw new Error("ключ закороткий") }

it("does not call a key unsaved while it is on its way, and does again when it is refused", async () => {
  expect(await saveOf(accept)).toMatchObject({ before: [false], after: false, value: "" })
  expect(await saveOf(refuse)).toMatchObject({ before: [false], after: true, value: "sk-demo" })
})

it("keeps another key typed in while the first one is being saved", async () => {
  expect(await saveOf(accept, { meanwhile: "sk-right" })).toMatchObject({ after: true, value: "sk-right" })
  expect(await saveOf(accept, { meanwhile: "" })).toMatchObject({ after: false, value: "" })
})

it("offers to replace a refused key only to who is still at it", async () => {
  expect((await saveOf(refuse)).selected).toBe(true)
  expect((await saveOf(refuse, { elsewhere: true })).selected).toBe(false)     // the cursor is in another field, words are being typed there
  expect((await saveOf(refuse, { meanwhile: "sk-right" })).selected).toBe(false)   // the next letter would replace the new key
})
