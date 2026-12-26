// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { HandshakeIcon, SearchXIcon } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"
import { flushSync } from "react-dom"
import { toast } from "sonner"
import { LoadError } from "@/components/load-error"
import { Nothing } from "@/components/nothing"
import { Page } from "@/components/page"
import { RefreshButton } from "@/components/refresh-button"
import { SearchInput } from "@/components/search-input"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { ViewSwitch } from "@/components/view-switch"
import { NoAccount } from "@/features/accounts/no-account"
import type { AccountsState } from "@/features/accounts/use-accounts"
import { answered, api, errorText, type Decision } from "@/lib/api"
import { failedAway } from "@/lib/failed"
import { count } from "@/lib/format"
import { inRow, keepFocus } from "@/lib/keep-focus"
import { tr } from "@/lib/lang"
import { useReturnFocus } from "@/lib/return-focus"
import { DecisionDialog } from "./decision-dialog"
import { DecisionRow } from "./decision-row"
import { countDecisions, DECISION_VIEWS, decisionsOf, MOST, STATUS_NAME, type DecisionView } from "./decisions"
import { useDecisions } from "./use-decisions"

/** As on the page of the chats: a window opens for seconds on a phone while a thousand rows are drawn. */
const FIRST = 50, MORE = 200

/** The menu of a row: unlike a link in it, it does nothing by itself. */
const MENU = "[aria-haspopup=menu]"

export function DecisionsPage({ accounts, onConnect }: { accounts: AccountsState; onConnect: () => void }) {
  const account = accounts.current, client = useQueryClient()
  const { data: decisions, error, isFetching, refetch } = useDecisions(account)
  const [view, setView] = useState<DecisionView>("active")
  const [query, setQuery] = useState("")
  const [limit, setLimit] = useState(FIRST)
  const [editing, setEditing] = useState<{ decision: Decision; key: number; open: boolean; row: number } | null>(null)
  const [busyId, setBusyId] = useState<number | null>(null)
  const list = useRef<HTMLDivElement>(null), search = useRef<HTMLInputElement>(null)
  const changeView = (v: DecisionView) => { setView(v); setLimit(FIRST) }
  const changeQuery = (q: string) => { setQuery(q); setLimit(FIRST) }
  const clearQuery = () => { changeQuery(""); search.current?.focus() }
  useEffect(() => () => setEditing((now) => now && { ...now, open: false }), [])   // the page is hidden, not gone: Back closes the window

  const menuOf = (row: number) => inRow(list.current, row, MENU)
  const sameRow = () => menuOf(editing?.row ?? 0)   // the decision itself may have left the view
  const focus = useReturnFocus(sameRow)
  const counts = useMemo(() => decisions && countDecisions(decisions, query), [decisions, query])
  const found = useMemo(() => decisionsOf(decisions ?? [], view, query), [decisions, view, query])
  const shown = DECISION_VIEWS.find((v) => v.id === view)!
  const more = () => {
    flushSync(() => setLimit(limit + MORE))
    menuOf(limit)?.focus({ preventScroll: true })   // the first of the new ones: they stand before the button
  }
  const close = (key: number) => setEditing((now) => (now?.key === key ? { ...now, open: false } : now))
  const edit = (decision: Decision, row: number) => { focus.remember(); setEditing((was) => ({ decision, key: (was?.key ?? 0) + 1, open: true, row })) }
  const setStatus = async (d: Decision, status: Decision["status"], row: number) => {
    setBusyId(d.id)
    try {
      await api.saveDecision(account!, d.id, { status })
      toast.success(tr(`"${d.topic}": now ${STATUS_NAME[status]}`, `"${d.topic}": тепер ${STATUS_NAME[status]}`))
    } catch (e) { failedAway(`"${d.topic}"`, tr("changed", "змінено"), errorText(e), answered(e)) }
    await client.invalidateQueries({ queryKey: ["decisions"] })
    setBusyId(null)
    keepFocus(() => menuOf(row))
  }

  const failure = error ?? (account == null ? accounts.error : null)
  const retry = () => { if (account == null) accounts.refetch(); else void refetch() }
  const busy = account == null ? accounts.fetching : isFetching

  return (
    <Page title={tr("Decisions", "Домовленості")} about={tr("What was decided in your chats, written down by the agent.", "Рішення з чатів, які записав агент.")}
      action={<RefreshButton onClick={retry} busy={busy} />}>
      {accounts.list && !accounts.own ? <NoAccount list={accounts.list} onConnect={onConnect} /> : (
        <>
          {failure && <LoadError title={tr("Could not load the list", "Не вдалося отримати список")} text={failure.message} onRetry={retry} busy={busy} />}
          <div className="flex flex-col gap-3">
            {(decisions || !failure) && (
              <div className="flex flex-wrap items-center gap-2">
                <ViewSwitch label={tr("Which decisions to show", "Які домовленості показати")} panel="decisions-view" views={DECISION_VIEWS} counts={counts} value={view} onChange={changeView} />
                <SearchInput ref={search} value={query} onChange={changeQuery} onClear={clearQuery}
                  placeholder={tr("Topic, text, person or chat", "Тема, текст, людина або чат")} label={tr("Search decisions", "Пошук домовленостей")} />
              </div>
            )}
            <div ref={list} id="decisions-view" role="tabpanel" aria-label={shown.name} className="contents">
              {!decisions ? !failure && <div aria-busy className="grid gap-2">{Array.from({ length: 6 }, (_, i) => <Skeleton key={i} className="h-24 rounded-lg" />)}</div>
                : found.length ? (
                  <ul data-rows className="divide-y rounded-lg border">
                    {found.slice(0, limit).map((d, row) => (
                      <DecisionRow key={d.id} decision={d} busy={busyId === d.id} onEdit={() => edit(d, row)} onStatus={(status) => void setStatus(d, status, row)} />
                    ))}
                  </ul>
                ) : query.trim() ? (
                  <Nothing icon={SearchXIcon} title={tr("Nothing found", "За таким пошуком нічого немає")}
                    text={tr("Try another tab or a part of the topic, the text, or the name of a person or a chat.", "Спробуй іншу вкладку або частину теми, тексту, імені чи назви чату.")}>
                    <Button variant="outline" size="sm" onClick={clearQuery}>{tr("Clear the search", "Очистити пошук")}</Button>
                  </Nothing>
                ) : (
                  <Nothing icon={HandshakeIcon} title={decisions.length ? shown.none : tr("No decisions yet", "Домовленостей ще немає")}
                    text={tr("Ask the agent to write down a decision from a chat, and it will appear here.", "Попроси агента записати рішення з чату, і воно зʼявиться тут.")} />
                )}
              {found.length > limit && <Button variant="outline" className="mx-auto" onClick={more}>{tr("Show more", "Показати ще")} ({count(found.length - limit)})</Button>}
              {found.length <= limit && decisions && decisions.length >= MOST && (
                <p className="text-center text-sm text-muted-foreground">
                  {tr(`These are the ${count(MOST)} newest decisions, older ones are not shown.`, `Тут ${count(MOST)} найновіших домовленостей, давніші не показано.`)}
                </p>
              )}
            </div>
          </div>
        </>
      )}
      {editing && account != null && (
        <DecisionDialog key={editing.key} account={account} decision={editing.decision} open={editing.open}
          onClose={() => close(editing.key)} onSaved={() => keepFocus(sameRow)} onCloseAutoFocus={focus.onCloseAutoFocus} />
      )}
    </Page>
  )
}
