// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { AlarmClockIcon, AlarmClockOffIcon, BotIcon, CircleOffIcon, EllipsisIcon, EyeIcon, EyeOffIcon, LightbulbIcon, LoaderIcon, LockIcon, LockOpenIcon, MegaphoneIcon, PenLineIcon, PenOffIcon, Trash2Icon, UserIcon, UsersIcon, type LucideIcon } from "lucide-react"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"
import { Switch } from "@/components/ui/switch"
import { useMenu } from "@/hooks/use-menu"
import type { Chat } from "@/lib/api"
import { tr } from "@/lib/lang"
import { canAllow, canPurge, canSwitch, noteOf, seeMark, sightOf, writeMark } from "./describe"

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
  /** the agent sees only the chats the owner has shown to it */
  only: boolean
  /** see ChatList */
  wakeOn: boolean
  onPick: (picked: boolean) => void
  onSave: () => void
  /** shows the chat to the agent, or hides it */
  onShow: () => void
  /** lets the agent write to the chat, or takes that back */
  onWrite: () => void
  /** lets the chat wake apps, or takes that back */
  onWake: () => void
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

export function SeeMark({ chat, only }: ChatItemProps) {
  const text = seeMark(chat, only)
  return text && <Badge variant="secondary" className="max-w-full shrink text-left wrap-anywhere whitespace-normal"><EyeIcon className="shrink-0" />{text}</Badge>
}

export function WriteMark({ chat, noSend }: ChatItemProps) {
  const mark = writeMark(chat, noSend)
  if (!mark) return null
  return mark.works ? <Badge variant="secondary" className="bg-primary/10 text-brand dark:bg-primary/20"><PenLineIcon />{mark.text}</Badge>
    : <Badge variant="outline" className="text-muted-foreground" title={tr("Messages are turned off in the settings", "Повідомлення вимкнено в налаштуваннях")}><PenOffIcon />{mark.text}</Badge>
}

export const WakeMark = ({ chat }: ChatItemProps) => chat.wakes && canAllow(chat)
  && <Badge variant="secondary" className="bg-primary/10 text-brand dark:bg-primary/20"><AlarmClockIcon />{tr("wakes apps", "будить застосунки")}</Badge>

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

/** An item with a line under its name. */
const Lines = ({ name, about }: { name: string; about: string }) =>
  <span className="min-w-0"><span className="block">{name}</span><span className="block text-xs wrap-anywhere text-muted-foreground">{about}</span></span>

/** What the owner would look for here and why it is not possible now. The arrows stop at it too: past a `disabled` one they go, and the reason
 *  would never be heard. */
const NotNow = ({ icon: Icon, name, why }: { icon: LucideIcon; name: string; why: string }) => (
  <DropdownMenuItem aria-disabled onSelect={(e) => e.preventDefault()} className="cursor-not-allowed text-muted-foreground focus:text-muted-foreground"><Icon /> <Lines name={name} about={why} /></DropdownMenuItem>
)

export function ChatMenu({ chat, only, wakeOn, onShow, onWrite, onWake, onClose, onPurge }: ChatItemProps) {
  const menu = useMenu(), sight = sightOf(chat, only), hide = tr("Hide from the agent", "Сховати від агента"), close = tr("Close to the agent", "Закрити для агента")
  const wake = tr("Allow waking apps", "Дозволити будити застосунки"), unseen = tr("Show the chat to the agent first", "Спершу покажи чат агентові")
  return (
    <DropdownMenu {...menu}>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="icon-sm" aria-label={tr(`Actions for the chat ${chat.title}`, `Дії з чатом ${chat.title}`)}><EllipsisIcon /></Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="max-w-76">
        {sight === "folder" ? (
          <NotNow icon={EyeOffIcon} name={hide} why={tr(`It is in the folder "${chat.by_folder}": untick the folder above, or move the chat out of it in Telegram`,
            `Він у папці "${chat.by_folder}": зніми позначку з папки вгорі або забери з неї чат у Telegram`)} />
        ) : sight && <DropdownMenuItem onSelect={onShow}>{sight === "show" ? <><EyeIcon /> {tr("Show to the agent", "Показати агентові")}</> : <><EyeOffIcon /> {hide}</>}</DropdownMenuItem>}
        {canAllow(chat) && (!chat.sees ? (
          <NotNow icon={PenLineIcon} name={tr("Allow writing at once", "Дозволити писати одразу")} why={unseen} />
        ) : (
          <DropdownMenuItem onSelect={onWrite}>
            {chat.direct ? <><PenOffIcon /> {tr("Write only with confirmation", "Писати лише з підтвердженням")}</>
              : <><PenLineIcon /> {tr("Allow writing at once", "Дозволити писати одразу")}</>}
          </DropdownMenuItem>
        ))}
        {wakeOn && canAllow(chat) && (!chat.sees || !chat.saved ? (
          <NotNow icon={AlarmClockIcon} name={wake} why={!chat.sees ? unseen : tr("Only a saved chat wakes them: turn on saving first", "Будить лише збережений чат: спершу ввімкни збереження")} />
        ) : (
          <DropdownMenuItem onSelect={onWake}>
            {chat.wakes ? <><AlarmClockOffIcon /> {tr("Stop waking apps", "Більше не будити застосунків")}</> : <><AlarmClockIcon /> {wake}</>}
          </DropdownMenuItem>
        ))}
        <DropdownMenuItem onSelect={onClose}>
          {chat.closed ? <><LockOpenIcon /> {tr("Open to the agent", "Відкрити для агента")}</>
            : <><LockIcon /> {only ? <Lines name={close} about={tr("Not seen through a folder either, and nothing new is saved", "Не видно й через папку, і нове не зберігається")} /> : close}</>}
        </DropdownMenuItem>
        {canPurge(chat) && (
          <><DropdownMenuSeparator /><DropdownMenuItem variant="destructive" onSelect={onPurge}><Trash2Icon /> {tr("Delete what is saved", "Видалити збережене")}</DropdownMenuItem></>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
