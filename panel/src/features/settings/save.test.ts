// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { afterEach, expect, it, vi } from "vitest"
import { saveSettings } from "./save"

afterEach(() => { vi.unstubAllGlobals() })

/** A server that gives these answers in turn; returns what it was sent. */
function server(...answers: [status: number, body: string][]) {
  const sent: unknown[] = []
  vi.stubGlobal("fetch", async (url: string, { body }: RequestInit) => {
    sent.push([url, JSON.parse(String(body))])
    const [status, text] = answers.shift()!
    return new Response(text, { status })
  })
  return sent
}
const asks = JSON.stringify({ error: "це видалить частину збереженого: Файли", sure: true })

it("deletes stored data only after the yes, and what is sent then is the same", async () => {
  const sent = server([409, asks], [200, "{}"]), refusal = await saveSettings("2", { retention_days: 30 })
  expect(sent).toEqual([["/api/settings?account=2", { values: { retention_days: 30 }, sure: false }]])
  expect(refusal?.error).toBe("це видалить частину збереженого: Файли")
  expect(await refusal?.agree?.(true)).toBeNull()
  expect(sent[1]).toEqual(["/api/settings?account=2", { values: { retention_days: 30 }, sure: true }])
})

it("asks nothing when nothing is deleted, and names the reason of the server", async () => {
  server([200, "{}"], [400, '{"error":"текст має зберігатися не менше, ніж файли"}'], [409, '{"error":"онови сторінку"}'], [500, "null"])
  expect(await saveSettings("1", {})).toBeNull()
  for (const error of ["текст має зберігатися не менше, ніж файли", "онови сторінку", "помилка 500"])
    expect(await saveSettings("1", {})).toMatchObject({ error, agree: undefined })
})

it("tells a refusal of the server from an answer lost on the way", async () => {
  server([400, '{"error":"текст має зберігатися не менше, ніж файли"}'], [503, '{"error":"база зараз недоступна"}'], [502, "<h1>Bad Gateway</h1>"], [500, "null"])
  for (const answered of [true, true, false, false]) expect(await saveSettings("1", {})).toMatchObject({ answered })
  vi.stubGlobal("fetch", () => Promise.reject(new TypeError("Failed to fetch")))
  expect(await saveSettings("1", {})).toMatchObject({ answered: false })
})

it("saves what the agent may do in Telegram at an address of its own, beside the other settings", async () => {
  const sent = server([200, "{}"], [200, "{}"], [200, "{}"])
  expect(await saveSettings("2", { writes: "self" })).toBeNull()
  expect(await saveSettings("2", { round: true, writes: "send" })).toBeNull()
  expect(sent).toEqual([
    ["/api/writes?account=2", { level: "self" }], ["/api/settings?account=2", { values: { round: true }, sure: false }], ["/api/writes?account=2", { level: "send" }],
  ])
})

it("lowers what the agent may do only after the owner has said what to do with the messages it has scheduled", async () => {
  const ahead = JSON.stringify({ error: "відкладено агентом і ще не надіслано: 3", scheduled: 3 })
  const sent = server([200, "{}"], [409, ahead], [200, "{}"], [200, '{"ok":true,"cancelled":3}'], [409, ahead])
  const refusal = await saveSettings("2", { round: true, writes: "self" })
  expect(refusal).toMatchObject({ ahead: 3, answered: false })   // the others are saved
  expect(await refusal!.agree!(false)).toBeNull()
  expect(sent.map((x) => (x as [string, object])[1])).toEqual([
    { values: { round: true }, sure: false }, { level: "self" }, { values: { round: true }, sure: false }, { level: "self", cancel: false },
  ])
  expect(await saveSettings("2", { writes: "off" })).toMatchObject({ ahead: 3, answered: true })
})

it("does not call everything unsaved when only a part was refused", async () => {
  const refused = '{"error":"онови сторінку"}'
  server([200, "{}"], [400, refused], [400, refused], [400, refused])
  expect(await saveSettings("1", { round: true, writes: "send" })).toMatchObject({ answered: false })   // the next load tells which part
  expect(await saveSettings("1", { round: true, writes: "send" })).toMatchObject({ answered: true })
  expect(await saveSettings("1", { writes: "send" })).toMatchObject({ answered: true })
})

it("knows that nothing is saved when the proxy asks to sign in instead", async () => {
  server([200, "<h1>Sign in</h1>"], [401, "Unauthorized"])
  for (let i = 0; i < 2; i++) expect(await saveSettings("1", {})).toMatchObject({ error: "вхід завершився, онови сторінку", answered: true })
  // a redirect to its page on another site: an opaque answer without a body
  vi.stubGlobal("fetch", async () => Object.assign(Response.error(), { json: async () => { throw new SyntaxError("Unexpected end of JSON input") } }))
  expect(await saveSettings("1", {})).toMatchObject({ error: "вхід завершився, онови сторінку", answered: true })
  // the headers came, the rest was lost: what the server did is not known
  vi.stubGlobal("fetch", async () => ({ status: 200, ok: true, json: async () => { throw new TypeError("Failed to fetch") } }))
  expect(await saveSettings("1", {})).toMatchObject({ answered: false })
})
