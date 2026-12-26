// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { BotIcon, HistoryIcon, LoaderIcon, UserIcon } from "lucide-react"
import { useEffect, useState } from "react"
import { flushSync } from "react-dom"
import { BusyButton } from "@/components/busy-button"
import { ConfirmDialog, type Question } from "@/components/confirm-dialog"
import { LongText } from "@/components/long-text"
import { Nothing } from "@/components/nothing"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { ViewSwitch } from "@/components/view-switch"
import type { AgentRequest, JournalEntry } from "@/lib/api"
import { count, moment } from "@/lib/format"
import { keepFocus } from "@/lib/keep-focus"
import { tr } from "@/lib/lang"
import { useReturnFocus } from "@/lib/return-focus"
import { aheadQuestion } from "@/lib/scheduled"
import { cn } from "@/lib/utils"
import { AccountBadge, Heading } from "./agent-parts"
import { changesIn, countChanges, JOURNAL_VIEWS, type JournalView } from "./journal"
import { undoOf } from "./requests"
import type { AgentActions, UndoQuestion } from "./use-agent-actions"

const FIRST = 50
/** How many the server sends at most. */
const MOST = 200

const LEAVE = tr("Leave as is", "Лишити як є"), SURE = tr("Undo this change?", "Скасувати цю зміну?"), UNDO = tr("Undo the change", "Скасувати зміну")
export const undoQuestion = ({ text, deletes, scheduled }: UndoQuestion): Question => scheduled ? aheadQuestion(SURE, UNDO, scheduled) : deletes
  ? {
    title: tr("Delete a part of what is saved?", "Видалити частину збереженого?"),
    text: tr(`If you undo this change, ${text}. It will be gone for good.`, `Якщо скасувати цю зміну, ${text}. Це назавжди.`),
    yes: tr("Undo the change and delete", "Скасувати зміну і видалити"), no: LEAVE,
  }
  : {
    title: SURE, text: tr(`After that: ${text}.`, `Після цього: ${text}.`), yes: UNDO, no: LEAVE,
  }

const rowOf = (id: number) => document.getElementById(`change-${id}`)

function ChangeRow({ entry: j, named, busy, asked, still, onUndo }: {
  entry: JournalEntry
  /** some row of the list names its account: the texts of all of them begin on one line */
  named: boolean
  busy: boolean
  /** to undo it in Telegram, which the collector does */
  asked: AgentRequest | undefined
  /** the rows have just moved: no press is taken */
  still: boolean
  onUndo: () => void
}) {
  const agent = j.by === "agent", Who = agent ? BotIcon : UserIcon
  return (
    <li id={`change-${j.id}`} tabIndex={-1}
      className={cn("grid grid-cols-[minmax(0,1fr)_auto] items-start gap-x-4 gap-y-1 px-4 py-2.5 outline-none focus-visible:ring-[3px] focus-visible:ring-ring @3xl:grid-cols-[13.5rem_minmax(0,1fr)_auto]",
        named && "@4xl:grid-cols-[19rem_minmax(0,1fr)_auto]")}>
      <div className="flex min-h-6 flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground tabular-nums">
        <span className="whitespace-nowrap">{moment(j.at)}</span>
        <Badge variant="secondary" className={agent ? "bg-primary/10 text-brand dark:bg-primary/20" : "text-muted-foreground"}>
          <Who />{agent ? tr("agent", "агент") : tr("you", "ти")}
        </Badge>
        <span>#{j.id}</span>
        <AccountBadge title={j.account} />
      </div>
      <div className="min-w-0 @max-3xl:order-last @max-3xl:col-span-2">
        <LongText text={j.text} className={j.undone ? "text-muted-foreground" : undefined} />
        {!j.undone && asked?.status === "failed" && (
          <p className="mt-1 text-sm wrap-anywhere text-destructive">{tr("Not undone", "Не скасовано")}{asked.result && `: ${asked.result}`}</p>
        )}
      </div>
      <div className="flex min-h-6 items-center justify-end">
        {j.undone ? <span className="text-xs text-muted-foreground">{tr("undone", "скасовано")}</span>
          : asked?.status === "approved" ? (
            <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <LoaderIcon className="size-3" />{tr("being undone in Telegram", "скасовується в Telegram")}
            </span>
          ) : j.can_undo && (
            <BusyButton variant="outline" size="sm" className="@3xl:-my-1" busy={busy || still} onClick={onUndo} aria-label={tr(`Undo the change #${j.id}`, `Скасувати зміну #${j.id}`)}>
              {busy && <Spinner />}{tr("Undo", "Скасувати")}
            </BusyButton>
          )}
      </div>
    </li>
  )
}

/** Everything that was changed, by the agent and by the owner, the newest first. */
export function JournalSection({ journal, requests, actions, still }: { journal: JournalEntry[]; requests: AgentRequest[]; actions: AgentActions; still: boolean }) {
  const [view, setView] = useState<JournalView>("all")
  const [limit, setLimit] = useState(FIRST)
  const [asking, setAsking] = useState<{ entry: JournalEntry; about: UndoQuestion; open: boolean } | null>(null)
  const focus = useReturnFocus(() => asking && rowOf(asking.entry.id))
  useEffect(() => () => setAsking((now) => now && { ...now, open: false }), [])   // the page is hidden, not gone: Back answers no

  const found = changesIn(journal, view), next = found[limit], named = found.some((j) => j.account)
  const undo = async (entry: JournalEntry, sure = false, cancel?: boolean) => {
    const about = await actions.undo(entry, sure, cancel)
    if (about) { focus.remember(); setAsking({ entry, about, open: true }) } else keepFocus(() => rowOf(entry.id))   // the button is gone
  }
  const more = () => {
    flushSync(() => setLimit(MOST))
    rowOf(next!.id)?.focus({ preventScroll: true })   // the first of the new ones: they stand before the button
  }

  return (
    <section aria-labelledby="agent-journal" className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <Heading id="agent-journal">{tr("Journal of changes", "Журнал змін")}</Heading>
        {journal.length > 0 && (
          <ViewSwitch label={tr("Whose changes to show", "Чиї зміни показати")} panel="journal-view" views={JOURNAL_VIEWS} counts={countChanges(journal)}
            value={view} onChange={(v) => { setView(v); setLimit(FIRST) }} />
        )}
      </div>
      <div id="journal-view" role="tabpanel" aria-labelledby="agent-journal" className="contents">
        {!found.length ? <Nothing icon={HistoryIcon}
          title={journal.length ? tr("The agent has not changed anything yet", "Агент ще нічого не змінював") : tr("No changes yet", "Змін ще не було")}
          text={tr("What you and the agent have changed: chat rules, the directory, decisions, settings, how Telegram is organized. Most changes can be undone.",
            "Тут видно, що змінили агент і ти: правила чатів, довідник, домовленості, налаштування, лад у Telegram. Більшість змін можна скасувати.")} /> : (
          <ul className="divide-y rounded-lg border">
            {found.slice(0, limit).map((j) => (
              <ChangeRow key={j.id} entry={j} named={named} busy={actions.undoing.has(j.id)} asked={undoOf(requests, j.id)} still={still} onUndo={() => void undo(j)} />
            ))}
          </ul>
        )}
        {next && <Button variant="outline" className="mx-auto" onClick={more}>{tr("Show more", "Показати ще")} ({count(found.length - limit)})</Button>}
        {!next && journal.length >= MOST && <p className="text-center text-sm text-muted-foreground">
          {tr(`These are the last ${count(MOST)} changes, older ones are not shown here.`, `Це останні ${count(MOST)} змін, давніші сюди не потрапляють.`)}
        </p>}
      </div>
      <ConfirmDialog open={!!asking?.open} onClose={() => setAsking((now) => now && { ...now, open: false })} onCloseAutoFocus={focus.onCloseAutoFocus}
        onYes={(tick) => void undo(asking!.entry, true, asking!.about.scheduled ? tick : undefined)}
        question={asking && undoQuestion(asking.about)} />
    </section>
  )
}
