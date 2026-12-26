// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { TagsIcon } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"
import { flushSync } from "react-dom"
import { LoadError } from "@/components/load-error"
import { Page } from "@/components/page"
import { RefreshButton } from "@/components/refresh-button"
import { SearchInput } from "@/components/search-input"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { ViewSwitch } from "@/components/view-switch"
import { NoAccount } from "@/features/accounts/no-account"
import type { AccountsState } from "@/features/accounts/use-accounts"
import { useWide } from "@/hooks/use-wide"
import type { Person } from "@/lib/api"
import { count } from "@/lib/format"
import { inRow, keepFocus } from "@/lib/keep-focus"
import { tr } from "@/lib/lang"
import { useReturnFocus } from "@/lib/return-focus"
import { GroupFilter } from "./group-filter"
import { GroupsDialog } from "./groups-dialog"
import { countGroups, countPeople, PEOPLE_VIEWS, peopleOf, type PeopleView } from "./people"
import { PeopleEmpty } from "./people-empty"
import { PeopleList } from "./people-list"
import { PeopleTable } from "./people-table"
import { PersonDialog } from "./person-dialog"
import type { PersonItemProps } from "./person-parts"
import { usePeople } from "./use-people"

/** As on the page of the chats: a window opens for seconds on a phone while a thousand rows are drawn. */
const FIRST = 100, MORE = 200

export function PeoplePage({ accounts, onConnect }: { accounts: AccountsState; onConnect: () => void }) {
  const { data, error, isFetching, refetch } = usePeople(accounts.current), people = data?.people, groups = data?.groups ?? []
  const [view, setView] = useState<PeopleView>("all")
  const [groupId, setGroupId] = useState<number | null>(null)
  const [query, setQuery] = useState("")
  const [limit, setLimit] = useState(FIRST)
  const [editing, setEditing] = useState<{ person: Person; key: number; open: boolean; row: number } | null>(null)
  const [managing, setManaging] = useState<{ key: number; open: boolean } | null>(null)   // the window of the groups
  const [box, wide] = useWide(800)
  const list = useRef<HTMLDivElement>(null), search = useRef<HTMLInputElement>(null)
  const changeView = (v: PeopleView) => { setView(v); setLimit(FIRST) }
  const changeQuery = (q: string) => { setQuery(q); setLimit(FIRST) }
  const changeGroup = (id: number | null) => { setGroupId(id); setLimit(FIRST) }
  const showAll = () => { changeGroup(null); keepFocus(() => inRow(list.current, 0, "button")) }
  const clearQuery = () => { changeQuery(""); search.current?.focus() }
  useEffect(() => () => {   // the page is hidden, not gone: Back closes the window
    setEditing((now) => now && { ...now, open: false })
    setManaging((now) => now && { ...now, open: false })
  }, [])

  /** The saved person may have left the view with the button that opened the window: the keyboard goes on from the row in its place. */
  const sameRow = () => inRow(list.current, editing?.row ?? 0, "button")
  const focus = useReturnFocus(sameRow)

  const group = groups.find((g) => g.id === groupId)?.name   // a deleted one hides nobody
  const counts = useMemo(() => people && countPeople(people, query, group), [people, query, group])
  const found = useMemo(() => peopleOf(people ?? [], view, query, group), [people, view, query, group])
  const all = useMemo(() => peopleOf(people ?? [], view, query).length, [people, view, query])
  const inGroups = useMemo(() => countGroups(people ?? [], view, query), [people, view, query])
  const items = found.slice(0, limit).map((person, row): PersonItemProps => ({
    person,
    onEdit: () => { focus.remember(); setEditing((was) => ({ person, key: (was?.key ?? 0) + 1, open: true, row })) },
  }))
  const more = () => {
    flushSync(() => setLimit(limit + MORE))
    inRow(list.current, limit, "button")?.focus({ preventScroll: true })   // the first of the new ones: they stand before the button
  }
  const close = (key: number) => setEditing((now) => (now?.key === key ? { ...now, open: false } : now))

  const failure = error ?? (accounts.current == null ? accounts.error : null)
  const retry = () => { if (accounts.current == null) accounts.refetch(); else void refetch() }
  const busy = accounts.current == null ? accounts.fetching : isFetching
  const shown = PEOPLE_VIEWS.find((v) => v.id === view)!

  return (
    <Page title={tr("People", "Люди")} about={tr("The directory that tells the agent who is who.", "Довідник, з якого агент знає, хто є хто.")} action={
      <>
        <Button variant="outline" size="sm" disabled={!people} onClick={() => { focus.remember(); setManaging((was) => ({ key: (was?.key ?? 0) + 1, open: true })) }}
          aria-label={tr("Groups of people", "Групи людей")}><TagsIcon /> {tr("Groups", "Групи")}</Button>
        <RefreshButton onClick={retry} busy={busy} />
      </>
    }>
      {accounts.list && !accounts.own ? <NoAccount list={accounts.list} onConnect={onConnect} /> : (
        <>
          {failure && <LoadError title={tr("Could not load the list", "Не вдалося отримати список")} text={failure.message} onRetry={retry} busy={busy} />}
          <div ref={box} className="flex flex-col gap-3">
            {(people || !failure) && (
              <>
                <div className="flex flex-wrap items-center gap-2">
                  <ViewSwitch label={tr("Which people to show", "Яких людей показати")} panel="people-view" views={PEOPLE_VIEWS} counts={counts} value={view} onChange={changeView} />
                  {groups.length > 0 && view !== "fresh" && <GroupFilter {...{ groups, all }} counts={inGroups} value={group ? groupId : null} onChange={changeGroup} />}
                  <SearchInput ref={search} value={query} onChange={changeQuery} onClear={clearQuery}
                    placeholder={tr("Name, role or group", "Імʼя, роль або група")} label={tr("Search for people", "Пошук людей")} />
                </div>
                <p className="text-sm text-muted-foreground">{shown.about}</p>
              </>
            )}
            <div ref={list} id="people-view" role="tabpanel" aria-label={shown.name} className="contents">
              {!people ? !failure && <div aria-busy className="grid gap-2">{Array.from({ length: 8 }, (_, i) => <Skeleton key={i} className="h-13 rounded-lg" />)}</div>
                : !items.length ? <PeopleEmpty {...{ view, query }} grouped={!!group && view !== "fresh"} fresh={people.filter((p) => p.id == null).length} onView={changeView} onAll={showAll} onClear={clearQuery} />
                  : wide ? <PeopleTable items={items} /> : <PeopleList items={items} />}
              {found.length > limit && (
                <Button variant="outline" className="mx-auto" onClick={more}>{tr("Show more", "Показати ще")} ({count(found.length - limit)})</Button>
              )}
            </div>
          </div>
        </>
      )}
      {editing && accounts.current != null && (
        <PersonDialog key={editing.key} account={accounts.current} person={editing.person} groups={groups} open={editing.open}
          onClose={() => close(editing.key)} onSaved={() => keepFocus(sameRow)} onCloseAutoFocus={focus.onCloseAutoFocus} />
      )}
      {managing && accounts.current != null && (
        <GroupsDialog key={managing.key} account={accounts.current} people={people ?? []} groups={groups} open={managing.open}
          onClose={() => setManaging((now) => now && { ...now, open: false })} onCloseAutoFocus={focus.onCloseAutoFocus} />
      )}
    </Page>
  )
}
