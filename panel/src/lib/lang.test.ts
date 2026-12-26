// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { afterEach, expect, it, vi } from "vitest"

afterEach(() => { vi.unstubAllGlobals(); vi.resetModules() })

/** What a page that came with this <html lang> says. */
async function says(lang?: string) {
  vi.resetModules()
  if (lang != null) vi.stubGlobal("document", { documentElement: { lang } })
  const { locale, tr } = await import("./lang")
  return [locale, tr("Chats", "Чати")]
}

it("speaks the language the server has written into the page", async () => {
  expect(await says("en")).toEqual(["en-GB", "Chats"])
  expect(await says("uk")).toEqual(["uk-UA", "Чати"])
})

it("speaks Ukrainian without a page: so do the other tests", async () => {
  expect(await says()).toEqual(["uk-UA", "Чати"])
})
