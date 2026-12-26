// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { useMemo, useRef, useState } from "react"
import { flushSync } from "react-dom"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { LoadError } from "@/components/load-error"
import { Page } from "@/components/page"
import { RefreshButton } from "@/components/refresh-button"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { NoAccount } from "@/features/accounts/no-account"
import type { AccountsState } from "@/features/accounts/use-accounts"
import { useNoSend } from "@/features/settings/use-settings"
import { needsLogin } from "@/features/status/health"
import { StatusCards } from "@/features/status/status-cards"
import type { StatusQuery } from "@/features/status/use-status"
import { useAsk, type Ask } from "@/hooks/use-ask"
import { useWide } from "@/hooks/use-wide"
import type { Account, Chat } from "@/lib/api"
import { count } from "@/lib/format"
import { inRow, keepFocus } from "@/lib/keep-focus"
import { tr } from "@/lib/lang"
import { BulkBar } from "./bulk-bar"
import type { ChatItemProps } from "./chat-parts"
import { ChatsEmpty } from "./chats-empty"
import { ChatsList } from "./chats-list"
import { ChatsTable } from "./chats-table"
import { ChatsToolbar } from "./chats-toolbar"
import { purgeQuestion, wakeQuestion, writeQuestion } from "./describe"
import { PageAlerts } from "./page-alerts"
import { SightCard } from "./sight-card"
import type { ChatActions } from "./use-chat-actions"
import { useChats } from "./use-chats"
import { chatsOf, countViews, viewOf, viewsOf, type Sort, type ViewId } from "./views"

const FIRST = 100, MORE = 200

interface Props { accounts: AccountsState; status: StatusQuery; actions: ChatActions; onSignIn: (of: Account | null) => void }

export function ChatsPage({ accounts, status, actions, onSignIn }: Props) {
  const client = useQueryClient()
  const { data, error, isFetching } = useChats(accounts.current)
  const { chats, sight } = data ?? {}, only = sight?.only === true, wakeOn = data?.wake_on === true
  const [chosenView, setView] = useState<ViewId>("saved")
  const view = viewsOf(only, wakeOn).some((v) => v.id === chosenView) ? chosenView : "saved"   // it may be there no more
  const [query, setQuery] = useState("")
  const [sort, setSort] = useState<Sort>({ key: "last", down: true })
  const [limit, setLimit] = useState(FIRST)
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set())
  const list = useRef<HTMLDivElement>(null), search = useRef<HTMLInputElement>(null)
  /** The checkbox of the row in that place. */
  const pickBox = (row: number) => inRow(list.current, row, "[role=checkbox]")
  const [box, wide] = useWide(920), { ask, dialog } = useAsk()
  const askAt = (row: number): Ask => (question) => ask(question, () => pickBox(row))   // what was pressed in the row may be gone by then

  const counts = useMemo(() => chats && countViews(chats, query), [chats, query])
  const found = useMemo(() => chatsOf(chats ?? [], view, query, sort), [chats, view, query, sort])
  const shown = found.slice(0, limit), pickedChats = (chats ?? []).filter((c) => picked.has(c.id))
  const pickedShown = shown.filter((c) => picked.has(c.id)).length

  const changeView = (v: ViewId) => { setView(v); setLimit(FIRST) }
  const changeQuery = (q: string) => { setQuery(q); setLimit(FIRST) }
  const clearQuery = () => { changeQuery(""); search.current?.focus() }
  const pick = (ids: string[], on: boolean) => setPicked((now) => {
    const next = new Set(now)
    for (const id of ids) if (on) next.add(id); else next.delete(id)
    return next
  })
  const noLogin = needsLogin(status.data), noSend = useNoSend(accounts.current)
  const firstPicked = shown.findIndex((c) => picked.has(c.id))   // the bar goes away with the last picked chat
  const many = async (work: ReturnType<ChatActions["saveMany"]>) => {
    const { changed, complete } = await work
    if (complete) setPicked(new Set()); else pick(changed, false)
    keepFocus(() => pickBox(firstPicked))
  }
  const clear = () => { setPicked(new Set()); keepFocus(() => pickBox(firstPicked)) }
  const save = async (chat: Chat, row: number) => {
    await actions.save(chat)
    // a chat still in the list keeps the focus itself; the switch in the place of one that left would turn off another chat
    keepFocus(() => pickBox(row))
  }
  const show = async (chat: Chat, row: number) => { await actions.show(chat, askAt(row)); keepFocus(() => pickBox(row)) }
  const close = async (chat: Chat, row: number) => { await actions.close(chat, only, askAt(row)); keepFocus(() => pickBox(row)) }
  const allow = async (chat: Chat, row: number) => {
    if (!chat.direct && await askAt(row)(writeQuestion(chat, noSend)) === null) return   // taking it back is no risk
    await actions.allow(chat, noSend, askAt(row))
    keepFocus(() => pickBox(row))
  }
  const wake = async (chat: Chat, row: number) => {
    if (!chat.wakes && await askAt(row)(wakeQuestion(chat, noSend)) === null) return
    await actions.wake(chat)
    keepFocus(() => pickBox(row))
  }
  const purge = async (chat: Chat, row: number) => {
    if (await askAt(row)(purgeQuestion(chat)) === null) return
    await actions.purge(chat)
    keepFocus(() => pickBox(row))
  }
  const more = () => {
    flushSync(() => setLimit(limit + MORE))
    pickBox(limit)?.focus({ preventScroll: true })   // the first of the new ones: they stand before the button
  }

  const items = shown.map((chat, row): ChatItemProps => ({
    chat, picked: picked.has(chat.id), target: actions.busy.get(chat.id), noLogin, noSend, only, wakeOn,
    onPick: (on) => pick([chat.id], on), onSave: () => void save(chat, row), onShow: () => void show(chat, row), onClose: () => void close(chat, row),
    onWrite: () => void allow(chat, row), onWake: () => void wake(chat, row), onPurge: () => void purge(chat, row),
  }))

  const failure = error ?? status.error ?? (accounts.current == null ? accounts.error : null)
  const refresh = () => void client.invalidateQueries()
  const busy = isFetching || status.isFetching || (accounts.current == null && accounts.fetching)
  const nowhere = accounts.list && !accounts.own   // no accounts at all, or the address names one that is gone

  return (
    <Page title={tr("Chats", "Чати")} about={tr("Which chats are saved and which the agent sees.", "Які чати зберігаються і які бачить агент.")}
      action={<RefreshButton onClick={refresh} busy={busy} />}>
      {nowhere ? <NoAccount list={accounts.list!} onConnect={() => onSignIn(null)} /> : (
        <>
          {failure && <LoadError title={tr("Could not load the data", "Не вдалося отримати дані")} text={failure.message} onRetry={refresh} busy={busy} />}
          <PageAlerts accounts={accounts} status={status} onSignIn={onSignIn} />
          {(status.data || !failure) && <StatusCards status={status.data} />}
          {chats && sight ? <SightCard {...{ sight, chats, accounts, ask }} /> : !failure && <Skeleton className="h-13 shrink-0 rounded-lg" />}
          <div ref={box} className="flex flex-col gap-3">
            {(chats || !failure) && (
              <>
                <ChatsToolbar {...{ view, counts, query, search, sort, wide, only, wakeOn }} onView={changeView} onQuery={changeQuery} onClear={clearQuery} onSort={setSort} />
                <p className="text-sm text-muted-foreground">{viewOf(view).about({ regularDays: status.data?.regular_days || 8, noSend, only })}</p>
              </>
            )}
            <div ref={list} id="chats-view" role="tabpanel" aria-label={viewOf(view).name} className="contents">
              {!chats ? !failure && <div aria-busy className="grid gap-2">{Array.from({ length: 8 }, (_, i) => <Skeleton key={i} className="h-13 rounded-lg" />)}</div>
                : !shown.length ? <ChatsEmpty none={!chats.length} some={chats.some((c) => c.saved)} {...{ noLogin, noSend, only, view, query }} onView={changeView} onClear={clearQuery} />
                  : wide ? <ChatsTable {...{ items, sort }} onSort={setSort} onPickAll={(on) => pick(shown.map((c) => c.id), on)}
                    all={pickedShown === shown.length || (pickedShown > 0 && "indeterminate")} />
                    : <ChatsList items={items} />}
              {found.length > limit && <Button variant="outline" className="mx-auto" onClick={more}>{tr("Show more", "Показати ще")} ({count(found.length - limit)})</Button>}
            </div>
          </div>
          <BulkBar n={pickedChats.length} busy={actions.busy.size > 0} only={only} onClear={clear}
            onSave={(save) => void many(actions.saveMany(pickedChats, save))} onShow={(on) => void many(actions.showMany(pickedChats, on, askAt(firstPicked)))} />
        </>
      )}
      <ConfirmDialog {...dialog} />
    </Page>
  )
}
