// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useEffect, useState } from "react"

/** False for a moment after `what` stands on the page has changed, and after the page has opened: a press meant for the button that
    was under the pointer must not land on the one that is there now. */
export function useSettled(what: string, ms = 700) {
  const [settled, setSettled] = useState<string | null>(null)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(what), ms)
    return () => { clearTimeout(timer); setSettled(null) }   // also when Activity hides the page
  }, [what, ms])
  return settled === what
}
