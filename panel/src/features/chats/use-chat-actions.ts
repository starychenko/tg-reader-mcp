// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { useEffect, useState } from "react"
import { toast } from "sonner"
import type { Ask } from "@/hooks/use-ask"
import { api, errorText, type Chat, type SightChanged } from "@/lib/api"
import { failed } from "@/lib/failed"
import { plural } from "@/lib/format"
import { tr } from "@/lib/lang"
import { changeSight, lasting, sightChanged, takenBack } from "./change-sight"
import { sightOf, takeQuestion } from "./describe"

interface Changed { changed: string[]; complete: boolean }

export interface ChatActions {
  /** the chats at work now and what their switches show meanwhile: what is being saved stands there at once */
  busy: ReadonlyMap<string, boolean>
  save: (chat: Chat) => Promise<void>
  /** returns the ids that were changed; all of them went well when `complete` */
  saveMany: (chats: Chat[], save: boolean) => Promise<Changed>
  /** closes an open chat to the agent, opens a closed one; `only`: the agent sees only what is chosen. `ask`, here and in the three below: see changeSight() */
  close: (chat: Chat, only: boolean, ask: Ask) => Promise<void>
  /** while the agent sees only what is chosen: shows it this chat, or hides one that was shown */
  show: (chat: Chat, ask: Ask) => Promise<void>
  /** the same as saveMany, but all of them or none */
  showMany: (chats: Chat[], on: boolean, ask: Ask) => Promise<Changed>
  /** lets the agent write to the chat, or takes that back; `noSend`: see useNoSend() */
  allow: (chat: Chat, noSend: boolean, ask: Ask) => Promise<void>
  /** lets a new message in the chat wake connected apps, or takes that back */
  wake: (chat: Chat) => Promise<void>
  purge: (chat: Chat) => Promise<void>
}

export const notDone = (e: unknown) => failed(tr(`It did not work: ${errorText(e)}`, `Не вийшло: ${errorText(e)}`))

/** `noLogin`: see needsLogin(). */
export function useChatActions(account: string | null, noLogin: boolean): ChatActions {
  const client = useQueryClient()
  const [busy, setBusy] = useState<ReadonlyMap<string, boolean>>(new Map())
  const reload = () => client.invalidateQueries()

  useEffect(() => {
    if (!busy.size) return
    const ask = (e: BeforeUnloadEvent) => e.preventDefault()   // leaving now would cut off what is being saved
    window.addEventListener("beforeunload", ask)
    return () => window.removeEventListener("beforeunload", ask)
  }, [busy])

  const mark = (chats: Chat[], save?: boolean) => setBusy((now) => new Map([...now, ...chats.map((c) => [c.id, save ?? c.saved] as const)]))
  const unmark = (chats: Chat[]) => setBusy((now) => new Map([...now].filter(([id]) => !chats.some((c) => c.id === id))))

  /** One after another; what went wrong with one does not stop the others. */
  async function each(list: Chat[], change: (chat: Chat) => Promise<unknown>) {
    const changed: string[] = []
    let reason = ""
    for (const c of list) {
      try { await change(c); changed.push(c.id) } catch (e) { reason = errorText(e) }
    }
    return { changed, n: changed.length, reason }
  }
  const partly = (n: number, all: number, reason: string, rest: string) => failed(tr(`Changed ${n} of ${all}: ${reason}`, `Змінено ${n} з ${all}: ${reason}`) + rest)

  return {
    busy,
    async save(chat) {
      const save = !chat.saved, lost = takenBack(0, Number(chat.wakes))
      mark([chat], save)
      try {
        await api.saveChat(account!, chat, save)
        if (save) toast.success(`"${chat.title}": ${noLogin ? tr("will be saved once you sign in", "почне зберігатись після входу")
          : tr("turning on, the history will load by itself", "вмикаю, історія завантажиться сама")}`)
        else toast.success(tr(`"${chat.title}": new messages are no longer saved`, `"${chat.title}": нове більше не зберігається`) + lost
          + (chat.n > 0 ? tr(". What is already saved stays, you can delete it in the menu next to the chat",
            ". Уже збережене лишається, видалити можна в меню біля чату") : ""), lasting(lost))
      } catch (e) { notDone(e) }
      await reload()
      unmark([chat])
    },
    async saveMany(chats, save) {
      const open = chats.filter((c) => !c.closed), closed = save ? chats.length - open.length : 0
      const passed = closed ? tr(`. Closed chats skipped: ${closed}`, `. Закритих пропущено: ${closed}`) : ""
      const list = open.filter((c) => c.saved !== save)
      mark(list, save)
      const { changed, n, reason } = await each(list, (c) => api.saveChat(account!, c, save))
      const lost = takenBack(0, save ? 0 : list.filter((c) => c.wakes && changed.includes(c.id)).length)
      if (reason) partly(n, list.length, reason, lost + passed)
      else if (list.length) toast.success((!save ? tr(`Turning off ${n} ${plural(n, "chat", "chats")}`, `Вимикаю чатів: ${n}`)
        : noLogin ? tr(`${n} ${plural(n, "chat", "chats")} will be saved once you sign in`, `Після входу ввімкну чатів: ${n}`)
          : tr(`Turning on ${n} ${plural(n, "chat", "chats")}`, `Вмикаю чатів: ${n}`)) + lost + passed, lost ? lasting(lost) : undefined)
      else if (closed && !open.length) toast.info(tr("The selected chats are closed to the agent, open them first", "Вибрані чати закрито для агента, спершу відкрий їх"))
      else toast.info(closed ? tr("The rest are saved already", "Решта вже зберігається") + passed : tr("Nothing to change in the selected chats", "Вибрані чати вже в цьому стані"))
      await reload()
      unmark(list)
      return { changed, complete: !reason }
    },
    async close(chat, only, ask) {
      const stored = chat.n > 0 ? tr(". What is already saved stays in the database, you can delete it in the menu next to the chat",
        ". Уже збережене лишається в базі, видалити можна в меню біля чату") : ""
      try {
        const done = await changeSight((cancel) => api.closeChat(account!, chat, !chat.closed, cancel), ask, (n) => takeQuestion("close", [chat], n))
        if (!done) return
        sightChanged(!chat.closed ? (chat.sees ? tr(`"${chat.title}": closed, the agent no longer sees it`, `"${chat.title}": закрито, агент його більше не бачить`)
          : tr(`"${chat.title}": closed, the agent will not see it through a folder either`, `"${chat.title}": закрито, агент не побачить його й через папку`)) + stored
          : !only || chat.chosen || chat.by_folder != null ? tr(`"${chat.title}": open to the agent again`, `"${chat.title}": знову відкрито для агента`)
            : tr(`"${chat.title}": not closed any more, but the agent sees it only once you show it`, `"${chat.title}": більше не закрито, але агент побачить його, лише коли покажеш`), done)
      } catch (e) { notDone(e) }
      await reload()
    },
    async show(chat, ask) {
      try {
        const done = await changeSight((cancel) => api.showChats(account!, [chat], !chat.chosen, cancel), ask, (n) => takeQuestion("hide", [chat], n))
        if (!done) return
        sightChanged(!chat.chosen ? tr(`"${chat.title}": the agent sees it now`, `"${chat.title}": тепер агент його бачить`)
          : tr(`"${chat.title}": the agent no longer sees it`, `"${chat.title}": агент його більше не бачить`)
            + (chat.saved ? tr(", but it is still being saved", ", але чат і далі зберігається") : ""), done)
      } catch (e) { notDone(e) }
      await reload()
    },
    async showMany(chats, on, ask) {
      const count = (test: (c: Chat) => boolean) => chats.filter(test).length
      const list = chats.filter((c) => sightOf(c, true) === (on ? "show" : "hide"))
      const never = on ? count((c) => c.closed || (c.gone && !c.chosen)) : 0, folder = on ? 0 : count((c) => sightOf(c, true) === "folder")
      const rest = never ? tr(`. Closed or no longer in Telegram, skipped: ${never}`, `. Закритих і тих, яких немає в Telegram, пропущено: ${never}`)
        : folder ? tr(`. Still seen through a folder: ${folder}`, `. Далі видно через папку: ${folder}`) : ""
      const n = list.length
      let done: SightChanged | null = null
      mark(list)
      if (n) {
        try {
          done = await changeSight((cancel) => api.showChats(account!, list, on, cancel), ask, (ahead) => takeQuestion("hide", list, ahead))
          if (done) sightChanged((on ? tr(`Shown to the agent: ${n} ${plural(n, "chat", "chats")}`, `Показано агентові чатів: ${n}`)
            : tr(`Hidden from the agent: ${n} ${plural(n, "chat", "chats")}`, `Сховано від агента чатів: ${n}`)) + rest, done)
        } catch (e) { notDone(e) }
      } else if (on && never === chats.length) toast.info(tr("These chats are closed or no longer in Telegram, they cannot be shown", "Ці чати закрито або їх уже немає в Telegram, показати їх не можна"))
      else if (on) toast.info(tr("The agent sees these chats already", "Агент уже бачить ці чати") + rest)
      else toast.info(folder ? tr(`Seen through a folder: ${folder}. Untick the folder above, or move the chats out of it in Telegram`, `Через папку видно чатів: ${folder}. Зніми позначку з папки вгорі або забери з неї чати в Telegram`)
        : tr("The agent does not see these chats as it is", "Агент і так не бачить цих чатів"))
      await reload()
      unmark(list)
      return { changed: done ? list.map((c) => c.id) : [], complete: !n || done != null }
    },
    async allow(chat, noSend, ask) {
      try {
        const done = await changeSight((cancel) => api.allowWriting(account!, chat, !chat.direct, cancel), ask, (n) => takeQuestion("take", [chat], n))
        if (!done) return
        const now = chat.direct
          ? noSend ? tr("permission to write at once taken back", "дозвіл писати одразу знято") : tr("you now confirm each message here", "тепер кожне повідомлення сюди підтверджуєш ти")
          : noSend ? tr("permission saved. It takes effect once you allow messages in the settings", "дозвіл збережено. Запрацює, коли дозволиш повідомлення в налаштуваннях")
            : tr("the agent will write here at once when you ask", "агент писатиме сюди одразу, коли попросиш")
        sightChanged(`"${chat.title}": ${now}`, done)
      } catch (e) { notDone(e) }
      await reload()
    },
    async wake(chat) {
      try {
        await api.letWake(account!, chat, !chat.wakes)
        toast.success(`"${chat.title}": ${chat.wakes ? tr("messages here wake no app any more", "повідомлення звідси більше не будять застосунків")
          : tr("a new message here now wakes the apps that have asked for it. You can see which on the Agent page",
            'нове повідомлення тут тепер будить застосунки, які про це попросили. Які саме, видно на сторінці "Агент"')}`, lasting(false))
      } catch (e) { notDone(e) }
      await reload()
    },
    async purge(chat) {
      try {
        await api.purgeChat(account!, chat)
        toast.success(tr(`"${chat.title}": deleting, this takes up to a few minutes`, `"${chat.title}": видаляю, це займе до кількох хвилин`))
      } catch (e) { notDone(e) }
      await reload()
    },
  }
}
