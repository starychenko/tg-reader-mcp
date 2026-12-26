// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider, QueryObserver } from "@tanstack/react-query"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { toast } from "sonner"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import type { Account } from "@/lib/api"
import { closedWhileSaving, useSignIn } from "./use-sign-in"

vi.mock("sonner", () => ({ toast: { info: vi.fn() } }))

// The state lives outside, as in use-draft.test.ts: every look at the hook is a new drawing.
const state = vi.hoisted(() => ({ value: undefined as unknown }))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => {
    state.value ??= first
    return [state.value, (next: unknown) => { state.value = typeof next === "function" ? (next as (now: unknown) => unknown)(state.value) : next }]
  },
}))

beforeEach(() => { vi.useFakeTimers(); state.value = undefined })
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.clearAllMocks() })

it("looks a few times whether the account is accepted after the window was closed, and leaves the lists alone", async () => {
  const n: Record<string, number> = { status: 0, accounts: 0, chats: 0, people: 0 }, client = new QueryClient()
  const stops = Object.keys(n).map((key) => new QueryObserver(client, { queryKey: [key, "1"], queryFn: () => ++n[key]! }).subscribe(() => {}))
  await vi.advanceTimersByTimeAsync(0)
  closedWhileSaving(client, null)
  await vi.advanceTimersByTimeAsync(10_000)
  expect(n.accounts).toBeGreaterThanOrEqual(3)
  await vi.advanceTimersByTimeAsync(30_000)
  const { accounts, status, chats, people } = { ...n }
  expect([status, chats, people]).toEqual([accounts, 1, 1])
  await vi.advanceTimersByTimeAsync(10 * 60_000)   // the sign-in may have been refused: it does not ask for ever
  expect(n.accounts).toBe(accounts)
  for (const stop of stops) stop()
})

it("promises a new account in the list, and only its state for one that is there", () => {
  const said = (of: Account | null) => { closedWhileSaving(new QueryClient(), of); return vi.mocked(toast.info).mock.lastCall?.[0] }
  expect(said(null)).toBe("Якщо вхід уже завершився, акаунт зʼявиться у списку за хвилину")
  expect(said({ id: 1 } as Account)).toBe("Вхід ще приймається, стан акаунта оновиться за хвилину")
})

it("looks for the account by itself when the window is closed on a sign-in being saved, and only then", async () => {
  let asked = 0
  vi.stubGlobal("document", { activeElement: null })
  vi.stubGlobal("fetch", async (url: string) => Response.json(url === "/api/accounts" ? [] : { id: "x", state: "saving", qr: "", hint: "", error: "" }))
  const client = new QueryClient()
  const stop = new QueryObserver(client, { queryKey: ["accounts"], queryFn: () => { asked++; return [] } }).subscribe(() => {})
  const now = () => {
    let hook: ReturnType<typeof useSignIn> | undefined
    const Probe = () => { hook = useSignIn(); return null }
    renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(Probe)))
    return hook!
  }
  const askedAfterClosing = async (step: string) => {
    expect([now().isOpen, now().window?.signIn.get().step]).toEqual([true, step])
    now().close()
    expect(now().isOpen).toBe(false)
    asked = 0
    await vi.advanceTimersByTimeAsync(60_000)
    return asked
  }
  await vi.advanceTimersByTimeAsync(0)
  now().open(null)
  expect(await askedAfterClosing("intro")).toBe(0)
  expect(toast.info).not.toHaveBeenCalled()
  now().open(null)
  await now().window!.signIn.start()
  expect(await askedAfterClosing("saving")).toBeGreaterThanOrEqual(3)
  expect(toast.info).toHaveBeenCalledOnce()
  stop()
})
