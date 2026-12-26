// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement, Fragment, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import { ConfirmDialog } from "./confirm-dialog"

const press = vi.hoisted(() => [] as (() => void)[])
vi.mock("@/components/ui/alert-dialog", () => {
  const Part = ({ children }: { children?: ReactNode }) => createElement(Fragment, null, children)
  return {
    AlertDialog: Part, AlertDialogContent: Part, AlertDialogHeader: Part, AlertDialogTitle: Part, AlertDialogDescription: Part, AlertDialogFooter: Part, AlertDialogCancel: Part,
    AlertDialogAction: ({ onClick }: { onClick: () => void }) => { press.push(onClick); return null },
  }
})

it("takes one yes: a second press, while the window fades out, does nothing", () => {
  const onYes = vi.fn(), draw = (open: boolean) => renderToStaticMarkup(createElement(ConfirmDialog, {
    question: { title: "Видалити?", text: "", yes: "Видалити" }, open, onYes, onClose: vi.fn(), onCloseAutoFocus: vi.fn(),
  }))
  draw(true); press.pop()!()
  expect(onYes).toHaveBeenCalledOnce()
  draw(false); press.pop()!()
  expect(onYes).toHaveBeenCalledOnce()
})
