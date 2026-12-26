// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { cn } from "@/lib/utils"
import { ChatMenu, ChatNote, PickBox, SaveSwitch, SeeMark, WakeMark, WriteMark, type ChatItemProps } from "./chat-parts"
import { factsOf, originOf } from "./describe"

function ChatCard(props: ChatItemProps) {
  const { chat: c, picked } = props
  return (
    <li className={cn("flex gap-3 p-3", picked && "bg-primary/6 dark:bg-primary/12")}>
      <div className="pt-0.5"><PickBox {...props} /></div>
      <div className="flex min-w-0 flex-1 flex-col gap-x-4 gap-y-1.5 text-xs text-muted-foreground @xl:flex-row @xl:justify-between">
        <div className="min-w-0">
          <div className="line-clamp-2 text-sm leading-snug font-medium break-words text-foreground">{c.title}</div>
          <div>{originOf(c)}</div>
          <div className="mt-1.5 flex flex-wrap gap-1.5 empty:hidden"><ChatNote {...props} /><SeeMark {...props} /><WriteMark {...props} /><WakeMark {...props} /></div>
        </div>
        <div className="space-y-0.5 tabular-nums @xl:shrink-0 @xl:pt-0.5 @xl:text-right">
          {factsOf(c).map((line) => <p key={line[0]} className="flex flex-wrap gap-x-3 @xl:justify-end">{line.map((fact) => <span key={fact} className="whitespace-nowrap">{fact}</span>)}</p>)}
        </div>
      </div>
      <div className="flex shrink-0 flex-col items-end justify-between gap-1.5 pt-0.5 @xl:w-21 @xl:flex-row @xl:items-center @xl:justify-start @xl:gap-3"><SaveSwitch {...props} /><ChatMenu {...props} /></div>
    </li>
  )
}

/** The chats where the table does not fit: a phone, or a tablet with the wide sidebar. */
export function ChatsList({ items }: { items: ChatItemProps[] }) {
  return <ul data-rows className="divide-y overflow-hidden rounded-lg border">{items.map((item) => <ChatCard key={item.chat.id} {...item} />)}</ul>
}
