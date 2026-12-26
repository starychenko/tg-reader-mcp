// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { useEffect, useMemo, useRef, useState } from "react"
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
import { useShown } from "@/hooks/use-shown"
import { useWide } from "@/hooks/use-wide"
import type { Account, Chat } from "@/lib/api"
import { failedAway } from "@/lib/failed"
import { count } from "@/lib/format"
import { inRow, keepFocus } from "@/lib/keep-focus"
import { tr } from "@/lib/lang"
import { useReturnFocus } from "@/lib/return-focus"
import { BulkBar } from "./bulk-bar"
import type { ChatItemProps } from "./chat-parts"
import { ChatsEmpty } from "./chats-empty"
import { ChatsList } from "./chats-list"
import { ChatsTable } from "./chats-table"
import { ChatsToolbar } from "./chats-toolbar"
import { purgeQuestion, takeQuestion, writeQuestion } from "./describe"
import { PageAlerts } from "./page-alerts"
import { SightCard } from "./sight-card"
import type { ChatActions } from "./use-chat-actions"
import { useChats } from "./use-chats"
import { chatsOf, countViews, viewOf, type Sort, type ViewId } from "./views"

const FIRST = 100, MORE = 200

interface Props { accounts: AccountsState; status: StatusQuery; actions: ChatActions; onSignIn: (of: Account | null) => void }

export function ChatsPage({ accounts, status, actions, onSignIn }: Props) {
  const client = useQueryClient()
  const { data, error, isFetching } = useChats(accounts.current)
  const { chats, sight } = data ?? {}, only = sight?.only === true
  const [chosenView, setView] = useState<ViewId>("saved")
  const view = chosenView === "sees" && !only ? "saved" : chosenView   // that one is there only while some chats are hidden
  const [query, setQuery] = useState("")
  const [sort, setSort] = useState<Sort>({ key: "last", down: true })
  const [limit, setLimit] = useState(FIRST)
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set())
  const [asking, setAsking] = useState<{ what: "purge" | "write" | "close" | "take"; chat: Chat; row: number; n: number; open: boolean } | null>(null)
  const list = useRef<HTMLDivElement>(null), search = useRef<HTMLInputElement>(null)
  /** The checkbox of the row in that place. */
  const pickBox = (row: number) => inRow(list.current, row, "[role=checkbox]")
  const focus = useReturnFocus(() => pickBox(asking?.row ?? 0))   // the row may be gone by then
  const [box, wide] = useWide(920), here = useShown()
  useEffect(() => () => setAsking((now) => now && { ...now, open: false }), [])   // the page is hidden, not gone: Back answers no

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
  const show = async (chat: Chat, row: number) => { await actions.show(chat); keepFocus(() => pickBox(row)) }
  const ask = (what: "purge" | "write" | "close" | "take", chat: Chat, row: number, n = 0) => { focus.remember(); setAsking({ what, chat, row, n, open: true }) }
  const purge = async (chat: Chat, row: number) => { await actions.purge(chat); keepFocus(() => pickBox(row)) }
  /** Closes or opens the chat, allows writing at once there or takes that back. */
  const change = async (what: "close" | "take", chat: Chat, row: number, cancel?: boolean) => {
    const n = await (what === "close" ? actions.close(chat, only, cancel) : actions.allow(chat, noSend, cancel))
    if (!n) keepFocus(() => pickBox(row))
    else if (here.current) ask(what, chat, row, n)
    else failedAway(`"${chat.title}"`, tr("changed", "змінено"), tr(`messages scheduled there and not sent yet: ${n}`, `там є відкладені й ще не надіслані повідомлення: ${n}`), true)
  }
  const agree = (tick: boolean) => {
    const { what, chat, row, n } = asking!
    void (what === "purge" ? purge(chat, row) : change(what === "write" ? "take" : what, chat, row, n ? tick : undefined))
  }
  const more = () => {
    flushSync(() => setLimit(limit + MORE))
    pickBox(limit)?.focus({ preventScroll: true })   // the first of the new ones: they stand before the button
  }

  const items = shown.map((chat, row): ChatItemProps => ({
    chat, picked: picked.has(chat.id), target: actions.busy.get(chat.id), noLogin, noSend, only,
    onPick: (on) => pick([chat.id], on), onSave: () => void save(chat, row), onShow: () => void show(chat, row), onClose: () => void change("close", chat, row),
    onWrite: () => { if (chat.direct) void change("take", chat, row); else ask("write", chat, row) },   // taking it back is no risk
    onPurge: () => ask("purge", chat, row),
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
          {chats && sight ? <SightCard {...{ sight, chats, accounts }} /> : !failure && <Skeleton className="h-13 shrink-0 rounded-lg" />}
          <div ref={box} className="flex flex-col gap-3">
            {(chats || !failure) && (
              <>
                <ChatsToolbar {...{ view, counts, query, search, sort, wide, only }} onView={changeView} onQuery={changeQuery} onClear={clearQuery} onSort={setSort} />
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
            onSave={(save) => void many(actions.saveMany(pickedChats, save))} onShow={(on) => void many(actions.showMany(pickedChats, on))} />
        </>
      )}
      <ConfirmDialog question={asking && (asking.what === "purge" ? purgeQuestion(asking.chat) : asking.what === "write" ? writeQuestion(asking.chat, noSend)
        : takeQuestion(asking.what, asking.chat, asking.n))}
        open={!!asking?.open} onClose={() => setAsking((now) => now && { ...now, open: false })} onCloseAutoFocus={focus.onCloseAutoFocus}
        onYes={agree} />
    </Page>
  )
}
