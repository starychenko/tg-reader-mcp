// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useEffect, useRef } from "react"

/** Is the window (or the page) still there to show a late answer: false once it is closed, left or hidden with its page. */
export function useShown(open = true) {
  const shown = useRef(false)
  useEffect(() => {
    shown.current = open
    return () => { shown.current = false }   // the only thing that runs when Activity hides a page
  }, [open])
  return shown
}
