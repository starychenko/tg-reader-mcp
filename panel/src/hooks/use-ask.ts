// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useEffect, useRef, useState, type ComponentProps } from "react"
import type { ConfirmDialog, Question } from "@/components/confirm-dialog"
import { useShown } from "@/hooks/use-shown"
import { failed } from "@/lib/failed"
import { tr } from "@/lib/lang"
import { useReturnFocus } from "@/lib/return-focus"

/** Null: no. A yes tells whether the mark of the question is there, undefined when it has none. */
export type Said = boolean | undefined | null
type Back = NonNullable<Parameters<typeof useReturnFocus>[0]>
/** `back`: where the keyboard goes when what was pressed is gone by then. */
export type Ask = (question: Question, back?: Back) => Promise<Said>

/** The window of a page for what goes on only once the owner has answered: `dialog` is for its ConfirmDialog. */
export function useAsk() {
  const [asking, setAsking] = useState<{ question: Question; open: boolean } | null>(null)
  const shown = useShown(), answer = useRef<((said: Said) => void) | null>(null), instead = useRef<Back>(null)
  const focus = useReturnFocus(() => instead.current?.())
  useEffect(() => () => answer.current?.(null), [])   // the page is hidden, not gone: Back answers no

  const ask: Ask = async (question, back) => {
    if (!shown.current || answer.current) {   // the page was left before the question, or there is another one on it
      failed(tr(`Nothing is changed, a question was left without an answer. ${question.title} ${question.text}`, `Нічого не змінено, питання лишилось без відповіді. ${question.title} ${question.text}`))
      return null
    }
    instead.current = back ?? null
    focus.remember()
    const said = await new Promise<Said>((resolve) => { answer.current = resolve; setAsking({ question, open: true }) })
    answer.current = null
    setAsking({ question, open: false })
    return said
  }
  const dialog: ComponentProps<typeof ConfirmDialog> = {
    question: asking?.question ?? null, open: !!asking?.open, onYes: (tick) => answer.current?.(tick), onClose: () => answer.current?.(null),
    onCloseAutoFocus: focus.onCloseAutoFocus,
  }
  return { ask, dialog }
}
