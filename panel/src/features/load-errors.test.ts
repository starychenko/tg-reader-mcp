// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { hashKey, QueryClient, QueryClientProvider, QueryObserver, type QueryObserverOptions } from "@tanstack/react-query"
import { createElement, isValidElement, type ComponentProps, type ReactElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { afterEach, beforeEach, expect, it, vi } from "vitest"
import { BusyButton } from "@/components/busy-button"
import { AccountsPage } from "@/features/accounts/accounts-page"
import { useAccounts, type AccountsState } from "@/features/accounts/use-accounts"
import { AgentPage } from "@/features/agent/agent-page"
import { ChatsPage } from "@/features/chats/chats-page"
import type { ChatActions } from "@/features/chats/use-chat-actions"
import { DecisionsPage } from "@/features/decisions/decisions-page"
import { PeoplePage } from "@/features/people/people-page"
import { SettingsPage } from "@/features/settings/settings-page"
import { useStatus, type StatusQuery } from "@/features/status/use-status"

// As in saving-forms.test.ts: the state lives outside, and every look at a page is a new drawing.
const page = vi.hoisted(() => ({ state: [] as unknown[], at: 0, error: undefined as unknown, ask: undefined as unknown }))
vi.mock("react", async (original) => ({
  ...await original<typeof import("react")>(),
  useState: (first: unknown) => {
    const i = page.at++
    if (!(i in page.state)) page.state[i] = typeof first === "function" ? (first as () => unknown)() : first
    return [page.state[i], (next: unknown) => { page.state[i] = typeof next === "function" ? (next as (now: unknown) => unknown)(page.state[i]) : next }]
  },
}))
vi.mock(import("@tanstack/react-query"), async (original) => ({ ...await original(), useQuery: ((options: unknown) => (page.ask as (o: unknown) => unknown)(options)) as never }))
vi.mock(import("@/components/load-error"), async (original) => {
  const { LoadError } = await original()
  return { LoadError: (props) => { page.error = LoadError(props); return page.error as ReactElement } }
})
vi.mock("@/components/page", () => ({ Page: ({ children }: { children: ReactNode }) => children }))
vi.mock("@/features/chats/page-alerts", () => ({ PageAlerts: () => null }))
vi.mock("@/features/status/status-cards", () => ({ StatusCards: () => null }))

const nothing = vi.fn()
const PAGES: Record<string, (accounts: AccountsState, status: StatusQuery) => ReactNode> = {
  accounts: (accounts) => createElement(AccountsPage, { accounts, onSignIn: nothing }),
  chats: (accounts, status) => createElement(ChatsPage, { accounts, status, actions: { busy: new Map() } as unknown as ChatActions, onSignIn: nothing }),
  people: (accounts) => createElement(PeoplePage, { accounts, onConnect: nothing }),
  settings: (accounts) => createElement(SettingsPage, { accounts, onConnect: nothing }),
  agent: (accounts) => createElement(AgentPage, { accounts, onConnect: nothing }),
  decisions: (accounts) => createElement(DecisionsPage, { accounts, onConnect: nothing }),
}
const DATA: Record<string, unknown> = {
  accounts: [{ id: 1, title: "Робочий" }], status: {}, chats: { chats: [], sight: { only: false, folders: [], all: [] } }, people: { people: [], groups: [] },
  agent: { requests: [], journal: [] }, apps: { on: true, url: "https://mcp.example.com/mcp", apps: [] }, decisions: { decisions: [] },
  settings: { groups: [], folders: [], used: {}, keys: [{ name: "openai", title: "OpenAI", hint: null, status: null }] },
}

let client: QueryClient, broken: string, held: boolean, asked: string[], stops: (() => void)[]
beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false, networkMode: "always" } } })
  Object.assign(page, { state: [] })
  held = false; asked = []; stops = []
  // the queries of the library itself, which live from drawing to drawing as those of a page do
  const queries = new Map<string, QueryObserver>()
  page.ask = (options: QueryObserverOptions) => {
    const key = hashKey(options.queryKey), known = queries.get(key), query = known ?? new QueryObserver(client, options)
    if (!known) { queries.set(key, query); stops.push(query.subscribe(() => {})) }
    return query.getCurrentResult()
  }
  vi.stubGlobal("fetch", async (url: string) => {
    const name = url.split(/[/?]/)[2]!
    asked.push(name)
    if (held) await new Promise(() => {})
    return name === broken ? Response.json({ error: "база не відповідає" }, { status: 503 }) : Response.json(DATA[name])
  })
})
afterEach(() => { for (const stop of stops) stop(); vi.unstubAllGlobals() })

type Props = Record<string, unknown> & { children?: ReactNode }
function buttonOf(node: ReactNode): ReactElement<Props> | undefined {
  if (Array.isArray(node)) return (node as ReactNode[]).map(buttonOf).find(Boolean)
  if (!isValidElement<Props>(node)) return undefined
  return typeof node.props.onClick === "function" ? node : buttonOf(node.props.children)
}

/** The page as it is now: its markup, and what the browser gets for the button of the notice. */
function draw(name: string) {
  const App = () => { const accounts = useAccounts(); return PAGES[name]!(accounts, useStatus(accounts.current)) }
  Object.assign(page, { at: 0, error: undefined })
  const html = renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(App)))
  const button = buttonOf(page.error as ReactNode)
  return { html, button: button?.type === BusyButton ? BusyButton(button.props as unknown as ComponentProps<typeof BusyButton>).props : button?.props }
}
/** What is on the page once everything asked for is answered. */
const settled = (name: string) => vi.waitFor(() => { draw(name); expect(client.isFetching()).toBe(0); return draw(name) })

it.each([
  ["accounts", "accounts", ""], ["chats", "accounts", ""], ["people", "accounts", ""], ["settings", "accounts", ""],
  ["agent", "accounts", ""], ["decisions", "accounts", ""], ["agent", "agent", "?account=1"], ["agent", "apps", "?account=1"], ["decisions", "decisions", "?account=1"],
  ["chats", "chats", "?account=1"], ["chats", "status", "?account=1"], ["people", "people", "?account=1"], ["settings", "settings", "?account=1"],
])("keeps the notice and the keyboard on its button while it asks again: the page %s without %s", async (name, without, search) => {
  broken = without
  vi.stubGlobal("location", { search })
  const { html, button } = await settled(name)
  expect(html).toContain("база не відповідає")
  expect([button["aria-disabled"], button.disabled]).toEqual([false, undefined])
  held = true; asked = []
  button.onClick()
  await vi.waitFor(() => expect(asked).toContain(without))
  const again = draw(name), n = asked.length
  expect(again.html).toContain("база не відповідає")
  expect([again.button["aria-disabled"], again.button.disabled]).toEqual([true, undefined])   // a disabled one would lose the focus
  again.button.onClick({ preventDefault: nothing })
  await new Promise((r) => setTimeout(r))
  expect(asked).toHaveLength(n)
})

it("keeps a pasted key while the accounts that did not load are asked for again", async () => {
  broken = "accounts"
  vi.stubGlobal("location", { search: "?account=1" })
  expect((await settled("settings")).html).toContain('id="k-openai"')
  held = true; asked = []
  void client.invalidateQueries()   // each minute
  await vi.waitFor(() => expect(asked).toContain("accounts"))
  expect(draw("settings").html).toContain('id="k-openai"')   // the key stands in the input alone and would go with it
})
