// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { CheckCheckIcon, InboxIcon, LoaderIcon, LockOpenIcon, PenLineIcon, SearchXIcon } from "lucide-react"
import { Nothing } from "@/components/nothing"
import { Button } from "@/components/ui/button"
import type { ViewId } from "./views"

export function ChatsEmpty({ none, noLogin, noSend, view, query, onView, onClear }: {
  /** the account has no chats at all */
  none: boolean
  /** see needsLogin() */
  noLogin: boolean
  /** see useNoSend() */
  noSend: boolean
  view: ViewId; query: string; onView: (view: ViewId) => void; onClear: () => void
}) {
  if (none && noLogin) return <Nothing icon={InboxIcon} title="Чатів ще немає" text="Список зʼявиться після входу в Telegram." />
  if (none) return <Nothing icon={LoaderIcon} title="Чатів ще немає" text="Список чатів ще завантажується з Telegram, це до кількох хвилин." />
  if (query.trim()) return (
    <Nothing icon={SearchXIcon} title="За таким пошуком нічого немає" text="Спробуй іншу вкладку або частину назви.">
      <Button variant="outline" size="sm" onClick={onClear}>Очистити пошук</Button>
    </Nothing>
  )
  if (view === "hint") return <Nothing icon={CheckCheckIcon} title="Підказок немає" text="Усе відповідає правилу." />
  if (view === "closed") return <Nothing icon={LockOpenIcon} title="Закритих чатів немає" text={'Щоб агент не бачив чат зовсім, вибери в меню біля нього "Закрити для агента".'} />
  if (view === "direct") return <Nothing icon={PenLineIcon} title="Таких чатів ще немає" text={'Щоб агент писав у чат без окремого підтвердження, вибери в меню біля нього "Дозволити писати одразу".'
    + (noSend ? ' І ввімкни повідомлення на сторінці "Налаштування".' : "")} />
  if (view === "saved") return (
    <Nothing icon={InboxIcon} title="Поки жоден чат не зберігається" text={'Увімкни потрібні на вкладці "Не зберігаються".'}>
      <Button size="sm" onClick={() => onView("off")}>Вибрати чати</Button>
    </Nothing>
  )
  return <Nothing icon={InboxIcon} title="Тут поки порожньо" text="Жоден чат сюди не потрапив." />
}
