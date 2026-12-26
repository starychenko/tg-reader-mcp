// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { toast } from "sonner"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import type { Setting, Settings, SettingValue } from "@/lib/api"
import { withValues } from "./draft"
import { useDraft } from "./use-draft"

vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }))
const page = vi.hoisted(() => ({ current: true }))
vi.mock("@/hooks/use-shown", () => ({ useShown: () => page }))

// There is no page here to draw again after a change: the state lives outside, and every look at the hook is a new drawing.
const state = vi.hoisted(() => ({ values: [] as unknown[], at: 0, changed: false }))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => {
    const i = state.at++
    if (!(i in state.values)) state.values[i] = first
    return [state.values[i], (next: unknown) => {
      state.values[i] = typeof next === "function" ? (next as (now: unknown) => unknown)(state.values[i]) : next
      state.changed = true
    }]
  },
}))

const number = (key: string, value: number): Setting => ({ key, kind: "int", value, min: 1, max: 365, label: "", help: "", unit: "" })
const more = { label: "", help: "", unit: "", min: 0, max: 0 }
const settings: Settings = {
  groups: [{ id: "a", title: "", shared: true, items: [
    number("poll", 60), number("days", 90), { key: "round", kind: "bool", value: false, ...more },
    { key: "model", kind: "choice", value: "a", options: { a: "А", b: "Б" }, ...more }, { key: "work", kind: "folders", value: ["Робота", "Склад"], ...more },
  ] }, { id: "writes", title: "", shared: false, items: [{ key: "writes", kind: "level", value: "send", ...more }] }],
  folders: [], used: {}, keys: [],
}
let client: QueryClient, sent: unknown[], answer: (status?: number, data?: object) => void, lose: () => void

beforeEach(() => {
  state.values = []; sent = []; page.current = true
  client = new QueryClient()
  client.setQueryData(["settings", "1"], settings)
  vi.stubGlobal("fetch", (_url: string, { body }: RequestInit) => {
    sent.push(JSON.parse(String(body)))
    return new Promise((resolve, reject) => {
      answer = (status = 200, data = { ok: true }) => resolve(Response.json(data, { status }))
      lose = () => reject(new TypeError("Failed to fetch"))
    })
  })
  vi.stubGlobal("requestAnimationFrame", vi.fn())
})
afterEach(() => { vi.unstubAllGlobals() })

function now() {
  let draft: ReturnType<typeof useDraft> | undefined
  const Probe = () => { draft = useDraft("1", client.getQueryData<Settings>(["settings", "1"]), vi.fn()); return null }
  do {   // React too draws again at once after a change made while drawing
    Object.assign(state, { at: 0, changed: false })
    renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(Probe)))
  } while (state.changed)
  return draft!
}
const type = (key: string, ...texts: string[]) => { for (const text of texts) now().change(key, text); now().leave() }
const answered = async (...how: Parameters<typeof answer>) => { answer(...how); await vi.waitFor(() => expect(now().saving).toBe(false)) }
const load = (values: Record<string, SettingValue>) => {
  now()   // what was changed is drawn before the next answer comes
  client.setQueryData<Settings>(["settings", "1"], (s) => withValues(s!, values))
}
const lost = async () => { lose(); await vi.waitFor(() => expect(now().saving).toBe(false)) }
const saved = () => answered(), refused = () => answered(500, { error: "не зараз" }), asks = () => answered(409, { error: "зникне 5 повідомлень", sure: true })

it("lets a field typed in and put back while another is being saved follow the server again", async () => {
  type("poll", "61"); now().save()
  type("days", "99", "90")
  await saved()
  load({ days: 45 })   // changed on another device
  expect(now().changes).toEqual({ values: {}, errors: {}, n: 0 })
  type("poll", "62"); now().save()
  expect(sent.map((x) => (x as { values: unknown }).values)).toEqual([{ poll: 61 }, { poll: 62 }])
})

it("keeps as a change a value changed or put back while it is being saved itself", async () => {
  type("poll", "61"); type("days", "30"); now().change("round", true); now().change("model", "b"); now().save()
  type("poll", "60"); type("days", "31"); now().change("round", false)
  await saved()
  expect(now().draft).toEqual({ poll: "60", days: "31", round: false })
  expect(now().changes.values).toEqual({ poll: 60, days: 31, round: false })
})

it("lets what is chosen and put back at once follow the server again", () => {
  now().change("round", true); now().change("model", "b"); now().change("work", ["Склад"])
  expect(now().changes.n).toBe(3)
  now().change("round", false); now().change("model", "a"); now().change("work", ["Робота", "Склад"])
  load({ round: true, model: "b", work: [] })   // changed on another device
  expect([now().changes.n, now().draft]).toEqual([0, {}])
})

it("leaves a text that means the saved value as it is typed until the field is left", () => {
  now().change("days", "090")
  expect(now().draft).toEqual({ days: "090" })
  now().leave()
  expect(now().draft).toEqual({})
})

it("forgets a value put back while it was being saved once the server refuses", async () => {
  type("poll", "61"); now().change("round", true); now().change("model", "b"); now().save()
  type("poll", "60"); now().change("round", false)
  await refused()
  expect(now().draft).toEqual({ model: "b" })
  load({ poll: 45, round: true })   // changed on another device
  expect(now().changes.values).toEqual({ model: "b" })
})

it("leaves a refused text as it is typed until the field is left", async () => {
  type("days", "91"); now().save()
  now().change("days", "090")
  await refused()
  expect(now().draft).toEqual({ days: "090" })
  now().leave()
  expect(now().draft).toEqual({})
})

it("waits for the answer of the owner to know what a value put back means", async () => {
  const ask = async () => {
    state.values = []
    type("days", "30"); type("poll", "61"); now().change("round", true); now().save()
    now().change("poll", "60"); now().change("round", false)
    await asks()
    now().leave()   // the window takes the focus
    expect(now().refused?.open).toBe(true)
    return now()
  }
  ;(await ask()).disagree()
  expect(now().draft).toEqual({ days: "30" })
  const yes = await ask()
  yes.agree(true); yes.disagree()   // the window closes after a yes too
  await saved()
  expect([now().draft, now().refused?.open]).toEqual([{ poll: "60", round: false }, false])
  now().change("round", true)
  expect(now().changes.values).toEqual({ poll: 60 })
})

it("asks about the messages the agent has scheduled, and forgets the settings that were saved before the question", async () => {
  now().change("round", true); now().change("writes", "off"); now().save()
  answer()
  await vi.waitFor(() => expect(sent).toHaveLength(2))
  await answered(409, { error: "відкладено агентом і ще не надіслано: 3", scheduled: 3 })
  expect(now().refused).toMatchObject({ open: true, question: { title: "Заборонити агенту повідомлення?", tick: "Скасувати ці повідомлення" } })
  expect(now().refused!.question.text).toMatch(/^Агенти відклали повідомлення, ще не надіслано: 3\. /)
  now().disagree()
  load({ round: true })   // the server had saved it
  expect(now().draft).toEqual({ writes: "off" })
  now().save()
  await answered(409, { error: "", scheduled: 3 })
  now().agree(false); now().disagree()
  await saved()
  expect([sent.at(-1), now().changes.n]).toEqual([{ level: "off", cancel: false }, 0])
})

it("learns from the next load, not from a lost answer, what a value put back means", async () => {
  for (const last of ["during the request", "after the failure"]) {
    const save = async () => {
      state.values = []; load({ poll: 60, round: false })
      type("poll", "61"); now().change("round", true); now().save()
      if (last === "after the failure") await lost()
      type("poll", "60"); now().change("round", false)
      if (last === "during the request") await lost()
    }
    await save()
    load({ poll: 61, round: true })   // the server had saved it
    expect(now().changes.values, last).toEqual({ poll: 60, round: false })
    now().change("round", true)
    expect(now().draft, last).toEqual({ poll: "60" })
    await save()
    load({})   // the request had not reached it
    expect(now().draft, last).toEqual({})
  }
})

it("still waits for the load after a lost answer when something else is saved meanwhile", async () => {
  for (const [how, next] of Object.entries({ saved, refused, lost })) {
    const save = async () => {
      state.values = []; load({ days: 90, round: false })
      now().change("round", true); now().save(); await lost()
      now().change("round", false)
      type("days", "91"); now().save(); await next()
    }
    const days = how === "saved" ? {} : { days: 91 }
    await save()
    load({ round: true })   // the server had saved the first
    expect(now().changes.values, how).toEqual({ ...days, round: false })
    await save()
    load({})   // the first had not reached it
    expect(now().draft, how).not.toHaveProperty("round")
    load({ round: true })   // changed on another device
    expect(now().changes.values, how).toEqual(days)
  }
})

it("does not take the refusal of a second try for the answer to the lost first one", async () => {
  for (const no of [refused, async () => { await asks(); now().disagree() }]) {
    state.values = []; load({ round: false })
    now().change("round", true); now().save(); await lost()
    now().save(); now().change("round", false); await no()
    load({ round: true })   // the server had saved the first
    expect(now().changes.values).toEqual({ round: false })
  }
})

it("knows after a lost answer that a value put back may not be what the server has", async () => {
  const back = { "by hand": () => { now().change("round", false); type("days", "90") }, "all at once": () => now().undo() }
  for (const [how, putBack] of Object.entries(back)) {
    const save = async () => {
      state.values = []; load({ round: false })
      now().change("round", true); now().save(); await lost()
      type("days", "91"); putBack()
    }
    await save()
    expect([now().changes.n, now().unsure], how).toEqual([0, true])
    load({})   // the request had not reached it
    expect([now().draft, now().unsure], how).toEqual([{}, false])
    await save()
    load({ round: true })   // the server had saved it
    expect([now().changes.values, now().unsure], how).toEqual([{ round: false }, false])
  }
})

it("knows what is saved as soon as a second try is answered, and calls it saving until then", async () => {
  now().change("round", true); now().save(); await lost()
  expect([now().saving, now().unsure, now().changes.n]).toEqual([false, true, 1])
  now().save()
  expect([now().saving, now().unsure, now().lost]).toEqual([true, false, false])
  await saved()
  expect([now().unsure, now().draft]).toEqual([false, {}])
})

it("does not call the settings unsaved when the page was left before the answer got lost, and asks what is saved", async () => {
  const said = () => vi.mocked(toast.error).mock.lastCall![0]
  type("days", "60")
  now().save()
  page.current = false
  await answered(400, { error: "не можна" })
  expect(said()).toBe("Налаштування: не збережено, не можна")
  now().save()
  await lost()
  expect(said()).toMatch("Налаштування: невідомо, чи збережено (")
  expect(client.getQueryState(["settings", "1"])!.isInvalidated).toBe(true)
})
