// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { LogInIcon, PencilIcon } from "lucide-react"
import { ToneBadge } from "@/components/tone"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardFooter, CardHeader } from "@/components/ui/card"
import { STATE_TEXT, STATE_TONE, stateOf } from "@/features/status/health"
import type { Account } from "@/lib/api"
import { count, moment } from "@/lib/format"
import { tr } from "@/lib/lang"
import { AccountAvatar } from "./account-avatar"

const Fact = ({ name, value }: { name: string; value: string }) => (
  <div className="min-w-0">
    <dt className="text-xs text-muted-foreground">{name}</dt>
    <dd className="mt-0.5 text-sm font-medium tabular-nums">{value}</dd>
  </div>
)

export function AccountCard({ account: a, current, onRename, onSignIn }: { account: Account; current: boolean; onRename: () => void; onSignIn: () => void }) {
  const state = stateOf(a)
  return (
    <Card className="gap-4 py-5 shadow-none">
      <CardHeader className="flex items-start gap-3 px-5">
        <AccountAvatar title={a.title} current={current} size="lg" />
        <div className="min-w-0 flex-1">
          <h2 className="leading-snug font-semibold break-words">{a.title}</h2>
          <p className="text-sm break-words text-muted-foreground">
            {!a.name ? tr("name in Telegram not known yet", "імʼя в Telegram ще невідоме")
              : a.name !== a.title ? tr(`in Telegram: ${a.name}`, `у Telegram: ${a.name}`) : tr("name from Telegram", "імʼя з Telegram")}
          </p>
        </div>
        <ToneBadge tone={STATE_TONE[state]}>{STATE_TEXT[state]}</ToneBadge>
      </CardHeader>
      <CardContent className="px-5">
        <dl className="grid grid-cols-2 gap-4">
          <Fact name={tr("Last activity", "Остання активність")} value={moment(a.heartbeat)} />
          <Fact name={tr("Messages saved", "Збережено повідомлень")} value={count(a.messages)} />
        </dl>
      </CardContent>
      <CardFooter className="mt-auto flex-wrap gap-2 px-5">
        <Button variant={state === "login" ? "default" : "outline"} size="sm" onClick={onSignIn}
          aria-label={tr(`Sign in again: ${a.title}`, `Увійти знову: ${a.title}`)}>
          <LogInIcon /> {tr("Sign in again", "Увійти знову")}
        </Button>
        <Button variant="ghost" size="sm" onClick={onRename} aria-label={tr(`Rename: ${a.title}`, `Перейменувати: ${a.title}`)}>
          <PencilIcon /> {tr("Rename", "Перейменувати")}
        </Button>
      </CardFooter>
    </Card>
  )
}
