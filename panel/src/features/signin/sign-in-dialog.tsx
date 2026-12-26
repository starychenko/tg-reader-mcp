// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { Dialog } from "@/components/ui/dialog"
import { SignInContent } from "./sign-in-content"
import type { SignInWindow } from "./use-sign-in"

export function SignInDialog({ window, isOpen, onClose }: { window: SignInWindow | null; isOpen: boolean; onClose: () => void }) {
  return (
    <Dialog open={isOpen} onOpenChange={(open) => { if (!open) onClose() }}>
      {window && <SignInContent key={window.key} signIn={window.signIn} onClose={onClose} onCloseAutoFocus={window.onCloseAutoFocus} />}
    </Dialog>
  )
}
