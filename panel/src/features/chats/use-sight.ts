// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { useEffect, useState } from "react"
import type { Question } from "@/components/confirm-dialog"
import type { AccountsState } from "@/features/accounts/use-accounts"
import { useShown } from "@/hooks/use-shown"
import { api, type Chat } from "@/lib/api"
import { changeSight, sightChanged } from "./change-sight"
import { allQuestion, doneText, folderQuestion, onlyQuestion, together, wouldLose, type OpensList, type Step } from "./sight"
import { notDone } from "./use-chat-actions"

interface Asking { step: Step; question: Question; opens?: OpensList; open: boolean }

/** Changes the mode and the chosen folders. What the agent is about to see is shown to the owner first, with the chats that are there
 *  because of the agent itself. */
export function useSight({ current: account, list }: AccountsState, chats: Chat[], onAsk: () => void) {
  const client = useQueryClient(), shown = useShown()
  /** being done now: the page shows it at once and takes nothing else meanwhile */
  const [doing, setDoing] = useState<Step | null>(null)
  const [asking, setAsking] = useState<Asking | null>(null)
  const no = () => setAsking((now) => now && { ...now, open: false })
  useEffect(() => () => setAsking((now) => now && { ...now, open: false }), [])   // the page is hidden, not gone: Back answers no

  async function change(step: Step) {
    setDoing(step)
    try {
      const { folder, on } = step
      sightChanged(doneText(step), await changeSight(() => folder == null ? api.showOnlyChosen(account!, on) : api.showFolder(account!, folder, on)))
    } catch (e) { notDone(e) }
    await client.invalidateQueries()
    setDoing(null)
  }

  /** What the step would show to the agent, and what to ask about it; nothing when there is nothing to ask. */
  async function questionOf({ folder, on }: Step): Promise<Pick<Asking, "question" | "opens"> | null> {
    if (folder != null) {
      const opens = on && await api.opens(account!, folder)
      return opens && opens.n ? { question: folderQuestion(folder, opens), opens } : null
    }
    // the mode is of all the accounts, and what is chosen in each its own. Their list may have failed to load, and the page works without it
    const accounts = list ?? await api.accounts(), every = <T>(ask: (id: string) => Promise<T>) => Promise.all(accounts.map((a) => ask(String(a.id))))
    const all = (await every(async (id) => (id === account ? chats : (await api.chats(id)).chats))).flat()
    if (!on) return { question: allQuestion(all.filter((c) => !c.closed && !c.gone).length, accounts.length > 1) }
    const opens = together((await every((id) => api.opens(id))).map((o, i) => ({ account: accounts[i]!.title, opens: o }))), lost = wouldLose(all)
    return opens.n || lost ? { question: onlyQuestion(opens, lost), opens } : null
  }

  async function take(step: Step) {
    if (doing) return
    onAsk()
    setDoing(step)
    try {
      const asked = await questionOf(step)
      if (!asked) return await change(step)
      if (shown.current) setAsking({ step, ...asked, open: true })
    } catch (e) { notDone(e) }
    setDoing(null)
  }

  return { doing, asking, take, yes: () => void change(asking!.step), no }
}
