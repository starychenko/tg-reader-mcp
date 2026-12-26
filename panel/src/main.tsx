// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { StrictMode } from "react"
import { createRoot } from "react-dom/client"
import { App } from "./app"
import { ConnectPage } from "./features/apps/connect-page"
import "./index.css"

// The page itself decides when to ask again (use-refresh.ts): no request repeats behind the owner's back.
const client = new QueryClient({
  defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false, refetchOnReconnect: false, networkMode: "always", staleTime: 10_000 } },
})

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={client}>{location.pathname === "/oauth/authorize" ? <ConnectPage /> : <App />}</QueryClientProvider>
  </StrictMode>,
)
