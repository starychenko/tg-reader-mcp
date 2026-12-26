// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
// The API of reader/admin.py. The account is always an argument: nothing here remembers one.
import { showTimesOf } from "@/lib/format"
import { tr } from "@/lib/lang"

export interface Account {
  id: number
  title: string
  label: string
  name: string
  session: string | null
  session_at: string | null
  heartbeat: string | null
  messages: number
}

export interface Status {
  session: string | null
  session_at: string | null
  heartbeat: string | null
  backup: string | null
  problems: string[]
  messages: number
  since: string | null
  files: number
  nfiles: number
  disk_free: number
  disk_total: number
  text_days: number
  file_days: number
  regular_days: number
}

export interface Chat {
  id: string
  kind: string
  title: string
  username: string | null
  work: boolean
  in_folder: boolean
  saved: boolean
  /** the owner closed it to the agent, in all the accounts: not saved, not read online, not listed */
  closed: boolean
  /** asked for, the collector has not picked it up yet */
  pending: boolean
  /** is the history read to the end; null when the chat is not saved */
  done: boolean | null
  purging: boolean
  /** not in Telegram any more, only what is stored or a rule is left: it can be turned off and deleted, not turned on */
  gone: boolean
  note: string | null
  n: number
  files: number
  since: string | null
  last: string | null
  /** days with messages in the last month */
  days: number | null
  /** counting stopped early: at least this many days */
  capped: boolean
  hint: "add" | "drop" | null
  /** the owner lets the agent write here at once; in any other chat he confirms each message. Never in a chat the agent does not see */
  direct: boolean
  /** a new message here wakes the connected apps that have asked for it. Never in a chat that is not saved or that the agent does not see */
  wakes: boolean
  /** the agent sees it now; the two below hold also while it sees all the chats */
  sees: boolean
  /** the owner has shown it to the agent by itself */
  chosen: boolean
  /** a chosen folder it is in: the agent sees it through that one, unless it is closed */
  by_folder: string | null
  /** Saved Messages: nobody else sees them, so there is nothing to allow */
  own: boolean
}

/** What the agent sees: all the chats but the closed ones, or only what the owner has chosen, chats and folders of Telegram. */
export interface Sight {
  /** only what is chosen; of all the accounts, and what is chosen in each its own */
  only: boolean
  /** those chosen. found: it is in Telegram now; n: how many chats the agent sees through it */
  folders: { name: string; found: boolean; n: number }[]
  /** the folders there are in Telegram now */
  all: string[]
}
/** wake_on: apps can be connected to this server, so there may be somebody to wake */
export interface ChatList { chats: Chat[]; sight: Sight; wake_on: boolean }

/** What the agent is about to see. by_agent: it is there because of something the agent has done in Telegram; all of these are named, and first.
 *  scheduled: of the mode, how many messages agents have scheduled in what it hides, still to be sent. */
export interface Opens { n: number; by_agent: number; scheduled: number; chats: { id: string; title: string; by_agent: boolean }[] }

/** The answer to what changes what the agent sees, or where it writes at once. direct_off: in how many chats it did that and may do so no more;
 *  wake_off: how many chats may wake apps no more; cancelled: how many messages it has scheduled there are being cancelled. */
export interface SightChanged { direct_off?: number; wake_off?: number; cancelled?: number }

export interface Person {
  /** the entry of the directory; null for somebody who writes in the saved chats and is not in it */
  id: number | null
  /** the Telegram id, when it is known */
  person_id: string | null
  username: string | null
  name: string
  role: string
  /** the names of the groups of people this one is in, sorted */
  groups: string[]
  /** messages in the last month */
  n: number
  team: boolean
  alert: boolean
  note: string
}

/** `groups` is the whole list: a name that is no group yet becomes one. */
type PersonFields = Pick<Person, "name" | "role" | "groups" | "note" | "team" | "alert">
/** was: what the form was opened with */
export type PersonChange = Pick<Person, "id" | "person_id"> & PersonFields & { was: PersonFields }

/** A group of people the owner made, not a chat of Telegram. */
export interface PeopleGroup {
  id: number
  name: string
  /** how many people are in it */
  count: number
}

export interface Directory { people: Person[]; groups: PeopleGroup[] }

/** What the agent may do in Telegram itself, each level with all of the one before: only read, what nobody else sees, messages. */
export type WritesLevel = "off" | "self" | "send"

export type Setting = { key: string; label: string; help: string; min: number; max: number; unit: string } & (
  | { kind: "bool"; value: boolean }
  | { kind: "int"; value: number }
  | { kind: "choice"; value: string; options: Record<string, string> }
  | { kind: "words" | "folders"; value: string[] }
  | { kind: "level"; value: WritesLevel }
)
export type SettingValue = Setting["value"]

export interface SettingsGroup {
  id: string
  title: string
  /** one for all accounts of the owner, or this account's own */
  shared: boolean
  items: Setting[]
}

/** What recognition did this month. */
export interface Usage { n: number; hours: number; usd: number; waiting: number | null; note: string }

/** A key of a service: it goes in and never comes back, only its last characters do. */
export interface ServiceKey {
  name: string
  title: string
  hint: string | null
  /** "" not tried yet, "ok", else why it does not work */
  status: string | null
}

export interface Settings {
  groups: SettingsGroup[]
  /** the folders there are in Telegram now */
  folders: string[]
  used: Record<string, Usage>
  keys: ServiceKey[]
}

/** Something the agent asks for and only the owner may allow. */
export interface AgentRequest {
  id: number
  kind: "setting" | "purge" | "send" | "edit" | "delete" | "react" | "forward" | "undo"
  /** approved: the collector does it in Telegram within seconds */
  status: "waiting" | "approved" | "declined" | "expired" | "done" | "failed"
  /** why it has failed */
  result: string
  /** of an undoing: the entry of the journal */
  change: number | null
  /** nobody answered in time: no answer is taken any more */
  late: boolean
  /** where the owner answered */
  decided_by: string | null
  /** what will be done, in words, with the text of the message: all of it is what the owner says yes to */
  text: string
  /** what goes with the message, its size in words */
  file: { name: string; size: string } | null
  at: string
  decided_at: string | null
  /** the title, when there are several accounts */
  account: string | null
}

/** A change the agent or the owner has made. */
export interface JournalEntry {
  id: number
  at: string
  text: string
  by: "agent" | "owner"
  account: string | null
  undone: boolean
  can_undo: boolean
}

/** Of all the accounts of the owner, whichever one the page shows. */
export interface AgentWork { requests: AgentRequest[]; journal: JournalEntry[] }

/** An app that asks to be let in by OAuth, and what it would get. */
export interface AppQuestion {
  /** what the answer is given to */
  id: string
  /** what the app calls itself: its word alone */
  name: string
  /** the site that vouches for the app */
  host: string
  /** where the access goes */
  to: string
  /** and that is the computer of the owner */
  loopback: boolean
  accounts: { title: string; writes: WritesLevel; direct: number }[]
  /** how many chats are closed to the agent */
  closed: number
  /** how many he has chosen, when agents see only those; else null */
  chosen: number | null
}

/** What wakes an app: it has asked to be told of new messages. */
export interface AppSubscription {
  /** of every chat that may wake apps, those allowed later too; else of one, which two accounts may have */
  all: boolean
  /** those that wake it now; the account when there are several */
  chats: { title: string; account: string | null }[]
  /** another site than its own, if it is told there */
  host: string | null
  until: string
  /** why it could not be told the last time, in words */
  error: string
}

export interface ConnectedApp { id: number; host: string; name: string; connected_at: string; used_at: string; subscriptions: AppSubscription[] }

/** on: the server has an address for apps, `url` */
export interface Apps { on: boolean; url: string; apps: ConnectedApp[] }

/** What was agreed in a chat and written down by the agent. */
export interface Decision {
  id: number
  /** a day of the calendar, without a time: "2026-12-24" */
  decided_on: string
  topic: string
  text: string
  who: string
  status: "active" | "replaced" | "cancelled"
  note: string
  chat: string | null
  /** opens the message in Telegram */
  link: string | null
}
/** What is not in it stays as it is. */
export type DecisionChange = Partial<Pick<Decision, "topic" | "text" | "note" | "status">>

export interface SignInView {
  state: "qr" | "phone" | "code" | "password" | "saving" | "done" | "failed"
  qr: string
  hint: string
  error: string
}

export class ApiError extends Error {
  readonly status: number
  readonly data: Record<string, unknown>
  /** the answer was lost on the way: what was asked for may be done after all */
  readonly lost: boolean
  constructor(message: string, status = 0, data: Record<string, unknown> = {}, lost = false) {
    super(message)
    this.status = status
    this.data = data
    this.lost = lost
  }
}

const OFFLINE = tr("the server does not answer, check your internet connection", "сервер не відповідає, перевір інтернет")

async function request<T>(path: string, body?: unknown, account?: string): Promise<T> {
  const url = account == null ? path : `${path}${path.includes("?") ? "&" : "?"}account=${encodeURIComponent(account)}`
  let answer: Response
  try {
    // the panel itself never redirects: only the proxy does, to its sign-in on another site, which the CSP would block as if offline
    answer = await fetch(url, { redirect: "manual", ...(body !== undefined && {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    }) })
  } catch {
    throw new ApiError(OFFLINE, 0, {}, true)
  }
  let data: unknown
  try {
    data = await answer.json()
  } catch (e) {
    // the proxy answers for a panel that restarts, else it shows its sign-in and lets nothing through; a connection lost in the
    // middle of an answer is a TypeError in every browser, but what is no JSON is no instance of SyntaxError in Safari
    const down = answer.status >= 500, broken = e instanceof TypeError
    throw new ApiError(down ? tr("the server is not available now, try again in a minute", "сервер зараз недоступний, спробуй за хвилину")
      : broken ? OFFLINE : tr("your sign-in has ended, reload the page", "вхід завершився, онови сторінку"), answer.status, {}, down || broken)
  }
  if (!answer.ok) {
    const fields = (data ?? {}) as Record<string, unknown>
    const reason = typeof fields.error === "string" ? fields.error : null   // the panel always names one, a proxy that answers for it does not
    throw new ApiError(reason ?? tr(`error ${answer.status}`, `помилка ${answer.status}`), answer.status, fields, reason == null)
  }
  showTimesOf(answer.headers.get("X-Time-Zone"))   // with every answer: before the first of its dates is shown
  return data as T
}

export const api = {
  accounts: () => request<Account[]>("/api/accounts"),
  renameAccount: (id: number, label: string) => request(`/api/accounts/${id}`, { label }),
  status: (account: string) => request<Status>("/api/status", undefined, account),
  chats: (account: string) => request<ChatList>("/api/chats", undefined, account),
  saveChat: (account: string, chat: Chat, save: boolean) =>
    request(`/api/chats/${chat.id}`, { save, regular: chat.hint === "add" }, account),
  /** this and the four below are called through changeSight() alone (features/chats/change-sight.ts). `cancel`, here and in the others
   *  that have it: what to do with messages scheduled there, see stillAhead() */
  closeChat: (account: string, chat: Chat, closed: boolean, cancel?: boolean) => request<SightChanged>(`/api/chats/${chat.id}/close`, { closed, cancel }, account),
  /** all of them or none */
  showChats: (account: string, chats: Chat[], on: boolean, cancel?: boolean) => request<SightChanged>("/api/sight/chats", { ids: chats.map((c) => c.id), on, cancel }, account),
  showFolder: (account: string, name: string, on: boolean, cancel?: boolean) => request<SightChanged>("/api/sight/folder", { name, on, cancel }, account),
  showOnlyChosen: (account: string, only: boolean, cancel?: boolean) => request<SightChanged>("/api/sight", { only, cancel }, account),
  allowWriting: (account: string, chat: Chat, on: boolean, cancel?: boolean) => request<SightChanged>(`/api/chats/${chat.id}/direct`, { on, cancel }, account),
  letWake: (account: string, chat: Chat, on: boolean) => request(`/api/chats/${chat.id}/wake`, { on }, account),
  /** what the agent would see by this folder, or by the mode being turned on */
  opens: (account: string, folder?: string) =>
    request<Opens>(`/api/sight/opens${folder == null ? "" : `?folder=${encodeURIComponent(folder)}`}`, undefined, account),
  purgeChat: (account: string, chat: Chat) => request(`/api/chats/${chat.id}/purge`, {}, account),
  people: (account: string) => request<Directory>("/api/people", undefined, account),
  savePerson: (account: string, person: PersonChange) => request("/api/people", person, account),
  /** a name that belongs to another group is refused with its `id` (409) */
  createGroup: (account: string, name: string) => request("/api/groups", { name }, account),
  renameGroup: (account: string, id: number, name: string) => request(`/api/groups/${id}`, { name }, account),
  mergeGroup: (account: string, id: number, into: number) => request(`/api/groups/${id}/merge`, { into }, account),
  deleteGroup: (account: string, id: number) => request(`/api/groups/${id}/delete`, {}, account),
  agent: (account: string) => request<AgentWork>("/api/agent", undefined, account),
  /** what is only a change in the database is done at once, and may fail there */
  answerRequest: (account: string, id: number, approve: boolean) =>
    request<{ status: AgentRequest["status"]; result?: string }>(`/api/requests/${id}`, { approve }, account),
  /** the address of the file of a request that waits; the browser downloads it itself */
  fileOf: (r: AgentRequest) => `/api/requests/${r.id}/file`,
  /** without `sure` the server refuses what would delete stored data (409); pending: the collector does it in Telegram within seconds */
  undoChange: (account: string, id: number, sure: boolean, cancel?: boolean) =>
    request<{ pending?: boolean } & SightChanged>(`/api/journal/${id}/undo`, { ...(sure && { sure }), cancel }, account),
  apps: () => request<Apps>("/api/apps"),
  /** `query` is what the app has sent the browser with, as it is */
  askApp: (query: string) => request<AppQuestion>("/api/apps/ask", { query }),
  /** `to` takes the browser back to the app, with either answer */
  answerApp: (id: string, allow: boolean) => request<{ to: string }>("/api/apps/answer", { id, allow }),
  revokeApp: (id: number) => request(`/api/apps/${id}/revoke`, {}),
  decisions: async (account: string) => (await request<{ decisions: Decision[] }>("/api/decisions", undefined, account)).decisions,
  saveDecision: (account: string, id: number, change: DecisionChange) => request(`/api/decisions/${id}`, change, account),
  settings: (account: string) => request<Settings & { writes: WritesLevel }>("/api/settings", undefined, account),
  /** without `sure` the server refuses what would delete stored messages or files (409) */
  saveSettings: (account: string, values: Record<string, SettingValue>, sure: boolean) => request("/api/settings", { values, sure }, account),
  saveWrites: (account: string, level: WritesLevel, cancel?: boolean) => request("/api/writes", { level, cancel }, account),
  saveKey: (account: string, name: string, value: string | null) => request("/api/keys", { name, value }, account),
  signIn: {
    start: (accountId: number | null) => request<SignInView & { id: string }>("/api/connect/start", { account_id: accountId }),
    state: (id: string) => request<SignInView>("/api/connect/state", { id }),
    answer: (step: "phone" | "code" | "password", id: string, value: string) =>
      request<SignInView>(`/api/connect/${step}`, { id, value }),
    cancel: (id: string) => request("/api/connect/cancel", { id }),
    /** for a page that is going away: the browser sends it after the page is gone */
    cancelOnLeave: (id: string) =>
      navigator.sendBeacon("/api/connect/cancel", new Blob([JSON.stringify({ id })], { type: "application/json" })),
  },
}

/** Did the server say no, or was its answer lost on the way. */
export const answered = (e: unknown) => e instanceof ApiError && !e.lost

/** The server asks before it deletes stored data or lets agents do more: the same request with `sure` is the yes. */
export const asksFirst = (e: unknown) => e instanceof ApiError && e.status === 409 && e.data.sure === true

/** Whether what it asks about is deleted for good. */
export const deletes = (e: unknown) => e instanceof ApiError && e.data.deletes === true

export const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e))
