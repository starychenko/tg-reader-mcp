// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient, type QueryClient } from "@tanstack/react-query"
import { useEffect, useState } from "react"
import { toast } from "sonner"
import { leaveFlash, openAccount, takeFlash } from "@/lib/account-url"
import { api, type Account } from "@/lib/api"
import { tr } from "@/lib/lang"
import { useReturnFocus } from "@/lib/return-focus"
import { connectedText } from "./done"
import { SignIn } from "./sign-in"

export interface SignInWindow { signIn: SignIn; key: number; onCloseAutoFocus: (e: Event) => void }

/** The window is gone, the sign-in may still succeed: its account is looked at a few times. Only a few, because it may be refused
    too, and not the lists: those wait for a hand in their rows (use-refresh.ts). */
export function closedWhileSaving(client: QueryClient, of: Account | null) {
  toast.info(of
    ? tr("The sign-in is still being completed, the state of the account will update within a minute", "Вхід ще приймається, стан акаунта оновиться за хвилину")
    : tr("If the sign-in has gone through, the account will appear in the list within a minute",
      "Якщо вхід уже завершився, акаунт зʼявиться у списку за хвилину"))
  for (const seconds of [3, 8, 15, 30]) setTimeout(() => {
    for (const key of ["accounts", "status"]) void client.invalidateQueries({ queryKey: [key] })
  }, seconds * 1000)
}

/** The window that signs in to Telegram: one for the whole panel, opened from the switcher, a card or an alert. */
export function useSignIn() {
  const client = useQueryClient()
  const focus = useReturnFocus()
  const [now, setNow] = useState<{ signIn: SignIn; key: number; open: boolean } | null>(null)

  const readAccounts = async () => {
    await client.cancelQueries({ queryKey: ["accounts"] })   // an answer asked for earlier must not hide the new account
    const list = await api.accounts()
    client.setQueryData(["accounts"], list)
    return list
  }
  const openChats = (account: Account) => {
    leaveFlash(connectedText(account))
    openAccount(account.id, "#chats")
  }
  const open = (of: Account | null) => {
    focus.remember()
    const signIn = new SignIn(of, { api: api.signIn, accounts: readAccounts, open: openChats })
    setNow((was) => ({ signIn, key: (was?.key ?? 0) + 1, open: true }))
  }
  const close = () => {
    if (!now?.open) return
    const signedIn = now.signIn.get().step === "done"
    if (now.signIn.close()) closedWhileSaving(client, now.signIn.of)
    setNow({ ...now, open: false })
    if (!signedIn) return
    if (takeFlash()) window.stop()   // the page it was left for is not open yet, or was refused: stay on this one
    void client.invalidateQueries()
  }

  const active = now?.open ? now.signIn : null
  useEffect(() => {
    if (!active) return
    const leave = () => {
      // the browser may keep the page as it is for "back": nothing typed stays in it
      for (const input of document.querySelectorAll<HTMLInputElement>("[data-secret]")) input.value = ""
      active.leave()
      setNow((was) => was && { ...was, open: false })
    }
    window.addEventListener("pagehide", leave)
    return () => window.removeEventListener("pagehide", leave)
  }, [active])

  const window_: SignInWindow | null = now && { signIn: now.signIn, key: now.key, onCloseAutoFocus: focus.onCloseAutoFocus }
  return { window: window_, isOpen: !!now?.open, open, close }
}
