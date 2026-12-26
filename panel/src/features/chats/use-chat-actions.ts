// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { useEffect, useState } from "react"
import { toast } from "sonner"
import { api, errorText, type Chat } from "@/lib/api"
import { failed } from "@/lib/failed"

export interface ChatActions {
  /** what is being saved now and to what: the switches show it at once */
  busy: ReadonlyMap<string, boolean>
  save: (chat: Chat) => Promise<void>
  /** returns the ids that were changed; all of them went well when `complete` */
  saveMany: (chats: Chat[], save: boolean) => Promise<{ changed: string[]; complete: boolean }>
  /** closes an open chat to the agent, opens a closed one */
  close: (chat: Chat) => Promise<void>
  /** lets the agent write to the chat, or takes that back; `noSend`: see useNoSend() */
  allow: (chat: Chat, noSend: boolean) => Promise<void>
  purge: (chat: Chat) => Promise<void>
}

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
        if (save) toast.success(`"${chat.title}": ${noLogin ? "почне зберігатись після входу" : "вмикаю, історія завантажиться сама"}`)
        else toast.success(`"${chat.title}": нове більше не зберігається`
          + (chat.n > 0 ? ". Уже збережене лишається, видалити можна в меню біля чату" : ""), { duration: 8_000 })
      } catch (e) { failed(`Не вийшло: ${errorText(e)}`) }
      await reload()
      unmark([chat])
    },
    async saveMany(chats, save) {
      const open = chats.filter((c) => !c.closed), closed = save ? chats.length - open.length : 0
      const passed = closed ? `. Закритих пропущено: ${closed}` : ""
      const list = open.filter((c) => c.saved !== save), changed: string[] = []
      let reason = ""
      mark(list, save)
      for (const c of list) {
        try { await api.saveChat(account!, c, save); changed.push(c.id) } catch (e) { reason = errorText(e) }
      }
      if (reason) failed(`Змінено ${changed.length} з ${list.length}: ${reason}${passed}`)
      else if (list.length) toast.success(`${!save ? "Вимикаю" : noLogin ? "Після входу ввімкну" : "Вмикаю"} чатів: ${changed.length}${passed}`)
      else if (closed && !open.length) toast.info("Вибрані чати закрито для агента, спершу відкрий їх")
      else toast.info(closed ? `Решта вже зберігається${passed}` : "Вибрані чати вже в цьому стані")
      await reload()
      unmark(list)
      return { changed, complete: !reason }
    },
    async close(chat) {
      try {
        await api.closeChat(account!, chat, !chat.closed)
        if (chat.closed) toast.success(`"${chat.title}": знову відкрито для агента`)
        else toast.success(`"${chat.title}": закрито, агент його більше не бачить`
          + (chat.n > 0 ? ". Уже збережене лишається в базі, видалити можна в меню біля чату" : ""), { duration: 8_000 })
      } catch (e) { failed(`Не вийшло: ${errorText(e)}`) }
      await reload()
    },
    async allow(chat, noSend) {
      try {
        await api.allowWriting(account!, chat, !chat.direct)
        toast.success(`"${chat.title}": ${chat.direct ? noSend ? "дозвіл писати одразу знято" : "тепер кожне повідомлення сюди підтверджуєш ти"
          : noSend ? "дозвіл збережено. Запрацює, коли дозволиш повідомлення в налаштуваннях" : "агент писатиме сюди одразу, коли попросиш"}`, { duration: 8_000 })
      } catch (e) { failed(`Не вийшло: ${errorText(e)}`) }
      await reload()
    },
    async purge(chat) {
      try {
        await api.purgeChat(account!, chat)
        toast.success(`"${chat.title}": видаляю, це займе до кількох хвилин`)
      } catch (e) { failed(`Не вийшло: ${errorText(e)}`) }
      await reload()
    },
  }
}
