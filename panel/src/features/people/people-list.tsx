// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { messages } from "@/lib/format"
import { tr } from "@/lib/lang"
import { keyOf } from "./people"
import { EditButton, GroupBadges, PersonAvatar, PersonFlags, type PersonItemProps } from "./person-parts"

function PersonCard(props: PersonItemProps) {
  const p = props.person
  return (
    <li className="flex gap-3 p-3">
      <PersonAvatar name={p.name} />
      <div className="min-w-0 flex-1 text-xs text-muted-foreground">
        <div className="text-sm leading-snug font-medium break-words text-foreground">{p.name}</div>
        {p.role && <div className="text-sm break-words text-foreground/80">{p.role}</div>}
        <div className="mt-0.5 flex flex-wrap gap-x-3">
          {p.username && <span>@{p.username}</span>}
          {p.n > 0 && <span className="whitespace-nowrap tabular-nums">{tr(`${messages(p.n)} a month`, `${messages(p.n)} за місяць`)}</span>}
        </div>
        {p.note && <div className="mt-0.5 break-words">{p.note}</div>}
        <div className="mt-1.5 flex flex-wrap gap-1.5 empty:hidden"><GroupBadges groups={p.groups} /><PersonFlags person={p} /></div>
      </div>
      <div className="-mt-1 -mr-1 shrink-0"><EditButton {...props} narrow /></div>
    </li>
  )
}

export const PeopleList = ({ items }: { items: PersonItemProps[] }) =>
  <ul data-rows className="divide-y overflow-hidden rounded-lg border">{items.map((item) => <PersonCard key={keyOf(item.person)} {...item} />)}</ul>
