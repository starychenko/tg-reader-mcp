// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { afterEach, expect, it, vi } from "vitest"
import { App } from "./app"
import { useChatActions } from "./features/chats/use-chat-actions"

vi.mock(import("./features/chats/use-chat-actions"), async (original) => ({ useChatActions: vi.fn((await original()).useChatActions) }))
// these ask the window, and there is none here
vi.mock("@/hooks/use-mobile", () => ({ useIsMobile: () => false }))
vi.mock("@/lib/theme", () => ({ useTheme: () => ["auto", vi.fn()] }))
vi.mock(import("@/features/shell/use-page"), async (original) => ({ ...await original(), usePage: () => "people" }))

afterEach(() => { vi.unstubAllGlobals() })

/** The whole panel, on the page of people that did not load. */
async function draw(session: string) {
  vi.stubGlobal("location", { search: "?account=1" })
  vi.stubGlobal("window", { innerWidth: 1440 })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, retryOnMount: false, staleTime: Infinity, networkMode: "always" } } })
  client.setQueryData(["accounts"], [{ id: 1, title: "Робочий", session }])
  client.setQueryData(["status", "1"], { session, problems: [] })
  await client.prefetchQuery({ queryKey: ["people", "1"], queryFn: () => Promise.reject(new Error("база не відповідає")) })
  return renderToStaticMarkup(createElement(QueryClientProvider, { client }, createElement(App)))
}

/** The elements around a text, the nearest first: the tag of each and where it opens. */
function around(html: string, text: string) {
  const open: { tag: string; at: number }[] = []
  for (const { 0: tag, index: at } of html.slice(0, html.indexOf(text)).matchAll(/<[^>]+>/g)) {
    if (tag.startsWith("</")) open.pop(); else if (!tag.endsWith("/>")) open.push({ tag, at })
  }
  return open.reverse()
}

it("has a place for the keyboard between the bar of a page and the notice that goes away with its button", async () => {
  const html = await draw("ok"), outside = around(html, "Спробувати ще раз")
  const place = outside.find(({ tag }) => tag.includes('tabindex="-1"'))   // LoadError looks for the same
  expect(outside.map(({ tag }) => /\w+/.exec(tag)![0])).toContain("main")
  expect(place!.at).toBeGreaterThan(html.indexOf("</header>"))
})

it("tells what is done with chats that the account waits for a login", async () => {
  await draw("none")
  expect(useChatActions).toHaveBeenLastCalledWith("1", true)
  await draw("ok")
  expect(useChatActions).toHaveBeenLastCalledWith("1", false)
})

it("names its author on every page: NOTICE keeps this line in a fork too", async () => {
  const html = await draw("ok")
  expect(html.replace(/<[^>]+>/g, "")).toContain("© 2026 Yevhenii Starychenko")
  expect(html).toContain('href="https://github.com/starychenko/tg-reader-mcp"')
  expect(html).toMatch(/<a [^>]*aria-label="© 2026 Yevhenii Starychenko"/)   // the menu that is narrow
})
