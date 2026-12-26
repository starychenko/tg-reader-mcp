// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { useState } from "react"
import type { Question } from "@/components/confirm-dialog"
import type { AccountsState } from "@/features/accounts/use-accounts"
import type { Ask } from "@/hooks/use-ask"
import { api, type Chat } from "@/lib/api"
import { changeSight, sightChanged } from "./change-sight"
import { allQuestion, doneText, folderQuestion, hideQuestion, onlyQuestion, together, wouldLose, type OpensList, type Step } from "./sight"
import { notDone } from "./use-chat-actions"

/** Changes the mode and the chosen folders. What the agent is about to see is shown to the owner first, with the chats that are there
 *  because of the agent itself: `names` draws them. */
export function useSight({ current: account, list }: AccountsState, chats: Chat[], ask: Ask, names: (opens: OpensList) => Question["more"]) {
  const client = useQueryClient()
  /** being done now: the page shows it at once and takes nothing else meanwhile */
  const [doing, setDoing] = useState<Step | null>(null)

  /** What to ask before the step is made; nothing when there is nothing to ask. */
  async function questionOf({ folder, on }: Step): Promise<Question | null> {
    if (folder != null) {
      const opens = on && await api.opens(account!, folder)
      return opens && opens.n ? { ...folderQuestion(folder, opens), more: names(opens) } : null
    }
    // the mode is of all the accounts, and what is chosen in each its own. Their list may have failed to load, and the page works without it
    const accounts = list ?? await api.accounts(), every = <T>(get: (id: string) => Promise<T>) => Promise.all(accounts.map((a) => get(String(a.id))))
    const all = (await every(async (id) => (id === account ? chats : (await api.chats(id)).chats))).flat()
    if (!on) return allQuestion(all.filter((c) => !c.closed && !c.gone).length, accounts.length > 1)
    const opens = together((await every((id) => api.opens(id))).map((o, i) => ({ account: accounts[i]!.title, opens: o })))
    const direct = wouldLose(all, "direct"), wakes = wouldLose(all, "wakes")
    return opens.n || direct || wakes || opens.scheduled ? { ...onlyQuestion(opens, direct, wakes), more: names(opens) } : null
  }

  async function take(step: Step) {
    if (doing) return
    setDoing(step)
    const { folder, on } = step
    try {
      const question = await questionOf(step), said = question ? await ask(question) : undefined, ahead = (n: number) => hideQuestion(step, n)
      const done = folder == null ? await changeSight((cancel) => api.showOnlyChosen(account!, on, cancel), ask, ahead, said)
        : await changeSight((cancel) => api.showFolder(account!, folder, on, cancel), ask, ahead, said)
      if (!done) { setDoing(null); return }
      sightChanged(doneText(step), done)
    } catch (e) { notDone(e) }
    await client.invalidateQueries()
    setDoing(null)
  }

  return { doing, take }
}
