import path from "node:path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vitest/config"
import { cspStyles } from "./build/csp-styles.ts"

const src = (p: string) => path.resolve(import.meta.dirname, "src", p)

// A running panel for `npm run dev` and `npm run preview`. It accepts changes only from its own page: the Origin is its own.
const backend = process.env.PANEL_BACKEND ?? "http://localhost:8765"
const proxy = { "/api": { target: backend, changeOrigin: true, headers: { Origin: backend } } }

// The headers of reader/admin.py, so that `npm run preview` shows what the CSP would block.
const CSP = "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; connect-src 'self'; "
  + "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"

export default defineConfig({
  plugins: [react(), tailwindcss(), cspStyles()],
  resolve: { alias: { "@": src("."), "react-style-singleton": src("lib/style-singleton.ts") } },
  // fonts as files, not data: addresses the CSP blocks; one chunk needs no preloading
  build: { assetsInlineLimit: 0, modulePreload: false, chunkSizeWarningLimit: 800 },
  server: { proxy },
  preview: { proxy, headers: { "Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer" } },
  test: { include: ["src/**/*.test.ts"] },
})
