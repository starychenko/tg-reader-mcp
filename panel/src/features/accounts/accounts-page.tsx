// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { PlusIcon } from "lucide-react"
import { useEffect, useState } from "react"
import { LoadError } from "@/components/load-error"
import { Page } from "@/components/page"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import type { Account } from "@/lib/api"
import { tr } from "@/lib/lang"
import { useReturnFocus } from "@/lib/return-focus"
import { AccountCard } from "./account-card"
import { RenameDialog } from "./rename-dialog"
import type { AccountsState } from "./use-accounts"

export function AccountsPage({ accounts, onSignIn }: { accounts: AccountsState; onSignIn: (of: Account | null) => void }) {
  const { list, current, error, refetch } = accounts
  const [renaming, setRenaming] = useState<{ account: Account; key: number; open: boolean } | null>(null)
  const focus = useReturnFocus()
  useEffect(() => { void refetch() }, [refetch])   // the list lives in App: opening this page alone asks for nothing

  const rename = (account: Account) => {
    focus.remember()
    setRenaming((was) => ({ account, key: (was?.key ?? 0) + 1, open: true }))
  }
  const close = (key: number) => setRenaming((now) => (now?.key === key ? { ...now, open: false } : now))

  return (
    <Page title={tr("Accounts", "Акаунти")}
      about={tr("Telegram accounts whose chats this service reads. The agent sees the name and picks an account by it.",
        "Акаунти Telegram, чати яких читає сервіс. Назву бачить агент: за нею він вибирає акаунт.")}
      action={(
        <Button size="sm" onClick={() => onSignIn(null)}>
          <PlusIcon />
          <span>{tr(<>Connect<span className="max-sm:sr-only"> an account</span></>, <>Підключити<span className="max-sm:sr-only"> акаунт</span></>)}</span>
        </Button>
      )}>
      {error && <LoadError title={tr("Could not load the list", "Не вдалося отримати список")} text={error.message} onRetry={refetch} busy={accounts.fetching} />}
      <div className="grid gap-3 @2xl:grid-cols-2 @2xl:gap-4 @6xl:grid-cols-3" aria-busy={!list && !error}>
        {list?.map((a) => <AccountCard key={a.id} account={a} current={String(a.id) === current} onRename={() => rename(a)} onSignIn={() => onSignIn(a)} />)}
        {!list && !error && [0, 1].map((i) => <Skeleton key={i} className="h-47 rounded-xl" />)}
        {list && (
          <button type="button" onClick={() => onSignIn(null)}
            className="group flex min-h-32 flex-col items-center justify-center gap-1 rounded-xl border border-dashed border-input p-5 text-center transition-colors outline-none hover:bg-accent/50 focus-visible:ring-[3px] focus-visible:ring-ring">
            <span className="mb-2 flex size-10 items-center justify-center rounded-md bg-secondary"><PlusIcon className="size-5" /></span>
            <span className="text-sm font-medium">{tr("Connect an account", "Підключити акаунт")}</span>
            <span className="text-sm text-balance text-muted-foreground">
              {tr("Scan a QR code with your phone or enter your number", "QR-кодом з телефону або за номером")}
            </span>
          </button>
        )}
      </div>
      {renaming && (
        <RenameDialog key={renaming.key} account={renaming.account} open={renaming.open} onClose={() => close(renaming.key)}
          onCloseAutoFocus={focus.onCloseAutoFocus} />
      )}
    </Page>
  )
}
