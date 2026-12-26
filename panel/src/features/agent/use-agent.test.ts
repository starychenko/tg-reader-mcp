// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { environmentManager, QueryClient, QueryObserver, type QueryObserverOptions } from "@tanstack/react-query"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import type { AgentRequest } from "@/lib/api"
import { useAgent, useWaiting } from "./use-agent"

vi.mock("@/hooks/use-answer", () => ({ useAnswer: (options: unknown) => options }))
vi.mock(import("@tanstack/react-query"), async (original) => ({ ...await original(), useQuery: ((options: unknown) => ({ data: options })) as never }))

let asked: string[], requests: Partial<AgentRequest>[], client: QueryClient, stops: (() => void)[]
beforeEach(() => {
  vi.useFakeTimers(); environmentManager.setIsServer(() => false)   // on a server nothing is asked again
  asked = []; requests = []; stops = []; client = new QueryClient()
  vi.stubGlobal("fetch", async (url: string) => { asked.push(url); return Response.json({ requests, journal: [] }) })
})
afterEach(() => { for (const stop of stops) stop(); vi.useRealTimers(); vi.unstubAllGlobals(); environmentManager.setIsServer(() => true) })

const watch = (options: unknown) => {
  const observer = new QueryObserver(client, options as QueryObserverOptions)
  stops.push(observer.subscribe(() => {}))
  return observer
}
const during = async (sec: number) => { const n = asked.length; await vi.advanceTimersByTimeAsync(sec * 1000); return asked.length - n }
const useBadge = () => watch(useWaiting("1"))
const usePage = () => watch(useAgent("1"))

it("counts for the menu twice a minute what waits for the owner", async () => {
  requests = [{ status: "waiting", late: false }, { status: "waiting", late: true }, { status: "done" }]
  const observer = useBadge()
  await vi.advanceTimersByTimeAsync(0)
  expect([asked, observer.getCurrentResult().data]).toEqual([["/api/agent?account=1"], 1])
  expect(await during(60)).toBe(2)
})

it("asks each 10 s on the page, and each 2.5 s until what is confirmed is done", async () => {
  useBadge(); usePage()   // two that look at one answer do not ask twice
  await vi.advanceTimersByTimeAsync(0)
  expect(asked).toHaveLength(1)
  expect(await during(60)).toBe(6)
  requests = [{ status: "approved", decided_at: new Date().toISOString() }]
  await client.invalidateQueries()
  expect(await during(10)).toBe(4)
  requests = [{ status: "done", decided_at: new Date().toISOString() }]
  await client.invalidateQueries()
  expect(await during(60)).toBe(6)
})
