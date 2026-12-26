// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { AlarmClockIcon, CheckCheckIcon, EyeIcon, InboxIcon, LoaderIcon, LockOpenIcon, PenLineIcon, SearchXIcon } from "lucide-react"
import { Nothing } from "@/components/nothing"
import { Button } from "@/components/ui/button"
import { tr } from "@/lib/lang"
import type { ViewId } from "./views"

export function ChatsEmpty({ none, some, noLogin, noSend, only, view, query, onView, onClear }: {
  /** the account has no chats at all */
  none: boolean
  /** some of them are saved */
  some: boolean
  /** see needsLogin() */
  noLogin: boolean
  /** see useNoSend() */
  noSend: boolean
  /** the agent sees only the chats the owner has shown to it */
  only: boolean
  view: ViewId; query: string; onView: (view: ViewId) => void; onClear: () => void
}) {
  if (none) return noLogin
    ? <Nothing icon={InboxIcon} title={tr("No chats yet", "Чатів ще немає")}
      text={tr("The list will appear once you sign in to Telegram.", "Список зʼявиться після входу в Telegram.")} />
    : <Nothing icon={LoaderIcon} title={tr("No chats yet", "Чатів ще немає")}
      text={tr("The list of chats is still loading from Telegram, this takes up to a few minutes.", "Список чатів ще завантажується з Telegram, це до кількох хвилин.")} />
  if (query.trim()) return (
    <Nothing icon={SearchXIcon} title={tr("Nothing found", "За таким пошуком нічого немає")}
      text={tr("Try another tab or a part of the name.", "Спробуй іншу вкладку або частину назви.")}>
      <Button variant="outline" size="sm" onClick={onClear}>{tr("Clear the search", "Очистити пошук")}</Button>
    </Nothing>
  )
  if (view === "hint") return (
    <Nothing icon={CheckCheckIcon} title={tr("No suggestions", "Підказок немає")} text={tr("Everything follows your rule.", "Усе відповідає правилу.")} />
  )
  if (view === "closed") return (
    <Nothing icon={LockOpenIcon} title={tr("No closed chats", "Закритих чатів немає")}
      text={only ? tr("The agent does not see a closed chat even when its folder is chosen, and nothing new is saved from it. You close a chat in the menu next to it.",
        "Закритого чату агент не бачить, навіть коли його папку вибрано, і нове з нього не зберігається. Закрити чат можна в меню біля нього.")
        : tr('To hide a chat from the agent completely, choose "Close to the agent" in the menu next to it.',
          'Щоб агент не бачив чат зовсім, вибери в меню біля нього "Закрити для агента".')} />
  )
  if (view === "sees") return (
    <Nothing icon={EyeIcon} title={tr("Nothing here is shown to the agent", "Агентові тут нічого не показано")}
      text={tr('Choose a folder above, or "Show to the agent" in the menu next to a chat.', 'Вибери папку вгорі або "Показати агентові" в меню біля чату.')}>
      <Button size="sm" onClick={() => onView(some ? "saved" : "off")}>{tr("Choose chats", "Вибрати чати")}</Button>
    </Nothing>
  )
  if (view === "direct") return (
    <Nothing icon={PenLineIcon} title={tr("No such chats yet", "Таких чатів ще немає")}
      text={tr('To let the agent write in a chat without a confirmation each time, choose "Allow writing at once" in the menu next to it.',
        'Щоб агент писав у чат без окремого підтвердження, вибери в меню біля нього "Дозволити писати одразу".')
        + (only ? tr(" The agent has to see the chat.", " Агент має бачити цей чат.") : "")
        + (noSend ? tr(' Also allow messages on the Settings page.', ' І ввімкни повідомлення на сторінці "Налаштування".') : "")} />
  )
  if (view === "wakes") return (
    <Nothing icon={AlarmClockIcon} title={tr("No such chats yet", "Таких чатів ще немає")}
      text={tr('To let a new message wake a connected app, choose "Allow waking apps" in the menu next to a saved chat.',
        'Щоб нове повідомлення будило підключений застосунок, вибери в меню біля збереженого чату "Дозволити будити застосунки".')
        + (only ? tr(" The agent has to see the chat.", " Агент має бачити цей чат.") : "")} />
  )
  if (view === "saved") return (
    <Nothing icon={InboxIcon} title={tr("No chats are saved yet", "Поки жоден чат не зберігається")}
      text={tr('Turn on the ones you need on the "Not saved" tab.', 'Увімкни потрібні на вкладці "Не зберігаються".')
        + (only ? tr(" The agent will search only those it sees.", " Агент шукатиме лише в тих, які бачить.") : "")}>
      <Button size="sm" onClick={() => onView("off")}>{tr("Choose chats", "Вибрати чати")}</Button>
    </Nothing>
  )
  return <Nothing icon={InboxIcon} title={tr("Nothing here yet", "Тут поки порожньо")} text={tr("There are no such chats.", "Жоден чат сюди не потрапив.")} />
}
