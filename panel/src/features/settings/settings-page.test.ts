// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { createElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import type { Question } from "@/components/confirm-dialog"
import type { AccountsState } from "@/features/accounts/use-accounts"
import { SettingsPage } from "./settings-page"

const page = vi.hoisted(() => ({ edit: {}, asked: [] as (string | undefined)[] }))
vi.mock("./use-draft", () => ({ useDraft: () => ({ changes: { n: 0 }, draft: {}, refused: null, ...page.edit }) }))
vi.mock("@/features/shell/use-leave-guard", () => ({ useLeaveGuard: (dirty: boolean) => ({ asking: dirty }) }))
vi.mock("@/components/page", () => ({ Page: ({ children }: { children: ReactNode }) => children }))
vi.mock("@/components/confirm-dialog", () => ({ ConfirmDialog: ({ open, question }: { open: boolean; question: Question | null }) => { if (open) page.asked.push(question?.title); return null } }))

/** What the page asks when it is left. */
function leave(edit: object) {
  Object.assign(page, { edit, asked: [] })
  renderToStaticMarkup(createElement(QueryClientProvider, { client: new QueryClient() }, createElement(SettingsPage, { accounts: { current: "1" } as AccountsState, onConnect: vi.fn() })))
  return page.asked
}

it("asks before it is left while something may be lost, or be saved without the owner knowing", () => {
  expect(leave({})).toEqual([])
  expect(leave({ unsure: true })).toEqual(["Піти, не дочекавшись відповіді?"])
  expect(leave({ lost: true })).toEqual(["Піти без збереження?"])
  expect(leave({ changes: { n: 1 } })).toEqual(["Піти, не чекаючи?"])   // all of it is on its way
})
