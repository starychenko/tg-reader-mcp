// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { toast } from "sonner"
import { afterEach, expect, it, vi } from "vitest"
import { App } from "./app"
import { LoadError } from "./components/load-error"
import { LongText } from "./components/long-text"
import { RefreshButton } from "./components/refresh-button"
import { SearchInput } from "./components/search-input"
import { NoAccount } from "./features/accounts/no-account"
import { Question } from "./features/apps/connect-page"
import { revokeQuestion, wokenBy } from "./features/apps/apps-section"
import { undoQuestion } from "./features/agent/journal-section"
import { factsOf, originOf, purgeText, takeQuestion, wakeQuestion, writeQuestion } from "./features/chats/describe"
import { useChatActions, type ChatActions } from "./features/chats/use-chat-actions"
import { onlyQuestion } from "./features/chats/sight"
import { sortChats } from "./features/chats/views"
import { deleteQuestion, mergeQuestion } from "./features/people/groups"
import { leaveQuestion, usageLines } from "./features/settings/draft"
import { lessQuestion, withLevel } from "./features/settings/level"
import { PAGES, titleOf, type Page } from "./features/shell/use-page"
import { connectedText, Done } from "./features/signin/done"
import { Progress } from "./features/signin/progress"
import type { Outcome } from "./features/signin/sign-in"
import { CodeStep, IntroStep, PasswordStep, PhoneStep, QrStep, SavingStep } from "./features/signin/steps"
import { closedWhileSaving } from "./features/signin/use-sign-in"
import { healthOf } from "./features/status/health"
import { api, type Account, type AgentRequest, type AgentWork, type AppQuestion, type AppSubscription, type Chat, type ConnectedApp, type Decision, type Person, type Settings, type Sight, type Status } from "./lib/api"
import { failedAway } from "./lib/failed"
import { calendarDay, count, day, messages, moment, showTimesOf, size } from "./lib/format"

// The panel as somebody abroad sees it: nothing Ukrainian is left on its pages. What it does is checked elsewhere.
const now = vi.hoisted(() => ({ page: "chats", wide: true }))
vi.mock("@/lib/lang", () => ({ locale: "en-GB", tr: (english: unknown) => english }))   // not the document: sonner takes that for a browser
vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }))
vi.mock("@/hooks/use-wide", () => ({ useWide: () => [() => {}, now.wide] }))
vi.mock("@/lib/theme", () => ({ useTheme: () => ["auto", vi.fn()] }))
vi.mock(import("@/features/shell/use-page"), async (original) => ({ ...await original(), usePage: () => now.page as Page }))

afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })

const ago = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString()
const ACCOUNTS: Account[] = [
  { id: 1, title: "Work", label: "Work", name: "Alex Example", session: "ok", session_at: ago(90), heartbeat: ago(0), messages: 41_250 },
  { id: 2, title: "Shop", label: "", name: "Shop", session: "revoked", session_at: ago(90), heartbeat: null, messages: 1 },
]
const STATUS: Status = {
  session: "ok", session_at: ago(90), heartbeat: ago(0), backup: ago(50), problems: ["The bot does not answer", "The disk is nearly full"], messages: 41_250,
  since: ago(9000), files: 4_260_000_000, nfiles: 1200, disk_free: 9e9, disk_total: 1e11, text_days: 365, file_days: 90, regular_days: 8,
}
const CHAT: Chat = {
  id: "0", kind: "group", title: "Team", username: null, work: true, in_folder: true, saved: true, closed: false, pending: false, done: true, purging: false, gone: false,
  note: null, n: 1200, files: 5e6, since: ago(9000), last: ago(1), days: 12, capped: false, hint: null, direct: false, wakes: false, own: false, sees: true, chosen: false, by_folder: null,
}
const CHATS = ([
  {}, { kind: "user", in_folder: false, direct: true, wakes: true }, { kind: "bot", hint: "drop", capped: true }, { pending: true }, { done: false, n: 0, since: null, last: null, days: null },
  { kind: "channel", gone: true }, { kind: "supergroup", purging: true, sees: false }, { chosen: true }, { by_folder: "Work" },
] satisfies Partial<Chat>[]).map((c, i): Chat => ({ ...CHAT, id: String(i + 1), title: `Chat ${i + 1}`, ...c }))
const SIGHT: Sight = { only: true, folders: [{ name: "Work", found: true, n: 1200 }, { name: "Old", found: false, n: 0 }], all: ["Work", "Home"] }
const PERSON: Person = { id: 1, person_id: "1001", username: "alex", name: "Alex Example", role: "buyer", groups: ["Stock", "Shops", "Prices", "Drivers"], n: 1, team: true, alert: true, note: "" }
const PEOPLE: Person[] = [PERSON, { ...PERSON, id: 2, username: null, name: "Sam Sample", role: "", groups: [], n: 0, team: false, alert: false }]
const DECISION: Decision = {
  id: 1, decided_on: "2026-12-24", topic: "Prices", text: "The new list is from Monday", who: "Alex Example", status: "active", note: "until spring", chat: "Team", link: "https://t.me/c/1/2",
}
const KINDS: AgentRequest["kind"][] = ["setting", "purge", "send", "edit", "delete", "react", "forward", "undo"]
const REQUEST: AgentRequest = {
  id: 1, kind: "send", status: "waiting", result: "", change: null, late: false, decided_by: null, text: 'Write to "Team"\n\nOn my way', file: { name: "prices.csv", size: "48 KB" }, at: ago(1), decided_at: null, account: "Work",
}
const AGENT: AgentWork = {
  requests: [
    ...KINDS.map((kind, i) => ({ ...REQUEST, id: 10 + i, kind })),
    ...(["done", "failed", "declined", "expired"] as const).map((status, i) => (
      { ...REQUEST, id: i + 1, status, decided_by: ["panel", "bot", "terminal", "client"][i]!, decided_at: ago(1), result: status === "failed" ? "the chat is gone" : "" })),
    { ...REQUEST, id: 5, kind: "undo", status: "failed", change: 1, decided_by: "panel", decided_at: ago(1), result: "the chat is gone" },
    { ...REQUEST, id: 6, kind: "undo", status: "approved", change: 2, decided_by: "panel", decided_at: ago(1) },
  ],
  journal: (["agent", "agent", "owner", "owner"] as const).map((by, i) => (
    { id: i + 1, at: ago(2), text: 'chat "Team": saved', by, account: "Work", undone: i === 2, can_undo: i !== 2 })),
}
const WOKEN: AppSubscription = { all: true, chats: [{ title: "Team", account: "Work" }, { title: "Team", account: "Shop" }], host: "hooks.example", until: ago(-9), error: "the site does not answer" }
const APP: ConnectedApp = {
  id: 1, host: "chat.example", name: "Chat", connected_at: ago(50), used_at: ago(1), subscriptions: [WOKEN, { ...WOKEN, all: false, host: null, error: "" }, ...[true, false].map((all) => ({ ...WOKEN, all, chats: [] }))],
}
const SETTINGS: Settings = {
  groups: [
    { id: "voice", title: "Voice messages", shared: true, items: [
      { key: "stt_on", label: "Recognize voice messages", help: "", min: 0, max: 0, unit: "", kind: "bool", value: true },
      { key: "stt_month_hours", label: "Voice limit per month", help: "", min: 1, max: 200, unit: "h", kind: "int", value: 20 },
      { key: "stt_scope", label: "Voice from", help: "", min: 0, max: 0, unit: "", kind: "choice", value: "all", options: { all: "all saved chats" } },
    ] },
    { id: "store", title: "What is saved", shared: false, items: [
      { key: "folders", label: "Folders saved", help: "", min: 0, max: 0, unit: "", kind: "folders", value: ["Work", "Old"] },
      { key: "work_folders", label: "Work folders", help: "", min: 0, max: 0, unit: "", kind: "folders", value: [] },
      { key: "urgent_words", label: "Urgent words", help: "", min: 0, max: 0, unit: "", kind: "words", value: ["urgent"] },
    ] },
  ],
  folders: ["Work"],
  used: { voice: { n: 1200, hours: 1.25, usd: 0.5, waiting: 3, note: "The key does not work" } },
  keys: [
    { name: "openai", title: "OpenAI", hint: "abcd", status: "ok" }, { name: "anthropic", title: "Anthropic", hint: null, status: null },
    { name: "groq", title: "Groq", hint: "efgh", status: "" }, { name: "other", title: "Other", hint: "ijkl", status: "the key does not fit" },
  ],
}

/** The answer each page shows: with something in it, and with nothing. */
const ANSWERS: Record<Page, unknown[]> = {
  chats: [
    { chats: CHATS, sight: SIGHT }, { chats: CHATS, sight: { ...SIGHT, only: false }, wake_on: true }, { chats: [{ ...CHAT, sees: false }], sight: { ...SIGHT, folders: [] } },
    { chats: [], sight: { only: false, folders: [], all: [] } }, { chats: [], sight: { only: true, folders: [], all: [] } },
  ],
  people: [{ people: PEOPLE, groups: [{ id: 1, name: "Stock", count: 1 }] }, { people: [], groups: [] }],
  decisions: [[DECISION, { ...DECISION, id: 2, chat: null, link: null }], []], agent: [AGENT, { requests: [], journal: [] }], accounts: [ACCOUNTS, []],
  settings: [withLevel({ ...SETTINGS, writes: "send" }), withLevel({ groups: [], folders: [], used: {}, keys: [], writes: "off" })],
}

/** The whole panel on this page, in two parts: the page itself and the menu beside it. */
async function draw(page: Page, answer: unknown, wide = true) {
  Object.assign(now, { page, wide })
  vi.stubGlobal("location", { search: "?account=1" })
  vi.stubGlobal("window", { innerWidth: 1440 })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, retryOnMount: false, staleTime: Infinity, networkMode: "always" } } })
  client.setQueryData(["accounts"], ACCOUNTS)
  client.setQueryData(["status", "1"], STATUS)
  client.setQueryData(["apps"], { on: true, url: "https://mcp.example.com/mcp", apps: answer === AGENT ? [APP] : [] })
  const queryKey = page === "accounts" ? [page] : [page, "1"]
  if (answer instanceof Error) {
    client.removeQueries({ queryKey })
    await client.prefetchQuery({ queryKey, queryFn: () => Promise.reject(answer) })
  } else client.setQueryData(queryKey, answer)
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(App)))
  const [before, main, after] = html.split(/<main\b|<\/main>/)
  return { main: main!, menu: before! + after! }
}

/** The texts with Ukrainian letters in them, those that only a screen reader says too. */
const ukrainian = (html: string) => html.match(/[^<>"]*\p{Script=Cyrillic}[^<>"]*/gu) ?? []

for (const page of PAGES) {
  it(`has nothing Ukrainian on the page ${page}`, async () => {
    for (const answer of [...ANSWERS[page], new Error("the database does not answer")]) for (const wide of [true, false]) {
      const { main } = await draw(page, answer, wide)
      expect(main).toContain("<h1")
      expect(ukrainian(main)).toEqual([])
    }
  })
}

it("has nothing Ukrainian in the menu", async () => {
  for (const answer of ANSWERS.agent) {   // the menu tells of the requests too
    const { menu } = await draw("agent", answer)
    expect(menu).toContain("<nav")
    expect(ukrainian(menu)).toEqual([])
  }
})

it("has nothing Ukrainian in what the pages share", () => {
  const shared = [
    createElement(LoadError, { title: "", text: "", onRetry: vi.fn(), busy: false }), createElement(RefreshButton, { busy: false, onClick: vi.fn() }),
    createElement(LongText, { text: "a\n".repeat(9) }), createElement(SearchInput, { ref: null, value: "a", onChange: vi.fn(), onClear: vi.fn(), placeholder: "", label: "" }),
  ].map((part) => renderToStaticMarkup(part)).join("")
  expect(ukrainian(shared)).toEqual([])
  for (const text of ["Try again", "Refresh", "Show in full", "Clear the search"]) expect(shared).toContain(text)
  expect(titleOf("chats")).toMatch(/ - Unofficial Telegram MCP$/)
})

it("has nothing Ukrainian on the way to a new account", () => {
  const account = { ...ACCOUNTS[0]!, messages: 0 }
  const outcomes: Outcome[] = [
    { kind: "fresh", account }, { kind: "fresh", account: { ...account, wasListed: true } }, { kind: "fresh", account: ACCOUNTS[0]! }, { kind: "again" }, { kind: "known" }, { kind: "unread" },
  ]
  const html = [
    ...[[], ACCOUNTS].map((list) => createElement(NoAccount, { list, onConnect: vi.fn() })), createElement(Progress, { step: "done" }), createElement(IntroStep),
    ...["", "data:image/png;base64,"].map((qr) => createElement(QrStep, { qr })), createElement(PhoneStep, { invalid: false }), createElement(CodeStep, { invalid: false }),
    createElement(PasswordStep, { hint: "the cat", invalid: false }), createElement(SavingStep), ...outcomes.map((outcome) => createElement(Done, { outcome })),
  ].map((part) => renderToStaticMarkup(part)).join("")
  expect(ukrainian(html)).toEqual([])
  expect(html.replace(/<[^>]+>/g, "")).toContain("The account is protected by a two-step verification password. Hint: the cat")

  expect(connectedText(ACCOUNTS[0]!)).toBe("Account connected again")
  expect(connectedText(account)).toBe("Account connected. No chat is saved yet: turn on the ones you need on the Chats page")
  vi.useFakeTimers()
  const said = vi.spyOn(toast, "info")
  for (const of of [account, null]) closedWhileSaving(new QueryClient(), of)
  vi.useRealTimers()
  expect(said.mock.calls.map(([text]) => String(text).split(",")[0])).toEqual(["The sign-in is still being completed", "If the sign-in has gone through"])
})

it("asks before a change is undone, in the words of the server", () => {
  expect(undoQuestion({ text: "this will delete a part of what is saved: Files", deletes: true })).toEqual({
    title: "Delete a part of what is saved?", text: "If you undo this change, this will delete a part of what is saved: Files. It will be gone for good.",
    yes: "Undo the change and delete", no: "Leave as is",
  })
  expect(undoQuestion({ text: 'agents will see the chat again: "Team"', deletes: false })).toEqual({
    title: "Undo this change?", text: 'After that: agents will see the chat again: "Team".', yes: "Undo the change", no: "Leave as is",
  })
})

it("asks in whole sentences before an app is connected and before it is revoked", () => {
  const question: AppQuestion = {
    id: "q", name: "Chat", host: "xn--80aqu.example", to: "localhost", loopback: true, closed: 3, chosen: null,
    accounts: [{ title: "Work", writes: "send", direct: 1 }, { title: "Shop", writes: "send", direct: 0 }, { title: "Old", writes: "off", direct: 0 }],
  }
  const html = [question, { ...question, to: "chat.example", loopback: false, closed: 0, chosen: null, accounts: [] }]
    .map((q) => renderToStaticMarkup(createElement(Question, { question: q, answering: null, onAnswer: vi.fn() }))).join("")
  expect(ukrainian(html)).toEqual([])
  for (const text of ["Any program on this computer can receive the access.", "read all of them, but not those closed to the agent (3)", "in 1 chat at once, in the rest after you have confirmed it",
    "The access goes to another site: <strong", "none is connected yet"]) expect(html).toContain(text)
  expect(revokeQuestion(APP)).toMatchObject({ title: "Revoke the access of chat.example?", yes: "Revoke", text: expect.stringMatching(/from the app itself\.\n\nIf it has scheduled messages, they will still be sent/) as string })
  expect(APP.subscriptions.map(wokenBy)).toEqual([
    'Woken by every chat that you let wake apps, now 2: "Team" (Work), "Team" (Shop)', 'Woken by "Team" (Work), "Team" (Shop)',
    "No chat wakes it now: you allow that in the menu next to a chat", "The chat it has asked about wakes no app any more",
  ])
})

it("writes numbers and dates as the English do, the month as a word", () => {
  expect([0, 5, 3_400_000, 4_260_000_000, 52_000_000_000].map(size)).toEqual(["0 MB", "under 1 MB", "3 MB", "4.3 GB", "52 GB"])
  expect([count(12345), ...[1, 2, 1200].map(messages)]).toEqual(["12,345", "1 message", "2 messages", "1,200 messages"])
  expect([day("2026-12-23T22:30:00Z"), moment("2026-07-01T09:05:00Z"), day(null), moment(null)]).toEqual(["24 Dec 2026", "1 Jul, 12:05", "-", "not yet"])
  try {
    showTimesOf("America/New_York")
    expect([day("2026-12-23T02:30:00Z"), calendarDay("2026-12-24")]).toEqual(["22 Dec 2026", "24 Dec 2026"])
  } finally {
    showTimesOf("Europe/Kyiv")
  }
})

it("counts what was spent with a point", () => {
  const { voice } = SETTINGS.used
  expect(usageLines("voice", voice!)).toEqual(["This month: 1,200", "1.25 h, $0.50 at list prices", "3 in the queue"])
  expect(usageLines("photo", { ...voice!, waiting: null })).toEqual(["This month: 1,200", "$0.50 at list prices"])
})

it("asks in whole sentences before groups of people are merged or deleted", () => {
  const stock = { id: 1, name: "Stock", count: 3 }, shops = { id: 2, name: "Shops", count: 0 }
  const text = (...groups: string[][]) => mergeQuestion(stock, shops, groups.map((g, i) => ({ ...PERSON, id: i + 1, groups: g }))).text
  expect(text(["Stock"], ["Stock", "Shops"])).toBe('1 person will move from the group "Stock" to the group "Shops", 1 more is there already. The group "Stock" will be gone.')
  expect(text(["Stock"], ["Stock"])).toBe('2 people will move from the group "Stock" to the group "Shops". The group "Stock" will be gone.')
  expect(text(["Stock", "Shops"])).toBe('Everybody in the group "Stock" is in the group "Shops" already. The group "Stock" will be gone.')
  expect(text(["Shops"])).toBe('There is nobody in the group "Stock". The group will be gone.')
  expect([stock, shops].map((g) => deleteQuestion(g).text)).toEqual([
    'The group "Stock" will be gone. Its people (3) stay in the directory.', 'The group "Shops" will be gone. There is nobody in it.'])
})

it("says what leaving the settings would lose, the pasted key too", () => {
  expect(leaveQuestion({ lost: false, unsure: true, keys: true }).text).toMatch(/^The server did not answer, .* will show it\. The key you pasted is not saved yet, it will be lost too\.$/)
})

it("tells of a chat in whole sentences", () => {
  const chat = { ...CHATS[0]!, since: "2026-07-01T09:05:00Z", last: "2026-12-24T09:05:00Z" }
  expect(factsOf(chat)).toEqual([["1,200 messages", "5 MB", "since 1 Jul 2026"], ["12 days a month", "last on 24 Dec 2026"]])
  expect([{ days: 1 }, { days: 8, capped: true }].map((c) => factsOf({ ...chat, ...c })[1]![0])).toEqual(["1 day a month", "8+ days a month"])
  expect([chat, { ...chat, kind: "user", in_folder: false }].map(originOf)).toEqual(["group, from a saved folder", "private chat, added by hand"])
  const backups = " The daily backups keep the text until they expire, usually for about two weeks."
  expect(purgeText(chat)).toBe(`"Chat 1": 1,200 messages and files, 5 MB. This is deleted from the database for good, nothing changes in Telegram itself.${backups}`)
  expect(purgeText({ ...chat, n: 1, files: 0, gone: true }))
    .toBe(`"Chat 1": 1 message. This is deleted from the database for good and cannot be downloaded again: the chat is no longer in Telegram.${backups}`)
  expect(writeQuestion(chat, true).text).toMatch(/^"Chat 1": when you ask, .* at once\. For now this changes nothing: messages are turned off, you can allow them on the Settings page\.$/)
})

it("says in whole sentences what a chat that wakes apps means, and that hiding it takes that back", () => {
  const start = (who: string, often = "") => `"Team": every new message ${who} will by itself start the agent of a connected app that has asked for it. It will read the chat, and what is written there may try to steer it. Each start uses up the limits of that app${often}.`
  const writes = "\n\nSuch an app writes nothing to others at once, not even"
  expect(wakeQuestion(CHAT, false)).toMatchObject({ title: "Let this chat wake apps?", yes: "Allow",
    text: `${start("here from anybody but you", ", and if much is written here, there will be many starts")}${writes} where you have allowed it: you confirm each message.` })
  expect(wakeQuestion({ ...CHAT, kind: "user", direct: true }, false).text).toBe(`${start("from this person")}${writes} here, though you have allowed it: you confirm each message.`)
  expect(wakeQuestion({ ...CHAT, username: "team" }, true).text).toBe(start("here from anybody but you", ". The group is public: anybody can write here, and there may be many starts"))
  expect(onlyQuestion({ n: 0, by_agent: 0, scheduled: 0, chats: [] }, 1, 2).text).toMatch(
    /In 1 chat that will be hidden it is allowed to write at once\. 2 chats that will be hidden may wake apps\. That permission will be gone, and does not come back with the chat\.$/)
})

it("asks what to do with scheduled messages before it takes something from the agent", () => {
  const then = " Unless they are cancelled, Telegram will send them at their time."
  expect((["close", "take", "hide"] as const).map((what) => takeQuestion(what, [CHAT], 3))).toMatchObject([
    { title: "Close the chat to the agent?", yes: "Close", no: "Leave as is", tick: "Cancel these messages",
      text: `Agents have scheduled messages in "Team", not sent yet: 3.${then}` },
    { title: "Take back writing at once?", yes: "Take back" }, { title: "Hide the chat from the agent?", yes: "Hide" },
  ])
  expect(takeQuestion("hide", [CHAT, CHAT], 5)).toMatchObject({ title: "Hide the selected chats from the agent?",
    text: `Agents have scheduled messages in the chats that will be hidden, not sent yet: 5.${then}` })
  expect(lessQuestion(1)).toMatchObject({ title: "Stop the agent from writing messages?", yes: "Save", text: `Agents have scheduled messages, not sent yet: 1.${then}` })
})

it("sorts names as the English do, Latin before Cyrillic", () => {
  const names = (down: boolean) => sortChats(["Склад", "zoe", "Alex", "Їжа"].map((title) => ({ ...CHAT, title })), { key: "title", down }).map((c) => c.title).join(" ")
  expect([names(false), names(true)]).toEqual(["Alex zoe Їжа Склад", "Склад Їжа zoe Alex"])
})

it("tells how the collector is", () => {
  const at = Date.parse("2026-07-01T10:05:00Z"), heartbeat = "2026-07-01T10:05:00Z"
  const text = (s: Partial<Status>, several = false) => healthOf({ ...STATUS, session_at: heartbeat, heartbeat, problems: [], ...s }, several, at).text
  expect([text({}), text({ problems: ["x"] }), text({ heartbeat: null }), text({ heartbeat: null }, true), text({ heartbeat: "2026-07-01T09:05:00Z" }), text({ session: "revoked" })]).toEqual([
    "Collector is working", "Collector works, with problems", "Collector has not started yet", "The account is starting", "Collector silent since 1 Jul, 12:05", "New sign-in needed",
  ])
})

it("tells what is done with the chats, with their number in the right form", async () => {
  const done = vi.spyOn(toast, "success")
  vi.stubGlobal("fetch", async () => Response.json({ ok: true, direct_off: 2, wake_off: 1 }))
  const actionsOf = (noLogin: boolean) => {
    let actions: ChatActions | undefined
    const Probe = () => { actions = useChatActions("1", noLogin); return null }
    renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(Probe)))
    return actions!
  }
  const off = [1, 2].map((id): Chat => ({ ...CHAT, id: String(id), saved: false })), closed = { ...CHAT, id: "3", closed: true }
  await actionsOf(false).saveMany([off[0]!, closed], true)
  await actionsOf(false).saveMany([CHAT, { ...CHAT, id: "4" }], false)
  await actionsOf(true).saveMany(off, true)
  await actionsOf(false).save(off[0]!)
  await actionsOf(false).save(CHAT)
  await actionsOf(false).show({ ...CHAT, chosen: true }, vi.fn())
  for (const wakes of [false, true]) await actionsOf(false).wake({ ...CHAT, wakes })
  expect(done.mock.calls.map(([text]) => text)).toEqual([
    "Turning on 1 chat. Closed chats skipped: 1", "Turning off 2 chats", "2 chats will be saved once you sign in",
    '"Team": turning on, the history will load by itself',
    '"Team": new messages are no longer saved. What is already saved stays, you can delete it in the menu next to the chat',
    '"Team": the agent no longer sees it, but it is still being saved. Permission to write at once taken back in 2 chats. Permission to wake apps taken back in 1 chat. '
      + "It does not come back by itself, you have to give it anew",
    '"Team": a new message here now wakes the apps that have asked for it. You can see which on the Agent page', '"Team": messages here wake no app any more',
  ])
})

it("tells what did not work", async () => {
  const said = vi.spyOn(toast, "error"), last = () => said.mock.lastCall![0]
  failedAway("Work", "renamed", "the name is taken", true)
  expect(last()).toBe("Work: not renamed, the name is taken")
  failedAway("Work", "renamed", "no connection", false)
  expect(last()).toBe("Work: it is not known whether it was renamed (no connection). Open it and check")

  const why = async (answer: () => Promise<Response>) => {
    vi.stubGlobal("fetch", answer)
    return api.accounts().then(String, (e: Error) => e.message)
  }
  expect(await why(async () => { throw new TypeError("Failed to fetch") })).toBe("the server does not answer, check your internet connection")
  expect(await why(async () => new Response("Bad Gateway", { status: 502 }))).toBe("the server is not available now, try again in a minute")
  expect(await why(async () => new Response("<h1>Sign in</h1>"))).toBe("your sign-in has ended, reload the page")
  expect(await why(async () => Response.json({}, { status: 418 }))).toBe("error 418")
})
