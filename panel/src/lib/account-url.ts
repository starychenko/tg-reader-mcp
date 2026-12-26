// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
// The account of a browser tab stands in its address (?account=<id>), so two tabs may show two accounts. Another account
// is another load of the page: an answer meant for the previous one has nowhere to be drawn.

export const accountOf = (search: string) => new URLSearchParams(search).get("account")

export function withAccount(href: string, id: string | number, hash?: string) {
  const url = new URL(href)
  url.searchParams.set("account", String(id))
  if (hash != null) url.hash = hash
  return url.href
}

/** Do the two addresses differ only after "#"? Going from one to the other does not load the page. */
export const sameDocument = (a: string, b: string) => a.split("#")[0] === b.split("#")[0]

export function openAccount(id: string | number, hash?: string) {
  const to = withAccount(location.href, id, hash)
  if (sameDocument(to, location.href)) {
    history.replaceState(history.state, "", to)
    location.reload()
  } else location.assign(to)
}

const FLASH = "flash"

/** A message to show after the next load of the page. False: it cannot be kept. */
export function leaveFlash(text: string) {
  try { sessionStorage.setItem(FLASH, text); return true } catch { return false }
}

export function takeFlash() {
  try { const text = sessionStorage.getItem(FLASH); sessionStorage.removeItem(FLASH); return text } catch { return null }
}
