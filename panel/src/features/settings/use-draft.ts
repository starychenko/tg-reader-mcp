// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { useState } from "react"
import { toast } from "sonner"
import type { Question } from "@/components/confirm-dialog"
import { useShown } from "@/hooks/use-shown"
import type { Settings, SettingValue } from "@/lib/api"
import { failed, failedAway } from "@/lib/failed"
import { keepFocus } from "@/lib/keep-focus"
import { tr } from "@/lib/lang"
import { changesOf, isChanged, isLost, isTyped, rawOf, without, withValues, type Draft, type Raw } from "./draft"
import { lessQuestion } from "./level"
import { saveSettings, type Refusal } from "./save"
import { controlId } from "./setting-control"

type Values = Record<string, SettingValue>
interface Refused { question: Question; agree: NonNullable<Refusal["agree"]>; values: Values; open: boolean }

/** The changes of the page until they are saved or dropped; `onSaved` when they are saved and the page is still there. */
export function useDraft(account: string | null, settings: Settings | undefined, onSaved: () => void) {
  const client = useQueryClient(), queryKey = ["settings", account]
  const shown = useShown()
  const [draft, setDraft] = useState<Draft>({})
  const [sending, setSending] = useState<Values | null>(null)
  const [unsure, setUnsure] = useState<Values>({})   // the answer was lost: only the next load tells what is saved
  const [typing, setTyping] = useState<string | null>(null)   // the text in this control may be half of what is meant
  const [tried, setTried] = useState(false)
  const [refused, setRefused] = useState<Refused | null>(null)
  const changes = changesOf(settings?.groups ?? [], draft)
  const items = settings?.groups.flatMap((g) => g.items) ?? []

  if (Object.keys(unsure).length && !client.getQueryState(queryKey)?.isInvalidated) setUnsure({})
  // What is put back leaves the draft, or a later refresh would make a change of it. Not while it is unknown what the server
  // has: a value on its way there, waiting for a yes or lost.
  const unknown = { ...unsure, ...sending, ...(refused?.open && refused.values) }
  const back = items.filter((s) => s.key in draft && s.key !== typing && !(s.key in unknown) && !isChanged(s, draft[s.key]))
  if (back.length) setDraft(without(draft, back.map((s) => s.key)))

  async function send(attempt: () => Promise<Refusal | null>, values: Values) {
    setSending(values)
    const refusal = await attempt()
    if (!refusal) {
      await client.cancelQueries({ queryKey })   // an answer from before the saving would bring the old values back
      client.setQueryData<Settings>(queryKey, (now) => now && withValues(now, values))
      setUnsure((now) => without(now, Object.keys(values)))
      setTried(false)
      toast.success(tr("Saved, it takes effect in a minute or two", "Збережено, запрацює за хвилину-дві"))
      if (shown.current) onSaved()
      void client.invalidateQueries()
    } else if (!shown.current) {   // nowhere to ask
      failedAway(tr("Settings", "Налаштування"), tr("saved", "збережено"), refusal.error, refusal.answered)
      void client.invalidateQueries({ queryKey })   // what is shown on the way back is what the server has
    } else {
      if (refusal.agree) setRefused({
        question: refusal.ahead ? lessQuestion(refusal.ahead) : {
          title: tr("Delete a part of what is saved?", "Видалити частину збереженого?"), yes: tr("Reduce and delete", "Зменшити і видалити"),
          text: tr(`The new values are smaller, so ${refusal.error}. This cannot be undone.`, `Нові значення менші, тож ${refusal.error}. Це назавжди.`),
        },
        agree: refusal.agree, values, open: true,
      })
      else failed(tr(`It did not work: ${refusal.error}`, `Не вийшло: ${refusal.error}`))
      if (!refusal.answered) {
        // if that load shows it saved after all, the bar goes away with its button
        void client.invalidateQueries({ queryKey }).then(() => { if (shown.current) keepFocus() })
        setUnsure((now) => ({ ...now, ...values }))
      }
    }
    setSending(null)
  }

  return {
    draft, changes, saving: sending != null, tried, refused,
    /** What leaving the page now would lose, and is there anything the server may have saved without the page knowing. */
    lost: isLost(settings, draft, sending ?? {}), unsure: Object.keys(unsure).some((key) => !(key in (sending ?? {}))),
    change(key: string, raw: Raw) {
      if (items.some((s) => s.key === key && isTyped(s))) setTyping(key)
      setDraft((now) => ({ ...now, [key]: raw }))
    },
    /** The text is complete now. */
    leave() { setTyping(null) },
    /** What may be saved after all is put back, not forgotten: if the next load shows it saved, the old value is a change. */
    undo() {
      setDraft(Object.fromEntries(items.filter((s) => s.key in unsure).map((s) => [s.key, rawOf(s)])))
      setTried(false)
    },
    save() {
      const wrong = items.find((s) => s.key in changes.errors)
      if (wrong) { setTried(true); document.getElementById(controlId(wrong.key))?.focus(); return }
      void send(() => saveSettings(account!, changes.values), changes.values)
    },
    agree(tick?: boolean) { if (refused) void send(() => refused.agree(tick), refused.values) },
    disagree() { setRefused((now) => now && { ...now, open: false }) },
  }
}
