// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { ApiError, type Account, type SignInView } from "@/lib/api"
import { connectedText } from "./done"
import { SignIn } from "./sign-in"

const view = (state: SignInView["state"], v: Partial<SignInView> = {}): SignInView => ({ state, qr: "", hint: "", error: "", ...v })
const account = (id: number) => ({ id, title: `A${id}`, messages: 0 }) as Account
function later<T>() {
  let give!: (value: T) => void, fail!: (e: unknown) => void
  const promise = new Promise<T>((a, b) => { give = a; fail = b })
  return { promise, give, fail }
}

function setup(of: Account | null = null) {
  const api = {
    start: vi.fn(async () => ({ id: "L1", ...view("qr", { qr: "data:qr" }) })),
    state: vi.fn(async () => view("qr", { qr: "data:qr" })),
    answer: vi.fn(async () => view("code")),
    cancel: vi.fn(async () => ({})),
    cancelOnLeave: vi.fn(),
  }
  const accounts = vi.fn(async () => [account(1)]), open = vi.fn()
  return { api, accounts, open, s: new SignIn(of, { api, accounts, open, pollMs: 2000, retryMs: 10, openMs: 1800 }) }
}
const tick = (ms = 0) => vi.advanceTimersByTimeAsync(ms)

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { vi.useRealTimers() })

it("goes QR, password, saving, done and names the new account", async () => {
  const { api, accounts, s } = setup()
  expect(s.get().step).toBe("intro")
  await s.start()
  expect(s.get()).toMatchObject({ step: "qr", qr: "data:qr", canChoose: true })
  api.state.mockResolvedValue(view("password", { hint: "кіт" }))
  await tick(2000)
  expect(s.get()).toMatchObject({ step: "password", hint: "кіт", qr: "", canChoose: false })
  api.answer.mockResolvedValue(view("saving"))
  await s.answer("password", "таємниця")
  expect(JSON.stringify(s.get())).not.toContain("таємниця")
  expect(s.get().step).toBe("saving")
  api.state.mockResolvedValue(view("done"))
  accounts.mockResolvedValue([account(1), account(2)])
  await tick(2000)
  expect(s.get()).toMatchObject({ step: "done", outcome: { kind: "fresh", account: { id: 2 } } })
  s.close()
  await tick(10_000)
  expect(api.cancel).not.toHaveBeenCalled()
  expect(api.state).toHaveBeenCalledTimes(2)
})

it("counts account 1 of a new installation as new, but only when it is the one connected", async () => {
  const named = (id: number, name: string) => ({ ...account(id), name }) as Account
  for (const [before, after, outcome] of [
    [[named(1, "")], [named(1, "Імя")], { kind: "fresh", account: { id: 1 } }],
    [[named(1, ""), named(2, "Імя")], [named(1, ""), named(2, "Імя")], { kind: "known" }],
  ] as const) {
    const { api, accounts, s } = setup()
    accounts.mockResolvedValue([...before])
    await s.start()
    api.state.mockResolvedValue(view("done"))
    accounts.mockResolvedValue([...after])
    await tick(2000)
    expect(s.get()).toMatchObject({ step: "done", outcome })
  }
})

it("says what is saved: the chats of the chosen folders in an account listed before, nothing in a new one", async () => {
  const named = (id: number, name: string) => ({ ...account(id), name }) as Account
  const after = async (...list: Account[]) => {
    const { api, accounts, s } = setup()
    accounts.mockResolvedValue([named(1, "")])
    await s.start()
    api.state.mockResolvedValue(view("done"))
    accounts.mockResolvedValue(list)
    await tick(2000)
    const { outcome } = s.get()
    return outcome?.kind === "fresh" ? connectedText(outcome.account) : outcome?.kind
  }
  expect(await after(named(1, "Імя"))).toContain("Чати з папок")
  expect(await after(named(1, ""), named(2, "Імя"))).toContain("Поки жоден чат не зберігається")
})

it("drops the QR code when the number is chosen and brings it back", async () => {
  const { s } = setup()
  await s.start()
  s.choose(true)
  expect(s.get()).toMatchObject({ step: "phone", qr: "", canChoose: true })
  s.choose(false)
  expect(s.get()).toMatchObject({ step: "qr", qr: "data:qr" })
})

it("keeps the step while the number is on its way", async () => {
  const { api, s } = setup()
  await s.start()
  s.choose(true)
  const code = later<SignInView>()
  api.answer.mockReturnValueOnce(code.promise)
  void s.answer("phone", "+380")
  s.choose(false)
  expect(s.get()).toMatchObject({ step: "phone", qr: "", sending: true })
  code.give(view("code"))
  await tick()
  expect(s.get()).toMatchObject({ step: "code", sending: false })
})

it("shows a refusal, keeps it through polling and asks for the field again", async () => {
  const { api, s } = setup()
  await s.start()
  api.answer.mockResolvedValue(view("password", { error: "пароль не підійшов" }))
  api.state.mockResolvedValue(view("password"))
  await s.answer("password", "x")
  await s.answer("password", "x")
  expect(s.get()).toMatchObject({ error: "пароль не підійшов", attempt: 1 })
  await tick(2000)
  expect(s.get().error).toBe("пароль не підійшов")
})

it("drops the state asked for before the last step", async () => {
  const { api, s } = setup()
  await s.start()
  const old = later<SignInView>()
  api.state.mockReturnValueOnce(old.promise)
  await tick(2000)
  await s.answer("phone", "+380")
  expect(s.get().step).toBe("code")
  old.give(view("qr", { qr: "data:old" }))
  await tick()
  expect(s.get()).toMatchObject({ step: "code", qr: "" })
})

it("polls with one timer and says when the server is silent", async () => {
  const { api, s } = setup()
  await s.start()
  api.state.mockRejectedValueOnce(new ApiError("сервер не відповідає", 503))
  await tick(2000)
  expect(s.get()).toMatchObject({ step: "qr", error: "сервер не відповідає" })
  await tick(2000)
  expect(s.get().error).toBe("")
  await tick(4000)
  expect(api.state).toHaveBeenCalledTimes(4)
})

it("ends when the connector no longer knows the sign-in, and starts anew", async () => {
  const { api, s } = setup()
  await s.start()
  api.state.mockRejectedValueOnce(new ApiError("такого входу немає", 404))
  await tick(2000)
  expect(s.get()).toMatchObject({ step: "failed", error: "вхід перервано, спробуй ще раз" })
  await tick(10_000)
  expect(api.state).toHaveBeenCalledTimes(1)
  await s.start()
  expect(s.get()).toMatchObject({ step: "qr", error: "" })
})

it("says why it could not start", async () => {
  const { api, s } = setup()
  api.start.mockRejectedValueOnce(new ApiError("уже триває інший вхід", 409))
  await s.start()
  expect(s.get()).toMatchObject({ step: "failed", error: "уже триває інший вхід", sending: false })
})

it("asks for the focus again when it could not start twice", async () => {
  const { api, s } = setup()
  api.start.mockRejectedValue(new ApiError("уже триває інший вхід", 409))
  await s.start()
  const { attempt } = s.get()
  await s.start()
  expect(s.get()).toMatchObject({ step: "failed", attempt: attempt + 1 })
})

it("cancels on closing, also when the id comes later, and the next one waits for it", async () => {
  const { api, s } = setup()
  const start = later<{ id: string } & SignInView>(), cancelled = later<object>()
  api.start.mockReturnValueOnce(start.promise)
  api.cancel.mockReturnValueOnce(cancelled.promise as Promise<object>)
  void s.start()
  await tick()
  expect(s.close()).toBe(false)
  expect(api.cancel).not.toHaveBeenCalled()
  start.give({ id: "L9", ...view("qr", { qr: "data:late" }) })
  await tick()
  expect(api.cancel).toHaveBeenCalledWith("L9")
  expect(s.get().qr).toBe("")
  const next = setup()
  void next.s.start()
  await tick()
  expect(next.api.start).not.toHaveBeenCalled()
  cancelled.give({})
  await tick()
  expect(next.api.start).toHaveBeenCalledOnce()
})

it("waits also for a sign-in closed before it got its id", async () => {
  const old = setup(), next = setup()
  const start = later<{ id: string } & SignInView>()
  old.api.start.mockReturnValueOnce(start.promise)
  void old.s.start()
  await tick()
  old.s.close()
  void next.s.start()
  await tick()
  expect(next.api.start).not.toHaveBeenCalled()
  start.give({ id: "L9", ...view("qr") })
  await tick()
  expect(old.api.cancel.mock.calls).toEqual([["L9"]])
  expect(next.api.start).toHaveBeenCalledOnce()
})

it("does not wait for a sign-in that never started", async () => {
  const old = setup(), next = setup()
  const start = later<{ id: string } & SignInView>()
  old.api.start.mockReturnValueOnce(start.promise)
  void old.s.start()
  await tick()
  old.s.close()
  start.fail(new ApiError("сервер не відповідає", 503))
  await next.s.start()
  expect(old.api.cancel).not.toHaveBeenCalled()
  expect(next.s.get().step).toBe("qr")
})

it("tells that a sign-in being saved may still succeed", async () => {
  const { api, s } = setup()
  api.start.mockResolvedValueOnce({ id: "L1", ...view("saving") })
  await s.start()
  expect(s.close()).toBe(true)
  expect(api.cancel).toHaveBeenCalledOnce()
})

it("tells the same of a sign-in that is over while its account is looked for, and does not cancel it", async () => {
  const { api, accounts, s } = setup(account(1))
  await s.start()
  api.state.mockResolvedValue(view("done"))
  accounts.mockReturnValueOnce(later<Account[]>().promise)
  await tick(2000)
  expect(s.get().step).toBe("saving")
  expect(s.close()).toBe(true)
  expect(api.cancel).not.toHaveBeenCalled()
})

it("sends a beacon when the page goes away", async () => {
  const { api, s } = setup()
  await s.start()
  s.leave()
  expect(api.cancelOnLeave).toHaveBeenCalledWith("L1")
  expect(api.cancel).not.toHaveBeenCalled()
})

it("claims nothing about the account when the list cannot be read, but tries again first", async () => {
  const { api, accounts, s } = setup()
  await s.start()
  api.state.mockResolvedValue(view("done"))
  accounts.mockRejectedValue(new ApiError("база зараз недоступна"))
  await tick(2100)
  expect(accounts).toHaveBeenCalledTimes(4)
  expect(s.get()).toMatchObject({ step: "done", outcome: { kind: "unread" } })

  const other = setup()
  await other.s.start()
  other.api.state.mockResolvedValue(view("done"))
  other.accounts.mockRejectedValueOnce(new ApiError("база зараз недоступна"))
  await tick(2100)
  expect(other.s.get().outcome).toEqual({ kind: "known" })
})

it("knows a repeated sign-in to the given account", async () => {
  const { api, s } = setup(account(1))
  await s.start()
  expect(api.start).toHaveBeenCalledWith(1)
  api.state.mockResolvedValue(view("done"))
  await tick(2000)
  expect(s.get().outcome).toEqual({ kind: "again" })
})

it("opens the chats of a new account by itself, but not once the window is closed", async () => {
  const signedIn = async () => {
    const it = setup()
    await it.s.start()
    it.api.state.mockResolvedValue(view("done"))
    it.accounts.mockResolvedValue([account(1), account(2)])
    await tick(2000)
    expect(it.s.get()).toMatchObject({ step: "done", outcome: { kind: "fresh" } })
    return it
  }
  const { s, open } = await signedIn()
  expect(open).not.toHaveBeenCalled()
  await tick(1800)
  expect(open.mock.calls).toEqual([[account(2)]])
  s.openNew()   // the browser asked whether to leave the page, and the answer was no
  expect(open).toHaveBeenCalledTimes(2)

  const closed = await signedIn()
  closed.s.close()
  await tick(10_000)
  closed.s.openNew()
  expect(closed.open).not.toHaveBeenCalled()

  const known = setup()
  await known.s.start()
  known.api.state.mockResolvedValue(view("done"))
  await tick(10_000)
  expect(known.s.get().outcome).toEqual({ kind: "known" })
  expect(known.open).not.toHaveBeenCalled()
})
