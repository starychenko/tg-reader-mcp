// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useCallback, useState } from "react"

/** Is the element at least `min` px wide: by its own width, whatever the sidebar takes. It may come and go with what the page shows. */
export function useWide(min: number) {
  const [wide, setWide] = useState(false)
  const watch = useCallback((el: HTMLDivElement | null) => {
    if (!el) return
    const measure = () => { if (el.clientWidth) setWide(el.clientWidth >= min) }   // 0: the page is hidden
    measure()
    const observer = new ResizeObserver(measure)
    observer.observe(el)
    return () => observer.disconnect()
  }, [min])
  return [watch, wide] as const
}
