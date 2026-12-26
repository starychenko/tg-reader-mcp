// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { answered, api, asksFirst, errorText, type SettingValue, type WritesLevel } from "@/lib/api"
import { LEVEL } from "./level"

/** Why the settings are not saved. Not `answered`: the answer of the server was lost on the way, or only a part was refused, so they may be saved after all.
    With `agree` the server asks before it deletes stored data, and that is the only way to send the yes. */
export interface Refusal { error: string; answered: boolean; agree?: () => Promise<Refusal | null> }

async function send(account: string, values: Record<string, SettingValue>, sure: boolean): Promise<Refusal | null> {
  const { [LEVEL]: level, ...rest } = values
  let part = false   // is something saved already
  try {
    if (level === undefined || Object.keys(rest).length) { await api.saveSettings(account, rest, sure); part = true }
    if (level !== undefined) await api.saveWrites(account, level as WritesLevel)
    return null
  } catch (e) {
    return { error: errorText(e), answered: answered(e) && !part, agree: asksFirst(e) ? () => send(account, values, true) : undefined }
  }
}

/** Null: saved. */
export const saveSettings = (account: string, values: Record<string, SettingValue>) => send(account, values, false)
