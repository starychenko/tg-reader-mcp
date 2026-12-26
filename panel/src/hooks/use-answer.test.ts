// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryObserver } from "@tanstack/react-query"
import { beforeEach, expect, it, vi } from "vitest"
import { useAnswer } from "./use-answer"

const seen = vi.hoisted(() => ({ query: {} as unknown, state: undefined as unknown }))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => { seen.state ??= first; return [seen.state, (next: unknown) => { seen.state = next }] },
}))
vi.mock(import("@tanstack/react-query"), async (original) => ({ ...await original(), useQuery: (() => seen.query) as never }))

beforeEach(() => { seen.state = undefined })

/** A query of the library itself; every look at it is a new drawing. */
function asked() {
  let settle: (answer: string | Error) => void
  const options = { queryKey: ["x"], queryFn: () => new Promise<string>((ok, no) => { settle = (a) => (typeof a === "string" ? ok(a) : no(a)) }) }
  const observer = new QueryObserver(new QueryClient({ defaultOptions: { queries: { retry: false, networkMode: "always" } } }), options)
  observer.subscribe(() => {})
  const now = () => {
    let answer: ReturnType<typeof useAnswer<string>> | undefined
    const Probe = () => { answer = useAnswer(options) }
    seen.query = observer.getCurrentResult()
    Probe()
    return [answer!.data, answer!.error?.message, answer!.isFetching]
  }
  return { now, again: () => { void observer.refetch() }, answer: async (a: string | Error) => { settle(a); await vi.waitFor(() => expect(observer.getCurrentResult().isFetching).toBe(false)) } }
}

it("keeps the error of the last answer while it is asked again", async () => {
  const { now, again, answer } = asked()
  expect(now()).toEqual([undefined, undefined, true])   // the first time there is none
  await answer(new Error("база не відповідає"))
  expect(now()).toEqual([undefined, "база не відповідає", false])
  again()
  expect(now()).toEqual([undefined, "база не відповідає", true])
  await answer(new Error("помилка 500"))
  expect(now()).toEqual([undefined, "помилка 500", false])
  again()
  now()
  await answer("дані")
  expect(now()).toEqual(["дані", undefined, false])
  again()
  expect(now()).toEqual(["дані", undefined, true])
})
