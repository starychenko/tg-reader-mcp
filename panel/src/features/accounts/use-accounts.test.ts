// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { environmentManager, QueryClient, QueryObserver, type QueryObserverOptions } from "@tanstack/react-query"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { useAccounts } from "./use-accounts"

const seen = vi.hoisted(() => ({ options: undefined as unknown }))
vi.mock("@/hooks/use-answer", () => ({ useAnswer: (options: unknown) => { seen.options = options; return {} } }))

beforeEach(() => { vi.useFakeTimers(); environmentManager.setIsServer(() => false) })   // on a server nothing is asked again
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); environmentManager.setIsServer(() => true) })

it("asks for the list again soon while any of the accounts starts, and not once all of them work", async () => {
  const ago = (min: number) => new Date(Date.now() - min * 60_000).toISOString()
  let heartbeat: string | null = null, asked = 0
  vi.stubGlobal("location", { search: "" })
  vi.stubGlobal("fetch", async () => {
    asked++
    return Response.json([{ id: 1, session: "ok", session_at: ago(600), heartbeat: ago(0) }, { id: 2, session: "ok", session_at: ago(0), heartbeat }])
  })
  renderToStaticMarkup(createElement(() => { useAccounts(); return null }))
  const stop = new QueryObserver(new QueryClient(), seen.options as QueryObserverOptions).subscribe(() => {})
  await vi.advanceTimersByTimeAsync(0)
  expect(asked).toBe(1)
  heartbeat = ago(0)
  await vi.advanceTimersByTimeAsync(10_000)
  expect(asked).toBe(2)
  await vi.advanceTimersByTimeAsync(50_000)
  expect(asked).toBe(2)
  stop()
})
