// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQueryClient } from "@tanstack/react-query"
import { useState } from "react"
import { toast } from "sonner"
import { BusyButton } from "@/components/busy-button"
import { ConfirmDialog } from "@/components/confirm-dialog"
import { FloatingBar } from "@/components/floating-bar"
import { LoadError } from "@/components/load-error"
import { Page } from "@/components/page"
import { RefreshButton } from "@/components/refresh-button"
import { Badge } from "@/components/ui/badge"
import { Skeleton } from "@/components/ui/skeleton"
import { NoAccount } from "@/features/accounts/no-account"
import type { AccountsState } from "@/features/accounts/use-accounts"
import { useLeaveGuard } from "@/features/shell/use-leave-guard"
import { api, errorText, type ServiceKey, type SettingsGroup } from "@/lib/api"
import { failed } from "@/lib/failed"
import { keepFocus } from "@/lib/keep-focus"
import { useReturnFocus } from "@/lib/return-focus"
import { leaveQuestion, scopeNote, usageLines } from "./draft"
import { KeyRow } from "./key-row"
import { letsWrite, WRITE_QUESTION } from "./level"
import { Section } from "./section"
import { SettingRow } from "./setting-row"
import { useDraft } from "./use-draft"
import { useSettings } from "./use-settings"

const Waiting = () => [4, 6, 4, 4].map((rows, i) => (
  <div key={i} aria-busy className="grid gap-3 @4xl:grid-cols-[15rem_minmax(0,1fr)] @4xl:gap-8">
    <Skeleton className="h-6 w-36 @4xl:mt-4" /><Skeleton className="rounded-xl" style={{ height: rows * 64 }} />
  </div>
))

const keyInput = (name: string | undefined) => (name ? document.getElementById(`k-${name}`) : null)

export function SettingsPage({ accounts, onConnect }: { accounts: AccountsState; onConnect: () => void }) {
  const { current: account, list, own } = accounts
  const client = useQueryClient()
  const { data: settings, error, isFetching, refetch } = useSettings(account)
  /** The keys that stand in their inputs unsaved, and was the owner told so. */
  const [typed, setTyped] = useState<ReadonlyMap<string, boolean>>(new Map())
  const left = [...typed.keys()][0]
  const edit = useDraft(account, settings, () => {
    setTyped((now) => new Map([...now.keys()].map((name) => [name, true])))
    keepFocus(() => keyInput(left))   // the bar goes away with its button; the owner may be typing elsewhere by then
  })
  const [deleting, setDeleting] = useState<{ key: ServiceKey; open: boolean } | null>(null)
  const [allowing, setAllowing] = useState(false)
  const focus = useReturnFocus(() => keyInput(deleting?.key.name ?? left))   // a deleted key takes its button along
  const changed = edit.changes.n > 0, guard = useLeaveGuard(changed || edit.lost || edit.unsure || typed.size > 0, focus.remember)

  /** A mistake in another field is named first: with it nothing is sent. */
  const save = () => {
    focus.remember()
    if (letsWrite(edit.changes.values) && !Object.keys(edit.changes.errors).length) setAllowing(true); else edit.save()
  }
  const reload = () => client.invalidateQueries({ queryKey: ["settings"] })
  const markTyped = (name: string, on: boolean) => setTyped((now) => {
    if (now.has(name) === on) return now
    const next = new Map(now)
    if (on) next.set(name, false); else next.delete(name)
    return next
  })
  const saveKey = async (k: ServiceKey, value: string) => {
    try {
      await api.saveKey(account!, k.name, value)
      toast.success(`${k.title}: ключ збережено, перевіряю`)
    } finally { void reload() }   // without an answer it may be saved too
  }
  const deleteKey = async (k: ServiceKey) => {
    try {
      await api.saveKey(account!, k.name, null)
      toast.success(`${k.title}: ключ видалено`)
    } catch (e) { failed(`Не вийшло: ${errorText(e)}`) }
    void reload()
  }

  const failure = error ?? (account == null ? accounts.error : null)
  const retry = () => { if (account == null) accounts.refetch(); else void refetch() }
  const busy = account == null ? accounts.fetching : isFetching
  const ready = settings && (list || accounts.error)   // the notes name accounts: they wait for the list, whichever answer is first

  const groupOf = (g: SettingsGroup) => {
    const used = settings!.used[g.id], scope = scopeNote(g.shared, list, own), first = g.items[0]
    return (
      <Section key={g.id} id={g.id} title={g.title} notes={
        <>
          {scope && <p>{scope}</p>}
          {used && <div className="flex flex-wrap gap-x-4 tabular-nums @4xl:block">{usageLines(g.id, used).map((line) => <p key={line}>{line}</p>)}</div>}
          {used?.note && first?.value === true && <Badge variant="secondary" className="bg-warning/14 whitespace-normal text-warning">{used.note}</Badge>}
        </>
      }>
        {g.items.map((s) => (
          <SettingRow key={s.key} setting={s} raw={edit.draft[s.key]} tried={edit.tried} folders={settings!.folders}
            onChange={(raw) => edit.change(s.key, raw)} onLeave={edit.leave} />
        ))}
      </Section>
    )
  }

  return (
    <Page title="Налаштування" about="Що агент може робити, розпізнавання, сповіщення, зберігання." action={<RefreshButton onClick={retry} busy={busy} />}>
      {list && !own ? <NoAccount list={list} onConnect={onConnect} /> : (
        <>
          {failure && <LoadError title="Не вдалося отримати налаштування" text={failure.message} onRetry={retry} busy={busy} />}
          {ready ? (
            <div className="flex flex-col gap-8">
              {settings.groups.slice(0, 3).map(groupOf)}
              <Section id="keys" title="Ключі" notes={
                <>
                  {scopeNote(true, list, own) && <p>{scopeNote(true, list, own)}</p>}
                  <p>Ключ зберігається на сервері, і адмінка більше його не показує, лише останні 4 символи.</p>
                </>
              }>
                {settings.keys.map((k) => (
                  <KeyRow key={k.name} serviceKey={k} unsaved={typed.get(k.name) === true} onTyped={(on) => markTyped(k.name, on)}
                    onSave={(value) => saveKey(k, value)} onDelete={() => { focus.remember(); setDeleting({ key: k, open: true }) }} />
                ))}
              </Section>
              {settings.groups.slice(3).map(groupOf)}
            </div>
          ) : !failure && <div className="flex flex-col gap-8"><Waiting /></div>}
          {changed && (
            <FloatingBar label="Незбережені зміни" name="Змінено:" n={edit.changes.n} busy={edit.saving} keepName>
              <BusyButton size="sm" variant="ghost" busy={edit.saving} onClick={() => { edit.undo(); keepFocus() }}>Скасувати</BusyButton>
              <BusyButton size="sm" busy={edit.saving} onClick={save}>Зберегти</BusyButton>
            </FloatingBar>
          )}
        </>
      )}
      <ConfirmDialog open={allowing} question={WRITE_QUESTION} onYes={edit.save} onClose={() => setAllowing(false)} onCloseAutoFocus={focus.onCloseAutoFocus} />
      <ConfirmDialog open={!!edit.refused?.open} onClose={edit.disagree} onYes={edit.agree} onCloseAutoFocus={focus.onCloseAutoFocus}
        question={edit.refused && { title: "Видалити частину збереженого?", text: edit.refused.text, yes: "Зменшити і видалити" }} />
      <ConfirmDialog open={!!deleting?.open} onClose={() => setDeleting((now) => now && { ...now, open: false })} onYes={() => void deleteKey(deleting!.key)}
        onCloseAutoFocus={focus.onCloseAutoFocus}
        question={deleting && { title: "Видалити ключ?", text: `${deleting.key.title}: розпізнавання з цим ключем зупиниться.`, yes: "Видалити" }} />
      <ConfirmDialog open={guard.asking} onClose={guard.stay} onYes={guard.leave} onCloseAutoFocus={focus.onCloseAutoFocus}
        question={leaveQuestion({ lost: edit.lost, unsure: edit.unsure, keys: typed.size > 0 })} />
    </Page>
  )
}
