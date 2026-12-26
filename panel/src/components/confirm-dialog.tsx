// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useState, type ReactNode } from "react"
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { Checkbox } from "@/components/ui/checkbox"
import { tr } from "@/lib/lang"

export interface Question {
  title: string; yes: string; no?: string
  /** paragraphs are apart by an empty line */
  text: string
  /** nothing is lost by the yes: its button is not red */
  calm?: boolean
  /** something more to be done with it unless the owner takes this mark away; the yes tells whether it is there */
  tick?: string
  /** what it is about, when that takes more than a text */
  more?: ReactNode
}

/** Anew each time the window opens. */
function Body({ question, onYes }: { question: Question | null; onYes: (tick?: boolean) => void }) {
  const [tick, setTick] = useState(true)
  return (
    <>
      <AlertDialogHeader>
        <AlertDialogTitle>{question?.title}</AlertDialogTitle>
        <AlertDialogDescription className="wrap-anywhere whitespace-pre-line">{question?.text}</AlertDialogDescription>
      </AlertDialogHeader>
      {question?.more}
      {question?.tick && (
        <label className="flex items-center gap-2.5 text-sm max-sm:justify-center touch:min-h-10">
          <Checkbox checked={tick} onCheckedChange={(v) => setTick(v === true)} />{question.tick}
        </label>
      )}
      <AlertDialogFooter>
        <AlertDialogCancel>{question?.no ?? tr("Cancel", "Скасувати")}</AlertDialogCancel>
        <AlertDialogAction variant={question?.calm ? "default" : "destructive"} onClick={() => onYes(question?.tick ? tick : undefined)}>{question?.yes}</AlertDialogAction>
      </AlertDialogFooter>
    </>
  )
}

/** Asks before something that cannot be taken back or opens a door. The question stays while the window fades out. */
export function ConfirmDialog({ question, open, onYes, onClose, onCloseAutoFocus }: {
  question: Question | null; open: boolean; onYes: (tick?: boolean) => void; onClose: () => void; onCloseAutoFocus: (e: Event) => void
}) {
  return (
    <AlertDialog open={open} onOpenChange={(v) => { if (!v) onClose() }}>
      {/* a long question on a low screen: it is scrolled, with its title and its buttons */}
      <AlertDialogContent className="max-h-[calc(100dvh-2rem)] overflow-y-auto" onCloseAutoFocus={onCloseAutoFocus}>
        {/* fading out, it still takes presses: a double click is one yes */}
        <Body question={question} onYes={(tick) => { if (open) onYes(tick) }} />
      </AlertDialogContent>
    </AlertDialog>
  )
}
