// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useRef } from "react"

/** For a window opened by code, without a Trigger of its own: gives the focus back to what opened it, or to `instead` when that
    is gone with what the window did. */
export function useReturnFocus(instead?: () => HTMLElement | null | undefined) {
  const opener = useRef<HTMLElement | null>(null)
  return {
    remember() {
      const now = document.activeElement as HTMLElement | null
      // an item of a menu is gone by then: its menu names the button that opened it
      const menu = now?.closest("[role=menu]")?.getAttribute("aria-labelledby")
      opener.current = menu ? document.getElementById(menu) : now
    },
    onCloseAutoFocus(e: Event) {
      e.preventDefault()
      const to = opener.current?.isConnected && opener.current !== document.body ? opener.current : instead?.() ?? document.querySelector<HTMLElement>("main")
      to?.focus({ preventScroll: true })
    },
  }
}
