// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { useEffect, useState } from "react"
import { toast } from "sonner"
import { api, errorText, type Chat } from "@/lib/api"
import { failed } from "@/lib/failed"
import { plural } from "@/lib/format"
import { tr } from "@/lib/lang"
import { stillAhead } from "@/lib/scheduled"

export interface ChatActions {
  /** what is being saved now and to what: the switches show it at once */
  busy: ReadonlyMap<string, boolean>
  save: (chat: Chat) => Promise<void>
  /** returns the ids that were changed; all of them went well when `complete` */
  saveMany: (chats: Chat[], save: boolean) => Promise<{ changed: string[]; complete: boolean }>
  /** closes an open chat to the agent, opens a closed one. Returns how many messages scheduled there are still to be sent when nothing is
   *  done before the owner has said whether to `cancel` them, else 0; the next one too */
  close: (chat: Chat, cancel?: boolean) => Promise<number>
  /** lets the agent write to the chat, or takes that back; `noSend`: see useNoSend() */
  allow: (chat: Chat, noSend: boolean, cancel?: boolean) => Promise<number>
  purge: (chat: Chat) => Promise<void>
}

const notDone = (e: unknown) => failed(tr(`It did not work: ${errorText(e)}`, `Не вийшло: ${errorText(e)}`))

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

  const mark = (chats: Chat[], save: boolean) => setBusy((now) => new Map([...now, ...chats.map((c) => [c.id, save] as const)]))
  const unmark = (chats: Chat[]) => setBusy((now) => new Map([...now].filter(([id]) => !chats.some((c) => c.id === id))))

  return {
    busy,
    async save(chat) {
      const save = !chat.saved
      mark([chat], save)
      try {
        await api.saveChat(account!, chat, save)
        if (save) toast.success(`"${chat.title}": ${noLogin ? tr("will be saved once you sign in", "почне зберігатись після входу")
          : tr("turning on, the history will load by itself", "вмикаю, історія завантажиться сама")}`)
        else toast.success(tr(`"${chat.title}": new messages are no longer saved`, `"${chat.title}": нове більше не зберігається`)
          + (chat.n > 0 ? tr(". What is already saved stays, you can delete it in the menu next to the chat",
            ". Уже збережене лишається, видалити можна в меню біля чату") : ""), { duration: 8_000 })
      } catch (e) { notDone(e) }
      await reload()
      unmark([chat])
    },
    async saveMany(chats, save) {
      const open = chats.filter((c) => !c.closed), closed = save ? chats.length - open.length : 0
      const passed = closed ? tr(`. Closed chats skipped: ${closed}`, `. Закритих пропущено: ${closed}`) : ""
      const list = open.filter((c) => c.saved !== save), changed: string[] = []
      let reason = ""
      mark(list, save)
      for (const c of list) {
        try { await api.saveChat(account!, c, save); changed.push(c.id) } catch (e) { reason = errorText(e) }
      }
      const n = changed.length
      if (reason) failed(tr(`Changed ${n} of ${list.length}: ${reason}`, `Змінено ${n} з ${list.length}: ${reason}`) + passed)
      else if (list.length) toast.success((!save ? tr(`Turning off ${n} ${plural(n, "chat", "chats")}`, `Вимикаю чатів: ${n}`)
        : noLogin ? tr(`${n} ${plural(n, "chat", "chats")} will be saved once you sign in`, `Після входу ввімкну чатів: ${n}`)
          : tr(`Turning on ${n} ${plural(n, "chat", "chats")}`, `Вмикаю чатів: ${n}`)) + passed)
      else if (closed && !open.length) toast.info(tr("The selected chats are closed to the agent, open them first", "Вибрані чати закрито для агента, спершу відкрий їх"))
      else toast.info(closed ? tr("The rest are saved already", "Решта вже зберігається") + passed : tr("Nothing to change in the selected chats", "Вибрані чати вже в цьому стані"))
      await reload()
      unmark(list)
      return { changed, complete: !reason }
    },
    async close(chat, cancel) {
      try {
        await api.closeChat(account!, chat, !chat.closed, cancel)
        if (chat.closed) toast.success(tr(`"${chat.title}": open to the agent again`, `"${chat.title}": знову відкрито для агента`))
        else toast.success(tr(`"${chat.title}": closed, the agent no longer sees it`, `"${chat.title}": закрито, агент його більше не бачить`)
          + (chat.n > 0 ? tr(". What is already saved stays in the database, you can delete it in the menu next to the chat",
            ". Уже збережене лишається в базі, видалити можна в меню біля чату") : ""), { duration: 8_000 })
      } catch (e) {
        if (stillAhead(e)) return stillAhead(e)
        notDone(e)
      }
      await reload()
      return 0
    },
    async allow(chat, noSend, cancel) {
      try {
        await api.allowWriting(account!, chat, !chat.direct, cancel)
        const now = chat.direct
          ? noSend ? tr("permission to write at once taken back", "дозвіл писати одразу знято") : tr("you now confirm each message here", "тепер кожне повідомлення сюди підтверджуєш ти")
          : noSend ? tr("permission saved. It takes effect once you allow messages in the settings", "дозвіл збережено. Запрацює, коли дозволиш повідомлення в налаштуваннях")
            : tr("the agent will write here at once when you ask", "агент писатиме сюди одразу, коли попросиш")
        toast.success(`"${chat.title}": ${now}`, { duration: 8_000 })
      } catch (e) {
        if (stillAhead(e)) return stillAhead(e)
        notDone(e)
      }
      await reload()
      return 0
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
