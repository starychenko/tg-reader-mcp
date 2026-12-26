// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement, type ReactElement, type ReactNode } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it, vi } from "vitest"
import type { Checkbox } from "@/components/ui/checkbox"
import { ConfirmDialog, type Question } from "./confirm-dialog"

const seen = vi.hoisted(() => ({ yes: () => {}, box: null as Parameters<typeof Checkbox>[0] | null, tick: true }))
// One mark is all the state there is: it lives outside, and every look at the window is a new drawing.
vi.mock("react", async (original) => ({ ...await original<typeof import("react")>(), useState: () => [seen.tick, (now: boolean) => { seen.tick = now }] }))
vi.mock("@/components/ui/checkbox", () => ({ Checkbox: (props: typeof seen.box) => { seen.box = props; return null } }))
vi.mock("@/components/ui/alert-dialog", () => {
  const Part = ({ children }: { children?: ReactNode }) => children as ReactElement
  return {
    AlertDialog: Part, AlertDialogCancel: Part, AlertDialogContent: Part, AlertDialogDescription: Part, AlertDialogFooter: Part, AlertDialogHeader: Part, AlertDialogTitle: Part,
    AlertDialogAction: ({ onClick, children }: { onClick: () => void; children: ReactNode }) => { seen.yes = onClick; return children },
  }
})

it("tells with the yes whether the mark is still there", () => {
  const question: Question = { title: "Закрити?", text: "", yes: "Закрити" }, onYes = vi.fn()
  const draw = (more: Partial<Question>) =>
    renderToStaticMarkup(createElement(ConfirmDialog, { question: { ...question, ...more }, open: true, onYes, onClose: vi.fn(), onCloseAutoFocus: vi.fn() }))
  draw({}); seen.yes()   // there is none to tell of
  expect(seen.box).toBeNull()
  // it stands under what the question is about
  expect(draw({ tick: "Скасувати ці повідомлення", more: createElement("ul", null, "Склад") })).toMatch(/Закрити\?.*<ul>Склад<\/ul>.*Скасувати ці повідомлення/)
  seen.yes()
  seen.box!.onCheckedChange!(false)
  draw({ tick: "Скасувати ці повідомлення" })
  expect(seen.box!.checked).toBe(false)
  seen.yes()
  expect(onYes.mock.calls).toEqual([[undefined], [true], [false]])
})

it("takes one yes: a second press, while the window fades out, does nothing", () => {
  const onYes = vi.fn(), draw = (open: boolean) => renderToStaticMarkup(createElement(ConfirmDialog, {
    question: { title: "Видалити?", text: "", yes: "Видалити", tick: "Скасувати ці повідомлення", more: "Склад" }, open, onYes, onClose: vi.fn(), onCloseAutoFocus: vi.fn(),
  }))
  draw(true); seen.yes()
  expect(onYes).toHaveBeenCalledOnce()
  draw(false); seen.yes()
  expect(onYes).toHaveBeenCalledOnce()
})
