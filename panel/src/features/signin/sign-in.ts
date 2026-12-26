// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { ApiError, errorText, type Account, type SignInView } from "@/lib/api"
import { tr } from "@/lib/lang"

export type Step = "intro" | "qr" | "phone" | "code" | "password" | "saving" | "done" | "failed"
/** fresh: an account not connected before; known: it was connected already; again: signed in to a given account again;
    unread: signed in, but the list could not be read, so nothing is claimed about it */
export type Outcome = { kind: "fresh"; account: Connected } | { kind: "known" | "again" | "unread" }

/** wasListed: the account was there before the sign-in, as account 1 of a new installation is, and so were its folders:
    their chats are saved at once. An account made by the sign-in has none. */
export type Connected = Account & { wasListed?: true }

/** What the window shows. What a person types is never here. */
export interface SignInState {
  step: Step
  qr: string
  hint: string
  error: string
  sending: boolean
  /** QR code or number: the choice is open until one of them is used */
  canChoose: boolean
  outcome: Outcome | null
  /** grows when the same step has to be done again: the field takes the focus */
  attempt: number
}

export interface SignInDeps {
  api: {
    start(accountId: number | null): Promise<SignInView & { id: string }>
    state(id: string): Promise<SignInView>
    answer(step: "phone" | "code" | "password", id: string, value: string): Promise<SignInView>
    cancel(id: string): Promise<unknown>
    cancelOnLeave(id: string): unknown
  }
  /** reads the list of accounts anew and shows it on the page */
  accounts(): Promise<Account[]>
  /** leaves the page for the chats of a new account */
  open(account: Account): void
  pollMs?: number
  retryMs?: number
  openMs?: number
}

/** One try to sign in, from "start" to its end. */
interface Run { starting?: Promise<{ id: string }>; id?: string; view: SignInView; known: Set<number>; asked: number; ended: boolean }

const BROKEN = tr("the sign-in was interrupted, try again", "вхід перервано, спробуй ще раз")
const wait = (ms: number) => new Promise((done) => setTimeout(done, ms))
/** Account 1 is in the list of a new installation before anybody has signed in: it has no name of Telegram then. */
const connected = (a: Account) => a.name !== ""
const failed = (error: string): SignInView => ({ state: "failed", qr: "", hint: "", error })

let leaving: Promise<unknown> = Promise.resolve()   // only one sign-in at a time: a new one waits for the end of the last

/** The sign-in of one window. An answer to an earlier try, or to a question asked before the last step, is dropped:
    `run` says whose answer it is, `asked` counts the questions. The id goes in bodies only, never in an address. */
export class SignIn {
  readonly of: Account | null
  private readonly deps: SignInDeps
  private run: Run | null = null
  private closed = false
  private byPhone = false
  private note = ""      // the last refusal, until the next step
  private offline = ""   // the state could not be asked for
  private timer: ReturnType<typeof setTimeout> | undefined
  private listed = new Set<number>()   // the accounts there were at the last start, connected or not
  private listeners = new Set<() => void>()
  private now: SignInState = { step: "intro", qr: "", hint: "", error: "", sending: false, canChoose: false, outcome: null, attempt: 0 }

  constructor(of: Account | null, deps: SignInDeps) {
    this.of = of
    this.deps = deps
  }

  readonly subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => { this.listeners.delete(listener) }
  }
  readonly get = () => this.now

  private set(change: Partial<SignInState>) {
    this.now = { ...this.now, ...change }
    for (const f of this.listeners) f()
  }

  private show(sending = false) {
    const view = this.run?.view
    if (!view) return
    const step = view.state === "qr" && this.byPhone ? "phone" : view.state
    this.set({
      step, sending, hint: view.hint, qr: step === "qr" ? view.qr : "", canChoose: view.state === "qr",
      error: this.offline || view.error || this.note,
    })
  }

  choose(byPhone: boolean) {
    if (this.now.sending) return
    this.byPhone = byPhone
    this.note = ""
    this.show()
  }

  /** "Show QR code" and "Try again" */
  async start() {
    if (this.closed || this.now.sending) return
    const run: Run = { view: failed(""), known: new Set(), asked: 0, ended: false }
    const before = this.now.step
    this.run = run
    this.byPhone = false
    this.note = this.offline = ""
    clearTimeout(this.timer)
    this.set({ sending: true, error: "" })
    try {
      await leaving
      const accounts = await this.deps.accounts()
      this.listed = new Set(accounts.map((a) => a.id))
      run.known = new Set(accounts.filter(connected).map((a) => a.id))
      if (this.closed) return
      const starting = this.deps.api.start(this.of?.id ?? null)
      run.starting = starting
      const { id, ...view } = await starting
      if (this.closed) return   // close() cancels it
      run.id = id
      this.got(run, view)
    } catch (e) {
      if (this.closed) return
      this.got(run, failed(errorText(e)))
    }
    if (this.now.step === before) this.set({ attempt: this.now.attempt + 1 })
  }

  /** The value goes into the request and nowhere else. */
  async answer(step: "phone" | "code" | "password", value: string) {
    const run = this.run
    if (this.closed || this.now.sending || !run?.id) return
    run.asked++
    this.note = this.offline = ""
    run.view = { ...run.view, error: "" }
    clearTimeout(this.timer)
    this.show(true)
    const before = this.now.step
    let view = run.view, refused = ""
    try {
      view = await this.deps.api.answer(step, run.id, value)
      refused = view.error
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) view = failed(BROKEN)
      else refused = errorText(e)
    }
    if (this.closed || this.run !== run) return
    this.got(run, view)
    if (view.state === "failed" || view.state === "done") return
    this.note = refused
    this.show()
    if (this.now.step === before) this.set({ attempt: this.now.attempt + 1 })
  }

  private got(run: Run, view: SignInView) {
    if (view.state !== run.view.state) this.note = ""
    run.view = view
    if (view.state === "done") return void this.finish(run)
    this.show()
    this.poll(run)
  }

  private poll(run: Run) {
    clearTimeout(this.timer)
    if (this.closed || !run.id || run.view.state === "failed") return
    const id = run.id, asked = run.asked
    this.timer = setTimeout(async () => {
      let view = run.view, offline = ""
      try {
        view = await this.deps.api.state(id)
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) view = failed(BROKEN)
        else offline = errorText(e)
      }
      if (this.closed || this.run !== run || run.asked !== asked) return
      this.offline = offline
      this.got(run, view)
    }, this.deps.pollMs ?? 2000)
  }

  private async finish(run: Run) {
    run.ended = true
    clearTimeout(this.timer)
    this.set({ step: "saving", qr: "", hint: "", error: "", sending: false, canChoose: false })
    let outcome: Outcome = { kind: "unread" }
    for (let n = 0; n < 3 && !this.closed; n++) {
      if (n) await wait(this.deps.retryMs ?? 1000)
      try {
        const account = (await this.deps.accounts()).find((a) => connected(a) && !run.known.has(a.id))
        outcome = !account ? { kind: this.of ? "again" : "known" }
          : { kind: "fresh", account: this.listed.has(account.id) ? { ...account, wasListed: true } : account }
        break
      } catch { /* once more */ }
    }
    if (this.closed) return
    this.set({ step: "done", outcome })
    // long enough to read that it worked
    if (outcome.kind === "fresh") this.timer = setTimeout(() => this.openNew(), this.deps.openMs ?? 1800)
  }

  /** By itself or by the button. The window may stay: the browser asks first when the page has unsaved changes. */
  openNew() {
    clearTimeout(this.timer)
    const { outcome } = this.now
    if (!this.closed && outcome?.kind === "fresh") this.deps.open(outcome.account)
  }

  private cancel(run: Run) {
    if (!run.starting || run.ended || run.view.state === "failed" && run.view.error) return
    run.ended = true
    // without an id yet, the next one waits for the answer to "start" too
    const cancelled = run.id ? this.deps.api.cancel(run.id) : run.starting.then(({ id }) => this.deps.api.cancel(id))
    leaving = cancelled.catch(() => { /* it ends by itself in 10 minutes */ })
  }

  /** Escape, "Cancel" and the end of a sign-in all come here. True: it was being saved, or just has been, and the page does
      not know the end. */
  close() {
    if (this.closed) return false
    this.closed = true
    clearTimeout(this.timer)
    const saving = this.now.step === "saving"
    if (this.run) this.cancel(this.run)
    this.set({ qr: "", hint: "" })
    return saving
  }

  /** The page is going away: only a beacon is still sent. */
  leave() {
    const run = this.run
    if (run?.id && !run.ended && run.view.state !== "failed") {
      this.deps.api.cancelOnLeave(run.id)
      run.ended = true
    }
    this.close()
  }
}
