// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { Activity, useEffect, useLayoutEffect } from "react"
import { toast } from "sonner"
import { Toaster } from "@/components/ui/sonner"
import { AccountsPage } from "@/features/accounts/accounts-page"
import { useAccounts } from "@/features/accounts/use-accounts"
import { AgentPage } from "@/features/agent/agent-page"
import { useWaiting } from "@/features/agent/use-agent"
import { ChatsPage } from "@/features/chats/chats-page"
import { useChatActions } from "@/features/chats/use-chat-actions"
import { DecisionsPage } from "@/features/decisions/decisions-page"
import { PeoplePage } from "@/features/people/people-page"
import { SettingsPage } from "@/features/settings/settings-page"
import { AppShell } from "@/features/shell/app-shell"
import { titleOf, toTop, usePage } from "@/features/shell/use-page"
import { useRefresh } from "@/features/shell/use-refresh"
import { SignInDialog } from "@/features/signin/sign-in-dialog"
import { useSignIn } from "@/features/signin/use-sign-in"
import { needsLogin } from "@/features/status/health"
import { useStatus } from "@/features/status/use-status"
import { useIsMobile } from "@/hooks/use-mobile"
import { takeFlash } from "@/lib/account-url"

/** A message must not lie over the menu button, which on a phone is in the bar of the page, nor over the floating bar: after a
 *  failure its buttons are needed again. */
const BELOW_BAR = { top: "4.25rem" }, ABOVE_FLOATING = { bottom: "6rem" }

export function App() {
  const page = usePage()
  const isMobile = useIsMobile()   // the lower edge of a phone belongs to the bulk actions
  const accounts = useAccounts()
  const status = useStatus(accounts.current)
  const chatActions = useChatActions(accounts.current, needsLogin(status.data))
  const signIn = useSignIn()
  const waiting = useWaiting(accounts.current)
  const saving = chatActions.busy.size > 0
  useRefresh(page, saving)

  const title = titleOf(page, accounts.several ? accounts.own?.title : undefined)
  useEffect(() => { document.title = title }, [title])
  useLayoutEffect(() => { toTop(window) }, [page])

  useEffect(() => {
    const text = takeFlash()
    if (text) toast.success(text, { duration: 12_000 })
  }, [])

  return (
    <>
      <AppShell page={page} accounts={accounts} status={status} saving={saving} waiting={waiting} onConnect={() => signIn.open(null)}>
        {/* hidden, not thrown away: the view, the search and the selection wait for the way back */}
        <Activity mode={page === "chats" ? "visible" : "hidden"}>
          <ChatsPage accounts={accounts} status={status} actions={chatActions} onSignIn={signIn.open} />
        </Activity>
        {page === "accounts" && <AccountsPage accounts={accounts} onSignIn={signIn.open} />}
        <Activity mode={page === "agent" ? "visible" : "hidden"}>
          <AgentPage accounts={accounts} onConnect={() => signIn.open(null)} />
        </Activity>
        <Activity mode={page === "people" ? "visible" : "hidden"}>
          <PeoplePage accounts={accounts} onConnect={() => signIn.open(null)} />
        </Activity>
        <Activity mode={page === "decisions" ? "visible" : "hidden"}>
          <DecisionsPage accounts={accounts} onConnect={() => signIn.open(null)} />
        </Activity>
        {page === "settings" && <SettingsPage accounts={accounts} onConnect={() => signIn.open(null)} />}
      </AppShell>
      <SignInDialog window={signIn.window} isOpen={signIn.isOpen} onClose={signIn.close} />
      <Toaster position={isMobile ? "top-center" : "bottom-right"} offset={isMobile ? BELOW_BAR : ABOVE_FLOATING} mobileOffset={BELOW_BAR} closeButton />
    </>
  )
}
