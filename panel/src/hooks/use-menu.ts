// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useEffect, useState } from "react"

/** For a menu on a page: closes it with the page, which is hidden, not gone, and would come back with the menu open. */
export function useMenu() {
  const [open, onOpenChange] = useState(false)
  useEffect(() => () => onOpenChange(false), [])
  return { open, onOpenChange }
}
