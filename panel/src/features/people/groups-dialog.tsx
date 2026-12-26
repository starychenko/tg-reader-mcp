// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { TagsIcon } from "lucide-react"
import { useEffect, useRef, useState } from "react"
import { toast } from "sonner"
import { ConfirmDialog, type Question } from "@/components/confirm-dialog"
import { Nothing } from "@/components/nothing"
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { api, errorText, type PeopleGroup, type Person } from "@/lib/api"
import { failed } from "@/lib/failed"
import { inRow } from "@/lib/keep-focus"
import { tr } from "@/lib/lang"
import { useReturnFocus } from "@/lib/return-focus"
import { GroupForm } from "./group-form"
import { GroupRow, type RowEdit } from "./group-row"
import { deleteQuestion, mergeQuestion } from "./groups"
import { SHEET } from "./person-dialog"

/** All the groups of people. The caller gives each opening its own key: a row left open for editing is not there the next time. */
export function GroupsDialog({ account, people, groups, open, onClose, onCloseAutoFocus }: {
  account: string; people: Person[]; groups: PeopleGroup[]; open: boolean; onClose: () => void; onCloseAutoFocus: (e: Event) => void
}) {
  const client = useQueryClient()
  const title = useRef<HTMLHeadingElement>(null), list = useRef<HTMLDivElement>(null)
  const last = useRef({ id: 0, row: 0 })   // the group something was done with, and its place
  const [editing, setEditing] = useState<{ id: number; how: RowEdit } | null>(null)
  const [asking, setAsking] = useState<{ question: Question; yes: () => void; open: boolean } | null>(null)
  const [busy, setBusy] = useState<number | null>(null)

  /** The row of that group, or the one in the place it has left. */
  const sameRow = () => {
    const at = groups.findIndex((g) => g.id === last.current.id)
    return inRow(list.current, at < 0 ? last.current.row : at, "button") ?? list.current?.querySelector("input")
  }
  const focus = useReturnFocus(sameRow)
  useEffect(() => {
    // what was pressed has left with its row or its form, and the window has taken the focus: the keyboard goes on from the list
    const at = document.activeElement
    if (last.current.id && (at === document.body || at?.matches("[role=dialog]"))) sameRow()?.focus({ preventScroll: true })
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when the rows have changed
  }, [groups, editing])

  async function change(g: PeopleGroup, ask: () => Promise<unknown>, done: string) {
    setBusy(g.id)
    setEditing(null)
    try {
      await ask()
      toast.success(done)
    } catch (e) { failed(tr(`It did not work: ${errorText(e)}`, `Не вийшло: ${errorText(e)}`)) }
    await client.invalidateQueries({ queryKey: ["people"] })
    setBusy(null)
  }
  const ask = (question: Question, yes: () => void) => { focus.remember(); setAsking({ question, yes, open: true }) }
  const merge = (g: PeopleGroup, into: PeopleGroup) => ask(mergeQuestion(g, into, people),
    () => void change(g, () => api.mergeGroup(account, g.id, into.id), tr(`"${g.name}" merged into "${into.name}"`, `"${g.name}" обʼєднано з "${into.name}"`)))
  const remove = (g: PeopleGroup) => ask(deleteQuestion(g),
    () => void change(g, () => api.deleteGroup(account, g.id), tr(`Group "${g.name}" deleted`, `Групу "${g.name}" видалено`)))

  return (
    <Dialog open={open} onOpenChange={(v) => { if (!v) onClose() }}>
      <DialogContent className={`flex max-h-[92dvh] flex-col sm:max-w-md ${SHEET}`} onCloseAutoFocus={onCloseAutoFocus} onInteractOutside={(e) => e.preventDefault()}
        onOpenAutoFocus={(e) => { e.preventDefault(); title.current?.focus() }} onEscapeKeyDown={(e) => { if (editing) { e.preventDefault(); setEditing(null) } }}>
        <DialogHeader className="text-left">
          <DialogTitle ref={title} tabIndex={-1} className="outline-none">{tr("Groups of people", "Групи людей")}</DialogTitle>
          <DialogDescription>{tr("They tell the agent who belongs where. They are not Telegram chats.",
            "За ними агент знає, хто до чого належить. Це не чати Telegram.")}</DialogDescription>
        </DialogHeader>
        <div ref={list} className="contents">
          <GroupForm account={account} groups={groups} open={open} />
          {!groups.length ? <Nothing icon={TagsIcon} title={tr("There are no groups of people yet", "Груп людей ще немає")}
            text={tr("Put people together by team, topic or project, and you can ask the agent about all of them at once.",
              "Збери людей за командою, темою чи проєктом, і агента можна буде питати про всіх разом.")} /> : (
            <ul data-rows className="-mx-6 -mb-6 min-h-0 divide-y overflow-y-auto border-t px-6 pb-3">
              {groups.map((g, row) => (
                <GroupRow key={g.id} {...{ account, groups, open }} group={g} how={editing?.id === g.id ? editing.how : null} busy={busy === g.id}
                  onOpen={(how) => { last.current = { id: g.id, row }; setEditing(how && { id: g.id, how }) }}
                  onMerge={(into) => { last.current = { id: g.id, row }; merge(g, into) }} onDelete={() => { last.current = { id: g.id, row }; remove(g) }} />
              ))}
            </ul>
          )}
        </div>
        <ConfirmDialog question={asking?.question ?? null} open={!!asking?.open} onYes={() => asking?.yes()} onClose={() => setAsking((now) => now && { ...now, open: false })}
          onCloseAutoFocus={focus.onCloseAutoFocus} />
      </DialogContent>
    </Dialog>
  )
}
