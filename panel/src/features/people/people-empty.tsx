// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { CheckCheckIcon, SearchXIcon, TagsIcon, UsersIcon } from "lucide-react"
import { Nothing } from "@/components/nothing"
import { Button } from "@/components/ui/button"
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
    <Nothing icon={SearchXIcon} title="За таким пошуком нікого немає" text="Спробуй іншу вкладку або частину імені, ролі чи назви групи.">
      <Button variant="outline" size="sm" onClick={onClear}>Очистити пошук</Button>
      {grouped && <Button variant="outline" size="sm" onClick={onAll}>Шукати в усіх групах</Button>}
    </Nothing>
  )
  if (view === "fresh") return <Nothing icon={CheckCheckIcon} title="Непідписаних немає" text="Агент знає всіх, хто писав у збережених чатах за останній місяць." />
  const team = view === "team"
  if (grouped) return (
    <Nothing icon={TagsIcon} title={team ? "З твоєї команди тут нікого немає" : "У цій групі нікого немає"} text="Щоб додати людину, відкрий її запис і вибери групу.">
      <Button variant="outline" size="sm" onClick={onAll}>Показати всіх</Button>
    </Nothing>
  )
  return (
    <Nothing icon={UsersIcon} title="Тут поки порожньо" text={team ? 'Познач "З моєї команди" у записі людини.' : "Підпиши людей, і агент знатиме, хто є хто."}>
      {fresh > 0 ? <Button size="sm" onClick={() => onView("fresh")}>Показати непідписаних</Button>
        : team && <Button variant="outline" size="sm" onClick={() => onView("all")}>Відкрити довідник</Button>}
    </Nothing>
  )
}
