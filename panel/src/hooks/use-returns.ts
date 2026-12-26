// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useEffect, useState } from "react"

/** How many times the page has come back in front of the owner. Another site can lay a window of its own over it and close that one at
    the first press of a double one: the second lands here. What it could confirm is settled (use-settled.ts) only for a given number. */
export function useReturns() {
  const [returns, setReturns] = useState(0)
  useEffect(() => {
    const back = () => setReturns((n) => n + 1)
    const events = ["focus", "pageshow"]   // pageshow: by the button Back, as it was left
    for (const event of events) window.addEventListener(event, back)
    return () => { for (const event of events) window.removeEventListener(event, back) }
  }, [])
  return returns
}
