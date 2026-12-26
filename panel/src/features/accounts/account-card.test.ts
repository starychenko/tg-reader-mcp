// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import type { Account } from "@/lib/api"
import { AccountCard } from "./account-card"

it("says where the title is from, and does not call it a name of Telegram before the first sign-in", () => {
  const about = (title: string, name: string) => {
    const account = { id: 1, title, name, label: "", session: "ok", session_at: null, heartbeat: null, messages: 0 } satisfies Account
    return /<p[^>]*>([^<]*)<\/p>/.exec(renderToStaticMarkup(createElement(AccountCard, { account, current: true, onRename: vi.fn(), onSignIn: vi.fn() })))?.[1]
  }
  expect(about("Олена", "Олена")).toBe("імʼя з Telegram")
  expect(about("Робочий", "Олена")).toBe("у Telegram: Олена")
  expect([about("акаунт 1", ""), about("Робочий", "")]).toEqual(["імʼя в Telegram ще невідоме", "імʼя в Telegram ще невідоме"])
})
