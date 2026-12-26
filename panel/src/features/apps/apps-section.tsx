// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { AlarmClockIcon, CopyIcon, PlugIcon } from "lucide-react"
import { useEffect, useState } from "react"
import { toast } from "sonner"
import { BusyButton } from "@/components/busy-button"
import { ConfirmDialog, type Question } from "@/components/confirm-dialog"
import { LoadError } from "@/components/load-error"
import { LongText } from "@/components/long-text"
import { Nothing } from "@/components/nothing"
import { Button } from "@/components/ui/button"
import { Spinner } from "@/components/ui/spinner"
import { Heading } from "@/features/agent/agent-parts"
import { answered, api, errorText, type Apps, type AppSubscription, type ConnectedApp } from "@/lib/api"
import { failed, failedAway } from "@/lib/failed"
import { count, moment } from "@/lib/format"
import { keepFocus } from "@/lib/keep-focus"
import { tr } from "@/lib/lang"
import { useReturnFocus } from "@/lib/return-focus"

const LIST = "connected-apps", list = () => document.getElementById(LIST)

export const revokeQuestion = (app: ConnectedApp): Question => ({
  title: tr(`Revoke the access of ${app.host}?`, `Відкликати доступ ${app.host}?`), yes: tr("Revoke", "Відкликати"),
  text: tr(`"${app.name}" will not see your Telegram from its next call on. You can connect it again from the app itself.\n\nIf it has scheduled messages, they will still be sent: cancel them in the journal of changes.`,
    `"${app.name}" не бачитиме твого Telegram уже з наступного звернення. Підключити знову можна із самого застосунку.\n\nЯкщо він відклав повідомлення, вони все одно підуть: скасуй їх у журналі змін.`),
})

export function wokenBy({ all, chats }: AppSubscription) {
  const n = count(chats.length), names = chats.map((c) => `"${c.title}"${c.account == null ? "" : ` (${c.account})`}`).join(", ")
  if (!chats.length) return all ? tr("No chat wakes it now: you allow that in the menu next to a chat", "Зараз його не будить жоден чат: дозволити це можна в меню біля чату")
    : tr("The chat it has asked about wakes no app any more", "Чат, про який він попросив, більше не будить застосунків")
  return all ? tr(`Woken by every chat that you let wake apps, now ${n}: ${names}`, `Його будить кожен чат, якому це дозволено, зараз ${n}: ${names}`)
    : tr(`Woken by ${names}`, `Його будить ${names}`)
}

function Subscriptions({ list }: { list: AppSubscription[] }) {
  return (
    <ul aria-label={tr("What wakes the app", "Що будить застосунок")} className="mt-2.5 grid gap-2.5">
      {list.map((s, i) => (
        <li key={i} className="flex gap-2">
          <AlarmClockIcon aria-hidden className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
          <div className="min-w-0 flex-1">
            <LongText text={wokenBy(s)} />
            <p className="mt-0.5 flex flex-wrap gap-x-3 text-xs text-muted-foreground tabular-nums">
              <span>{tr(`subscribed until ${moment(s.until)}`, `підписка до ${moment(s.until)}`)}</span>
              {s.host && <span className="wrap-anywhere">{tr(`the events go to another site: ${s.host}`, `події йдуть на інший сайт: ${s.host}`)}</span>}
            </p>
            {s.error && <p className="mt-0.5 text-xs wrap-anywhere text-destructive">{tr(`last error: ${s.error}`, `остання помилка: ${s.error}`)}</p>}
          </div>
        </li>
      ))}
    </ul>
  )
}

/** The apps the owner has let in by OAuth. Nothing of it is there while the server has no address for them (MCP_ORIGIN). */
export function AppsSection({ data, error, busy, onRetry }: { data: Apps | undefined; error: Error | null; busy: boolean; onRetry: () => void }) {
  const client = useQueryClient()
  const [asking, setAsking] = useState<{ app: ConnectedApp; open: boolean } | null>(null)
  const [revoking, setRevoking] = useState<number | null>(null)
  const focus = useReturnFocus(list)
  const close = () => setAsking((now) => now && { ...now, open: false })
  useEffect(() => close, [])   // the page is hidden, not gone: Back answers no
  if (!error && !data?.on) return null

  async function revoke(app: ConnectedApp) {
    setRevoking(app.id)
    try {
      await api.revokeApp(app.id)
      toast.success(tr(`${app.host}: revoked`, `${app.host}: відкликано`))
    } catch (e) {
      failedAway(app.host, tr("revoked", "відкликано"), errorText(e), answered(e))
    }
    await client.invalidateQueries()   // the journal has a line of it too
    setRevoking(null)
    keepFocus(list)   // the row is gone
  }
  const copy = (url: string) => navigator.clipboard.writeText(url).then(() => toast.success(tr("The address is copied", "Адресу скопійовано")),
    () => failed(tr("The browser did not let it be copied: select the address and copy it", "Браузер не дав скопіювати: виділи адресу і скопіюй")))

  return (
    <section id={LIST} tabIndex={-1} aria-labelledby={`${LIST}-name`} className="flex flex-col gap-3 outline-none">
      <Heading id={`${LIST}-name`}>{tr("Connected apps", "Підключені застосунки")}</Heading>
      {error && <LoadError title={tr("Could not load the apps", "Не вдалося отримати застосунки")} text={errorText(error)} onRetry={onRetry} busy={busy} />}
      {data?.on && (data.apps.length > 0 ? (
        <ul className="divide-y rounded-lg border">
          {data.apps.map((app) => (
            <li key={app.id} className="px-4 py-3">
              <div className="flex items-center gap-4">
                <div className="min-w-0 flex-1">
                  <p className="text-sm wrap-anywhere">
                    <span className="font-medium">{app.host}</span> <span className="text-muted-foreground">"{app.name}"</span>
                  </p>
                  <p className="mt-0.5 flex flex-wrap gap-x-3 text-xs text-muted-foreground tabular-nums">
                    <span>{tr(`connected ${moment(app.connected_at)}`, `підключено ${moment(app.connected_at)}`)}</span>
                    <span>{tr(`last used ${moment(app.used_at)}`, `востаннє ${moment(app.used_at)}`)}</span>
                  </p>
                </div>
                <BusyButton variant="outline" size="sm" busy={revoking === app.id} onClick={() => { focus.remember(); setAsking({ app, open: true }) }}
                  aria-label={tr(`Revoke the access of ${app.host}`, `Відкликати доступ ${app.host}`)}>
                  {revoking === app.id && <Spinner />}{tr("Revoke", "Відкликати")}
                </BusyButton>
              </div>
              {app.subscriptions.length > 0 && <Subscriptions list={app.subscriptions} />}
            </li>
          ))}
        </ul>
      ) : (
        <Nothing icon={PlugIcon} title={tr("No app is connected", "Жодного застосунку не підключено")}
          text={tr("To connect ChatGPT, Claude or another app, add a connector with this address there. It will bring you here to confirm.",
            "Щоб підключити ChatGPT, Claude чи інший застосунок, додай там конектор із цією адресою. Він приведе тебе сюди підтвердити.")}>
          <code className="rounded-md bg-muted px-2.5 py-1.5 text-sm wrap-anywhere select-all">{data.url}</code>
          <Button variant="outline" size="sm" onClick={() => void copy(data.url)}><CopyIcon />{tr("Copy", "Копіювати")}</Button>
        </Nothing>
      ))}
      <ConfirmDialog open={!!asking?.open} question={asking && revokeQuestion(asking.app)} onClose={close} onYes={() => void revoke(asking!.app)}
        onCloseAutoFocus={focus.onCloseAutoFocus} />
    </section>
  )
}
