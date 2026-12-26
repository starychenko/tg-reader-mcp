// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { CircleCheckIcon } from "lucide-react"
import { useEffect, useState } from "react"
import { LoadError } from "@/components/load-error"
import { Page } from "@/components/page"
import { RefreshButton } from "@/components/refresh-button"
import { Skeleton } from "@/components/ui/skeleton"
import { Count } from "@/components/view-switch"
import { AppsSection } from "@/features/apps/apps-section"
import { NoAccount } from "@/features/accounts/no-account"
import type { AccountsState } from "@/features/accounts/use-accounts"
import { useAnswer } from "@/hooks/use-answer"
import { useReturns } from "@/hooks/use-returns"
import { useSettled } from "@/hooks/use-settled"
import { api, type AgentRequest } from "@/lib/api"
import { keepFocus } from "@/lib/keep-focus"
import { tr } from "@/lib/lang"
import { Heading } from "./agent-parts"
import { AnsweredList } from "./answered-list"
import { JournalSection } from "./journal-section"
import { cardId, RequestCard } from "./request-card"
import { answeredOf, cardsOf, isOpen } from "./requests"
import { useAgent } from "./use-agent"
import { useAgentActions } from "./use-agent-actions"

const NOBODY: ReadonlySet<number> = new Set()

export function AgentPage({ accounts, onConnect }: { accounts: AccountsState; onConnect: () => void }) {
  const account = accounts.current, actions = useAgentActions(account)
  const { data, error, refetch } = useAgent(account)
  const apps = useAnswer({ queryKey: ["apps"], queryFn: api.apps })
  const [asking, setAsking] = useState(false)   // by hand: the page asks by itself every few seconds, and the button would never rest
  /** The requests that have waited here since the page was opened: they keep their places, answered or not. */
  const [held, setHeld] = useState(NOBODY)
  useEffect(() => () => setHeld(NOBODY), [])

  const cards = cardsOf(data?.requests ?? [], held), answered = answeredOf(data?.requests ?? [], held), open = cards.filter(isOpen).length
  if (cards.some((r) => !held.has(r.id))) setHeld(new Set(cards.map((r) => r.id)))
  const above = [useReturns(), ...cards.map((r) => [r.id, isOpen(r), r.status, r.result].join())].join(";")
  const cardsStill = !useSettled(above)
  // what the height of the apps depends on. In JSON: that there are none is not the same as that it is not known yet
  const woken = apps.data && JSON.stringify(apps.data.apps.map((a) => [a.id, a.subscriptions.map((s) => [s.chats.length, s.host, s.error])]))
  const rowsStill = !useSettled([above, !!error, answered.map((r) => r.id + r.status), woken, !!apps.error, data?.journal[0]?.id].join(";"))

  const answer = async (r: AgentRequest, approve: boolean) => {
    await actions.answer(r, approve)
    keepFocus(() => document.getElementById(cardId(r.id)))   // its own card, never the button of the next one
  }
  const failure = error ?? (account == null ? accounts.error : null)
  const retry = async () => {
    if (account == null) { accounts.refetch(); return }
    setAsking(true)
    await Promise.all([refetch(), apps.refetch()])
    setAsking(false)
  }
  const busy = account == null ? accounts.fetching : asking
  const connected = <AppsSection data={apps.data} error={apps.error} busy={apps.isFetching} onRetry={() => void apps.refetch()} />
  const notice = failure && (
    <LoadError title={tr("Could not load the data", "Не вдалося отримати дані")} text={failure.message} onRetry={() => void retry()} busy={busy} />
  )

  return (
    <Page title={tr("Agent", "Агент")}
      about={tr("What the agent asks you to allow and what has been changed.", "Що агент просить дозволити і що вже змінено.")}
      action={<RefreshButton onClick={() => void retry()} busy={busy} />}>
      {accounts.list && !accounts.own ? <div className="flex flex-col gap-8"><NoAccount list={accounts.list} onConnect={onConnect} />{connected /* what was saved is still open to them */}</div>
        : !data ? notice ?? <div aria-busy className="grid gap-3"><Skeleton className="h-6 w-36" /><Skeleton className="h-40 rounded-xl" /><Skeleton className="mt-3 h-6 w-36" />{Array.from({ length: 6 }, (_, i) => <Skeleton key={i} className="h-11 rounded-lg" />)}</div> : (
          <div className="flex flex-col gap-8">
            <section aria-labelledby="agent-requests" className="flex flex-col gap-3">
              <Heading id="agent-requests">{tr("Requests from the agent", "Запити агента")}{open > 0 && <Count n={open} active />}</Heading>
              {cards.length > 0 ? (
                <>
                  <p className="text-sm text-muted-foreground">
                    {tr("Nothing happens until you confirm it. A request waits for a day, then the agent has to ask again.",
                      "Без твого підтвердження нічого не станеться. Запит чекає добу, потім агент має попросити знову.")}
                  </p>
                  <ul className="grid gap-3">
                    {cards.map((r) => <RequestCard key={r.id} request={r} busy={cardsStill || actions.answering.has(r.id)} onAnswer={(yes) => void answer(r, yes)} />)}
                  </ul>
                </>
              ) : (
                <p className="flex items-center gap-2.5 rounded-lg border px-4 py-3 text-sm text-muted-foreground">
                  <CircleCheckIcon aria-hidden className="size-4 shrink-0" />{tr("The agent is not asking for anything now.", "Зараз агент нічого не просить.")}
                </p>
              )}
              {notice /* under the cards: above them it would push the buttons away from the pointer */}
            </section>
            <AnsweredList requests={answered} />
            {connected}
            <JournalSection journal={data.journal} requests={data.requests} actions={actions} still={rowsStill} />
          </div>
        )}
    </Page>
  )
}
