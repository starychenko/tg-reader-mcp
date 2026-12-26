// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useEffect } from "react"

// Stands in for react-style-singleton (the scroll lock of dialogs and menus). The original adds a <style> element, which
// the CSP blocks; a constructed sheet is not an inline style and needs no nonce.
export function stylesheetSingleton() {
  let users = 0
  let sheet: CSSStyleSheet | null = null
  return {
    add(css: string) {
      if (users++) return
      sheet = new CSSStyleSheet()
      sheet.replaceSync(css)
      document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet]
    },
    remove() {
      if (--users) return
      document.adoptedStyleSheets = document.adoptedStyleSheets.filter((s) => s !== sheet)
      sheet = null
    },
  }
}

export function styleHookSingleton() {
  const sheet = stylesheetSingleton()
  return function useStyle(styles: string, dynamic?: boolean) {
    // as in the original: without `dynamic` the first styles stay
    // eslint-disable-next-line react-hooks/exhaustive-deps
    useEffect(() => { sheet.add(styles); return () => sheet.remove() }, [styles && dynamic])
  }
}

export function styleSingleton() {
  const useStyle = styleHookSingleton()
  return function Sheet({ styles, dynamic }: { styles: string; dynamic?: boolean }) {
    useStyle(styles, dynamic)
    return null
  }
}
