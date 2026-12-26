// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { useState } from "react"
import { toast } from "sonner"
import { lasting, takenBack } from "@/features/chats/change-sight"
import { answered, api, asksFirst, deletes, errorText, type AgentRequest, type AgentWork, type JournalEntry } from "@/lib/api"
import { failedAway } from "@/lib/failed"
import { tr } from "@/lib/lang"
import { stillAhead } from "@/lib/scheduled"

type Ids = ReadonlySet<number>
/** The numbers something is being done with, and what adds one and takes it away. */
function useIds() {
  const [ids, setIds] = useState<Ids>(new Set())
  const mark = (id: number) => setIds((now) => new Set([...now, id]))
  const unmark = (id: number) => setIds((now) => new Set([...now].filter((x) => x !== id)))
  return [ids, mark, unmark] as const
}

/** What the server asks before a change is undone: `text` is its own words. `scheduled`: see stillAhead(). */
export interface UndoQuestion { text: string; deletes: boolean; scheduled?: number }

export interface AgentActions {
  /** the requests whose answer is on its way */
  answering: Ids
  /** the changes whose undoing is on its way */
  undoing: Ids
  answer: (request: AgentRequest, approve: boolean) => Promise<void>
  /** returns the question of the server, when it has one: with `sure` it is a yes, `cancel` is the answer about what is scheduled */
  undo: (entry: JournalEntry, sure?: boolean, cancel?: boolean) => Promise<UndoQuestion | null>
}

export function useAgentActions(account: string | null): AgentActions {
  const client = useQueryClient(), queryKey = ["agent", account]
  const [answering, beginAnswer, endAnswer] = useIds()
  const [undoing, beginUndo, endUndo] = useIds()

  /** What the server has answered stands on the page at once, and a list asked for before that does not take it back. */
  async function show(change: (now: AgentWork) => AgentWork) {
    await client.cancelQueries({ queryKey })
    client.setQueryData<AgentWork>(queryKey, (now) => now && change(now))
    void client.invalidateQueries()   // a setting, a rule, what is stored: any page may show it
  }

  return {
    answering, undoing,
    async answer({ id }, approve) {
      beginAnswer(id)
      try {
        const { status, result = "" } = await api.answerRequest(account!, id, approve)
        const decided = { status, result, decided_at: new Date().toISOString(), decided_by: "panel" }
        await show((now) => ({ ...now, requests: now.requests.map((r) => (r.id === id ? { ...r, ...decided } : r)) }))
      } catch (e) {
        failedAway(tr(`Request r${id}`, `Запит r${id}`), approve ? tr("confirmed", "підтверджено") : tr("declined", "відхилено"), errorText(e), answered(e))
        await client.invalidateQueries({ queryKey })   // the buttons come back only if it still waits
      }
      endAnswer(id)
    },
    async undo({ id }, sure = false, cancel) {
      beginUndo(id)
      try {
        const { pending, direct_off: off = 0, wake_off: wakes = 0 } = await api.undoChange(account!, id, sure, cancel), lost = takenBack(off, wakes)
        if (pending) {
          toast.success(tr(`Change #${id}: being undone in Telegram`, `Зміна #${id}: скасовується в Telegram`))
          await client.invalidateQueries({ queryKey })   // the collector does it within seconds: its request tells the rest, see undoOf()
        } else {
          toast.success(tr(`Change #${id} undone`, `Зміну #${id} скасовано`) + lost, lost ? lasting(lost) : undefined)
          await show((now) => ({ ...now, journal: now.journal.map((j) => (j.id === id ? { ...j, undone: true, can_undo: false } : j)) }))
        }
      } catch (e) {
        if (asksFirst(e) || stillAhead(e)) { endUndo(id); return { text: errorText(e), deletes: deletes(e), scheduled: stillAhead(e) } }
        failedAway(tr(`Change #${id}`, `Зміна #${id}`), tr("undone", "скасовано"), errorText(e), answered(e))
        await client.invalidateQueries({ queryKey })
      }
      endUndo(id)
      return null
    },
  }
}
