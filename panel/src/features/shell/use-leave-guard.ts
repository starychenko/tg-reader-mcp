// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useEffect, useRef, useState } from "react"
import { pages, type Page } from "./use-page"

/** While `dirty`, leaving the page asks first: another page of the panel through `to`, another address or account through the browser. */
export function useLeaveGuard(dirty: boolean, onAsk: () => void) {
  const [to, setTo] = useState<Page | null>(null)
  const ask = useRef(onAsk)
  useEffect(() => { ask.current = onAsk })
  useEffect(() => {
    if (!dirty) return
    const free = pages().guard((page) => { ask.current(); setTo(page) })
    const unload = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener("beforeunload", unload)
    return () => { free(); window.removeEventListener("beforeunload", unload); setTo(null) }   // saved meanwhile: nothing to ask about
  }, [dirty])
  return { asking: to != null, stay: () => setTo(null), leave: () => { if (to) pages().go(to) } }
}
