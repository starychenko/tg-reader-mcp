// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { environmentManager, QueryClient, QueryObserver, type QueryObserverOptions } from "@tanstack/react-query"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { useStatus } from "./use-status"

vi.mock("@/hooks/use-answer", () => ({ useAnswer: (options: unknown) => options }))

beforeEach(() => { vi.useFakeTimers(); environmentManager.setIsServer(() => false) })   // on a server nothing is asked again
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); environmentManager.setIsServer(() => true) })

it("asks again soon after a sign-in, until the collector has given its first sign of life", async () => {
  const ago = (min: number) => new Date(Date.now() - min * 60_000).toISOString()
  let heartbeat = ago(2 * 24 * 60), asked = 0
  vi.stubGlobal("fetch", async () => { asked++; return Response.json({ session: "ok", session_at: ago(0), heartbeat }) })
  const stop = new QueryObserver(new QueryClient(), useStatus("1") as unknown as QueryObserverOptions).subscribe(() => {})
  await vi.advanceTimersByTimeAsync(0)
  expect(asked).toBe(1)
  heartbeat = ago(0)
  await vi.advanceTimersByTimeAsync(10_000)
  expect(asked).toBe(2)
  await vi.advanceTimersByTimeAsync(50_000)   // it works: the page asks each minute by itself
  expect(asked).toBe(2)
  stop()
})
