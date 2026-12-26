// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Plugin } from "vite"

// The panel's CSP has style-src 'self' and no nonce, so nothing may add a <style> element at run time. Three libraries
// do: react-style-singleton is replaced by an alias (src/lib/style-singleton.ts), the other two are cut here and their
// rules are ordinary CSS of src/index.css. If an update moves the code, the build stops instead of the page breaking.
const CUTS = [
  { file: /[\\/]sonner[\\/]dist[\\/]index\.mjs$/, what: /^__insertCSS\(".*"\);?$/m, by: "" },
  {
    file: /[\\/]@radix-ui[\\/]react-select[\\/]dist[\\/]index\.mjs$/,
    what: /jsx\(\s*"style",\s*\{\s*dangerouslySetInnerHTML[\s\S]*?nonce\s*\}\s*\)/,
    by: "null",
  },
]
const LEFT = /["'`]style["'`],\s*\{\s*dangerouslySetInnerHTML/

export function cspStyles(): Plugin {
  return {
    name: "csp-styles",
    apply: "build",
    transform(code, id) {
      const cut = CUTS.find((c) => c.file.test(id.split("?")[0] ?? ""))
      if (!cut) return null
      if (!cut.what.test(code)) this.error(`${id}: the injected <style> is not where it was, see build/csp-styles.ts`)
      return { code: code.replace(cut.what, cut.by), map: null }
    },
    generateBundle(_options, bundle) {
      for (const chunk of Object.values(bundle))
        if (chunk.type === "chunk" && LEFT.test(chunk.code))
          this.error(`${chunk.fileName}: a component adds a <style> element, the CSP blocks it`)
    },
  }
}
