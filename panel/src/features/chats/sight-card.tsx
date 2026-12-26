// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { BotIcon, InfoIcon } from "lucide-react"
import { RadioGroup as Radio } from "radix-ui"
import { useId, useRef } from "react"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { FolderPicks } from "@/components/folder-picks"
import { RadioItem } from "@/components/radio-item"
import { Badge } from "@/components/ui/badge"
import type { AccountsState } from "@/features/accounts/use-accounts"
import type { Chat, Sight } from "@/lib/api"
import { count } from "@/lib/format"
import { keepFocus } from "@/lib/keep-focus"
import { tr } from "@/lib/lang"
import { useReturnFocus } from "@/lib/return-focus"
import { foldersOf, type OpensList } from "./sight"
import { useSight } from "./use-sight"

/** The names of the chats the agent is about to see. */
export function OpensNames({ opens: { n, chats } }: { opens: OpensList }) {
  const more = n - chats.length
  return (
    <div tabIndex={0} role="group" aria-label={tr("Chats the agent will see", "Чати, які побачить агент")}
      className="max-h-[30dvh] min-w-0 overflow-y-auto rounded-md border text-sm outline-none focus-visible:ring-[3px] focus-visible:ring-ring">
      <ul className="divide-y">
        {chats.map((c) => (
          <li key={`${c.account} ${c.id}`} className="flex items-start gap-2 px-3 py-2">
            <span className="min-w-0 flex-1 wrap-anywhere">{c.title}{c.account && <span className="text-muted-foreground"> ({c.account})</span>}</span>
            {c.by_agent && <Badge variant="secondary" className="bg-warning/14 text-warning"><BotIcon />{tr("by the agent", "через агента")}</Badge>}
          </li>
        ))}
        {more > 0 && <li className="px-3 py-2 text-muted-foreground">{tr(`and ${count(more)} more`, `і ще ${count(more)}`)}</li>}
      </ul>
    </div>
  )
}

/** What the agent sees: one line while that is every chat but the closed ones, and the chosen folders when it is only what the owner has chosen. */
export function SightCard({ sight, chats, accounts }: { sight: Sight; chats: Chat[]; accounts: AccountsState }) {
  const id = useId(), card = useRef<HTMLElement>(null)
  const mode = () => card.current?.querySelector<HTMLElement>("[role=radio][aria-checked=true]")
  const focus = useReturnFocus(mode)
  const { doing, asking, take, yes, no } = useSight(accounts, chats, focus.remember)
  const only = doing && doing.folder == null ? doing.on : sight.only
  const folders = foldersOf(sight).map((f) => (doing?.folder === f.name ? { ...f, picked: doing.on, n: undefined } : f))
  const pick = async (folder: string, on: boolean) => {
    await take({ folder, on })
    keepFocus(mode)   // a folder that is gone from Telegram leaves the page with its checkbox
  }
  return (
    <section ref={card} aria-labelledby={`${id}-name`} className="flex flex-col gap-3 rounded-lg border px-4 py-2.5">
      <div className="flex flex-wrap items-center gap-x-6 gap-y-1">
        <h2 id={`${id}-name`} className="text-sm font-medium">{tr("What the agent sees", "Що бачить агент")}</h2>
        <Radio.Root value={only ? "chosen" : "all"} onValueChange={(v) => void take({ folder: null, on: v === "chosen" })} aria-labelledby={`${id}-name`} className="flex flex-wrap gap-x-6">
          {([["all", tr("All chats but the closed ones", "Усі чати, крім закритих")], ["chosen", tr("Only chosen", "Лише вибрані")]] as const).map(([value, name]) => (
            <label key={value} className="flex min-h-8 items-center gap-2 text-sm has-aria-disabled:opacity-50 touch:min-h-10"><RadioItem value={value} aria-disabled={doing != null} />{name}</label>
          ))}
        </Radio.Root>
      </div>
      <div role="status" className="contents">
        {sight.only && chats.length > 0 && !chats.some((c) => c.sees) && (
          <p className="flex gap-2 text-sm text-warning">
            <InfoIcon aria-hidden className="mt-0.5 size-4 shrink-0" />
            {(accounts.several ? tr("The agent sees no chat of this account now.", "Зараз агент не бачить жодного чату цього акаунта.")
              : tr("The agent sees no chat now.", "Зараз агент не бачить жодного чату."))
              + tr(' Choose a folder here, or "Show to the agent" in the menu next to a chat.', ' Вибери папку тут або "Показати агентові" в меню біля чату.')}
          </p>
        )}
      </div>
      {sight.only && (
        <>
          <span id={`${id}-folders`} className="sr-only">{tr("Folders shown to the agent", "Папки, які бачить агент")}</span>
          <FolderPicks labelledBy={`${id}-folders`} folders={folders} still={doing != null} onPick={(f, on) => void pick(f, on)} />
          <p className="max-w-prose text-sm text-muted-foreground">
            {folders.length > 0 && tr("These are your folders in Telegram. With a chosen one the agent also sees what gets into it later. ",
              "Це твої папки в Telegram. Разом з вибраною агент бачить і те, що потрапить у неї згодом. ")}
            {tr("You show single chats in the menu next to them. A closed chat is never seen, even in a chosen folder.",
              "Окремі чати показуєш у меню біля них. Закритого чату не видно ніколи, навіть у вибраній папці.")}
            {accounts.several && tr(" All chats or only chosen: that is one choice for all your accounts. Folders and chats you choose in each of them.",
              " Вибір між усіма чатами і лише вибраними спільний для всіх акаунтів, а папки й чати вибираєш у кожному окремо.")}
          </p>
        </>
      )}
      <ConfirmDialog question={asking?.question ?? null} open={!!asking?.open} onClose={no} onYes={yes} onCloseAutoFocus={focus.onCloseAutoFocus}>
        {!!asking?.opens?.chats.length && <OpensNames opens={asking.opens} />}
      </ConfirmDialog>
    </section>
  )
}
