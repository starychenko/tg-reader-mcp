// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { ReactNode } from "react"
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription, AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { tr } from "@/lib/lang"

export interface Question {
  title: string; text: string; yes: string; no?: string
  /** nothing is lost by the yes: its button is not red */
  calm?: boolean
}

/** Asks before something that cannot be taken back or opens a door. The question stays while the window fades out. */
export function ConfirmDialog({ question, open, onYes, onClose, onCloseAutoFocus, children }: {
  question: Question | null; open: boolean; onYes: () => void; onClose: () => void; onCloseAutoFocus: (e: Event) => void
  /** what the question is about, when it takes more than a text */
  children?: ReactNode
}) {
  return (
    <AlertDialog open={open} onOpenChange={(v) => { if (!v) onClose() }}>
      <AlertDialogContent onCloseAutoFocus={onCloseAutoFocus}>
        <AlertDialogHeader>
          <AlertDialogTitle>{question?.title}</AlertDialogTitle>
          <AlertDialogDescription className="wrap-anywhere">{question?.text}</AlertDialogDescription>
        </AlertDialogHeader>
        {children}
        <AlertDialogFooter>
          <AlertDialogCancel>{question?.no ?? tr("Cancel", "Скасувати")}</AlertDialogCancel>
          {/* fading out, it still takes presses: a double click is one yes */}
          <AlertDialogAction variant={question?.calm ? "default" : "destructive"} onClick={() => { if (open) onYes() }}>{question?.yes}</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}
