// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { CircleAlertIcon, RotateCwIcon } from "lucide-react"
import { useLayoutEffect, useRef } from "react"
import { BusyButton } from "@/components/busy-button"
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { keepFocus } from "@/lib/keep-focus"
import { tr } from "@/lib/lang"

export function LoadError({ title, text, onRetry, busy }: { title: string; text: string; onRetry: () => void; busy: boolean }) {
  const button = useRef<HTMLButtonElement>(null)
  // Once the retry works, the notice goes away with the button: the keyboard goes on from what comes in its place, not from
  // the menu. The cleanup of a layout effect still finds the button in the page.
  useLayoutEffect(() => {
    const { current } = button
    return () => {
      const content = current?.closest<HTMLElement>("[tabindex='-1']")
      if (document.activeElement === current) keepFocus(() => content)
    }
  }, [])
  return (
    <Alert variant="destructive">
      <CircleAlertIcon />
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription>
        <p className="first-letter:uppercase">{text}</p>
        <BusyButton ref={button} variant="outline" size="sm" className="mt-2 text-foreground" onClick={onRetry} busy={busy}>
          <RotateCwIcon className={busy ? "animate-spin" : undefined} /> {tr("Try again", "Спробувати ще раз")}
        </BusyButton>
      </AlertDescription>
    </Alert>
  )
}
