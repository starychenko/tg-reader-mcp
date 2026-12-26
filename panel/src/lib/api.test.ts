// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { afterEach, expect, it, vi } from "vitest"
import { api, ApiError } from "./api"
import { day, showTimesOf } from "./format"

afterEach(() => { vi.unstubAllGlobals() })

/** What the owner reads when the panel answers like this. */
async function told(fetch: (url: string, init?: RequestInit) => Promise<Response>, call: () => Promise<unknown> = api.accounts) {
  vi.stubGlobal("fetch", vi.fn(fetch))
  return call().then(() => "", (e) => (e instanceof ApiError ? e.message : `not an ApiError: ${e}`))
}
const answer = (status: number, body: string) => async () => new Response(body, { status })

it("tells a finished sign-in at the proxy from a lost network", async () => {
  // a redirect to another site: the CSP stops a fetch that follows it, one that does not gets an opaque answer without a body
  const elsewhere = async (_: string, init?: RequestInit) => {
    if (init?.redirect !== "manual") throw new TypeError("Failed to fetch")
    return Object.assign(Response.error(), { json: async () => { throw new SyntaxError("Unexpected end of JSON input") } })
  }
  expect(await told(elsewhere)).toBe("вхід завершився, онови сторінку")
  expect(await told(elsewhere, () => api.renameAccount(1, "x"))).toBe("вхід завершився, онови сторінку")
  expect(await told(answer(200, "<h1>Sign in</h1>"))).toBe("вхід завершився, онови сторінку")
  expect(await told(answer(401, "Unauthorized"))).toBe("вхід завершився, онови сторінку")
  expect(await told(async () => { throw new TypeError("Failed to fetch") })).toBe("сервер не відповідає, перевір інтернет")
})

it("tells an answer that broke off in the middle from a finished sign-in", async () => {
  // like Response of a browser: the headers came, the reading of the rest fails
  const broken = (status: number, e: unknown) => async () => ({ status, ok: status < 400, json: async () => { throw e } }) as unknown as Response
  expect(await told(broken(200, new TypeError("Failed to fetch")))).toBe("сервер не відповідає, перевір інтернет")
  expect(await told(broken(502, new TypeError("Failed to fetch")))).toBe("сервер зараз недоступний, спробуй за хвилину")
  // the error of Safari has the name of SyntaxError, but is not an instance of it
  expect(await told(broken(200, new DOMException("Unexpected token", "SyntaxError")))).toBe("вхід завершився, онови сторінку")
})

it("does not send the owner to sign in again while the panel restarts", async () => {
  expect(await told(answer(502, "Bad Gateway"))).toBe("сервер зараз недоступний, спробуй за хвилину")
  expect(await told(answer(504, "<html></html>"))).toBe("сервер зараз недоступний, спробуй за хвилину")
  expect(await told(answer(503, JSON.stringify({ error: "база не відповідає" })))).toBe("база не відповідає")
})

it("takes the time zone from the server with every answer", async () => {
  try {
    vi.stubGlobal("fetch", async () => new Response("{}", { headers: { "X-Time-Zone": "America/New_York" } }))
    await api.status("1")
    expect(day("2026-12-23T02:30:00Z")).toBe("22.12.2026")
  } finally {
    showTimesOf("Europe/Kyiv")
  }
})

it("names the group in the address, and what is to be done with it in the body", async () => {
  const sent = vi.fn<typeof fetch>(async () => Response.json({ ok: true }))
  vi.stubGlobal("fetch", sent)
  await api.createGroup("1", "Склад")
  await api.renameGroup("1", 7, "Склади")
  await api.mergeGroup("1", 7, 2)
  await api.deleteGroup("1", 7)
  expect(sent.mock.calls.map(([url, init]) => [url, init!.method, JSON.parse(String(init!.body))])).toEqual([
    ["/api/groups?account=1", "POST", { name: "Склад" }], ["/api/groups/7?account=1", "POST", { name: "Склади" }],
    ["/api/groups/7/merge?account=1", "POST", { into: 2 }], ["/api/groups/7/delete?account=1", "POST", {}],
  ])
})
