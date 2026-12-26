// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useSyncExternalStore } from "react"

export type Theme = "auto" | "light" | "dark"

declare global {
  interface Window {
    /** public/theme.js: runs before the first paint */
    panelTheme: { get(): Theme; set(theme: Theme): void; subscribe(listener: () => void): () => void }
  }
}

export function useTheme() {
  const theme = useSyncExternalStore(window.panelTheme.subscribe, window.panelTheme.get)
  return [theme, window.panelTheme.set] as const
}
