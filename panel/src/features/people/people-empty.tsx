// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { CheckCheckIcon, SearchXIcon, TagsIcon, UsersIcon } from "lucide-react"
import { Nothing } from "@/components/nothing"
import { Button } from "@/components/ui/button"
import { tr } from "@/lib/lang"
import type { PeopleView } from "./people"

export function PeopleEmpty({ view, query, grouped, fresh, onView, onAll, onClear }: {
  view: PeopleView; query: string
  /** only the people of one group are shown */
  grouped: boolean
  /** how many wait for a name */
  fresh: number
  onView: (view: PeopleView) => void; onAll: () => void; onClear: () => void
}) {
  if (query.trim()) return (
    <Nothing icon={SearchXIcon} title={tr("Nobody matches this search", "За таким пошуком нікого немає")}
      text={tr("Try another tab or a part of a name, a role or a group.", "Спробуй іншу вкладку або частину імені, ролі чи назви групи.")}>
      <Button variant="outline" size="sm" onClick={onClear}>{tr("Clear the search", "Очистити пошук")}</Button>
      {grouped && <Button variant="outline" size="sm" onClick={onAll}>{tr("Search in all groups", "Шукати в усіх групах")}</Button>}
    </Nothing>
  )
  if (view === "fresh") return (
    <Nothing icon={CheckCheckIcon} title={tr("Nobody is left to add", "Непідписаних немає")}
      text={tr("The agent knows everybody who wrote in the saved chats in the last month.", "Агент знає всіх, хто писав у збережених чатах за останній місяць.")} />
  )
  const team = view === "team"
  if (grouped) return (
    <Nothing icon={TagsIcon} title={team ? tr("Nobody from your team is here", "З твоєї команди тут нікого немає") : tr("There is nobody in this group", "У цій групі нікого немає")}
      text={tr("To add a person, open their entry and choose the group.", "Щоб додати людину, відкрий її запис і вибери групу.")}>
      <Button variant="outline" size="sm" onClick={onAll}>{tr("Show everybody", "Показати всіх")}</Button>
    </Nothing>
  )
  return (
    <Nothing icon={UsersIcon} title={tr("Nobody here yet", "Тут поки порожньо")}
      text={team ? tr(`Tick "On my team" in the person's entry.`, 'Познач "З моєї команди" у записі людини.')
        : tr("Add people, and the agent will know who is who.", "Підпиши людей, і агент знатиме, хто є хто.")}>
      {fresh > 0 ? <Button size="sm" onClick={() => onView("fresh")}>{tr("Show those not added", "Показати непідписаних")}</Button>
        : team && <Button variant="outline" size="sm" onClick={() => onView("all")}>{tr("Open the directory", "Відкрити довідник")}</Button>}
    </Nothing>
  )
}
