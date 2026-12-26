// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { BotIcon, CircleOffIcon, EllipsisIcon, LightbulbIcon, LoaderIcon, LockIcon, LockOpenIcon, MegaphoneIcon, PenLineIcon, PenOffIcon, Trash2Icon, UserIcon, UsersIcon, type LucideIcon } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Switch } from "@/components/ui/switch"
import { useMenu } from "@/hooks/use-menu"
import type { Chat } from "@/lib/api"
import { tr } from "@/lib/lang"
import { canAllow, canPurge, canSwitch, noteOf, writeMark } from "./describe"

/** What a row of the table and a card of the narrow list get: the same parts in two arrangements. */
export interface ChatItemProps {
  chat: Chat
  picked: boolean
  /** the state being saved now, if any */
  target: boolean | undefined
  /** the account needs a new login */
  noLogin: boolean
  /** see useNoSend() */
  noSend: boolean
  onPick: (picked: boolean) => void
  onSave: () => void
  /** lets the agent write to the chat, or takes that back */
  onWrite: () => void
  onClose: () => void
  onPurge: () => void
}

const KIND_ICON: Record<string, LucideIcon> = { user: UserIcon, group: UsersIcon, supergroup: UsersIcon, channel: MegaphoneIcon, bot: BotIcon }

export function KindIcon({ kind }: { kind: string }) {
  const Icon = KIND_ICON[kind] ?? UsersIcon
  return <span aria-hidden className="flex size-8 shrink-0 items-center justify-center rounded-md bg-muted text-muted-foreground"><Icon className="size-4" /></span>
}

export function ChatNote({ chat, noLogin }: ChatItemProps) {
  const note = noteOf(chat, noLogin)
  if (!note) return null
  return note.about === "advice"   // the longest one is a little wider than the card at 320 px: there it takes two lines
    ? <Badge variant="secondary" className="bg-primary/10 text-brand max-[343px]:max-w-full max-[343px]:text-left max-[343px]:whitespace-normal dark:bg-primary/20"><LightbulbIcon />{note.text}</Badge>
    : <Badge variant="outline" className="text-muted-foreground">{note.about === "closed" ? <LockIcon /> : note.about === "gone" ? <CircleOffIcon /> : <LoaderIcon />}{note.text}</Badge>
}

export function WriteMark({ chat, noSend }: ChatItemProps) {
  const mark = writeMark(chat, noSend)
  if (!mark) return null
  return mark.works ? <Badge variant="secondary" className="bg-primary/10 text-brand dark:bg-primary/20"><PenLineIcon />{mark.text}</Badge>
    : <Badge variant="outline" className="text-muted-foreground" title={tr("Messages are turned off in the settings", "Повідомлення вимкнено в налаштуваннях")}><PenOffIcon />{mark.text}</Badge>
}

export const PickBox = ({ chat, picked, onPick }: ChatItemProps) =>
  <Checkbox checked={picked} onCheckedChange={(v) => onPick(v === true)} aria-label={tr(`Select the chat ${chat.title}`, `Вибрати чат ${chat.title}`)} />

/** It ignores presses itself: `disabled` would throw the keyboard out of the row that is being saved. */
export function SaveSwitch({ chat, target, onSave }: ChatItemProps) {
  const still = target != null || !canSwitch(chat)
  return (
    <Switch checked={target ?? chat.saved} aria-disabled={still} onCheckedChange={() => { if (!still) onSave() }}
      aria-label={tr(`Save the chat ${chat.title}`, `Зберігати чат ${chat.title}`)}
      title={canSwitch(chat) ? undefined : chat.closed ? tr("The chat is closed to the agent, open it in the menu first", "Чат закрито для агента, спершу відкрий його в меню")
        : tr("The chat is no longer in Telegram, it cannot be turned on", "Чату вже немає в Telegram, увімкнути його не можна")}
      className="aria-disabled:cursor-not-allowed aria-disabled:opacity-50" />
  )
}

export function ChatMenu({ chat, onWrite, onClose, onPurge }: ChatItemProps) {
  const menu = useMenu()
  return (
    <DropdownMenu {...menu}>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon-sm" aria-label={tr(`Actions for the chat ${chat.title}`, `Дії з чатом ${chat.title}`)}><EllipsisIcon /></Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        {canAllow(chat) && (
          <DropdownMenuItem onSelect={onWrite}>
            {chat.direct ? <><PenOffIcon /> {tr("Write only with confirmation", "Писати лише з підтвердженням")}</>
              : <><PenLineIcon /> {tr("Allow writing at once", "Дозволити писати одразу")}</>}
          </DropdownMenuItem>
        )}
        <DropdownMenuItem onSelect={onClose}>
          {chat.closed ? <><LockOpenIcon /> {tr("Open to the agent", "Відкрити для агента")}</> : <><LockIcon /> {tr("Close to the agent", "Закрити для агента")}</>}
        </DropdownMenuItem>
        {canPurge(chat) && (
          <><DropdownMenuSeparator /><DropdownMenuItem variant="destructive" onSelect={onPurge}><Trash2Icon /> {tr("Delete what is saved", "Видалити збережене")}</DropdownMenuItem></>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
