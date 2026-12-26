// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { LogInIcon, TriangleAlertIcon } from "lucide-react"
import { ToneDot } from "@/components/tone"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import type { AccountsState } from "@/features/accounts/use-accounts"
import { describeCollector } from "@/features/shell/collector-state"
import type { StatusQuery } from "@/features/status/use-status"
import type { Account } from "@/lib/api"
import { cn } from "@/lib/utils"

/** What the owner has to know before looking at the chats: the state on a phone, a lost session, the problems. */
export function PageAlerts({ accounts, status, onSignIn }: { accounts: AccountsState; status: StatusQuery; onSignIn: (of: Account) => void }) {
  const { tone, text } = describeCollector(status, accounts), s = status.data, own = accounts.own
  const lost = s?.session === "none" || s?.session === "revoked"
  // elsewhere the sidebar says it, but a narrow one shows a dot alone: too little for a collector that stands still
  const still = tone === "bad" && s && !status.error && !lost
  return (
    <>
      <p className={cn("-mt-3 flex items-center gap-2 text-sm", !still && "md:hidden")}><ToneDot tone={tone} />{text}</p>
      {lost && own && (
        <Alert className="border-destructive/40">
          <TriangleAlertIcon className="text-destructive!" />
          <AlertTitle>Потрібен новий вхід</AlertTitle>
          <AlertDescription>
            <p>{s.session === "none"   // also an account that has never signed in, and one whose session cannot be read
              ? "Цей акаунт не увійшов у Telegram, повідомлення не зберігаються."
              : "Telegram завершив сесію цього акаунта, нові повідомлення не зберігаються."}</p>
            <Button size="sm" className="mt-2" onClick={() => onSignIn(own)}><LogInIcon /> Увійти знову</Button>
          </AlertDescription>
        </Alert>
      )}
      {!!s?.problems.length && (
        <Alert className="border-warning/40">
          <TriangleAlertIcon className="text-warning!" />
          <AlertTitle>{s.problems.length > 1 ? `Проблеми: ${s.problems.length}` : "Є проблема"}</AlertTitle>
          <AlertDescription><ul className="space-y-1 wrap-anywhere">{s.problems.map((p) => <li key={p}>{p}</li>)}</ul></AlertDescription>
        </Alert>
      )}
    </>
  )
}
