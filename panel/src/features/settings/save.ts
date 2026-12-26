// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { answered, api, asksFirst, errorText, type SettingValue, type WritesLevel } from "@/lib/api"
import { stillAhead } from "@/lib/scheduled"
import { LEVEL } from "./level"

/** Why the settings are not saved. Not `answered`: the answer of the server was lost on the way, or only a part was refused, so they may be saved after all.
    With `agree` the server asks before it deletes stored data, or, with `ahead`, what to do with so many messages that agents have scheduled:
    that is the only way to send the yes, and whether to `cancel` them. */
export interface Refusal { error: string; answered: boolean; ahead?: number; agree?: (cancel?: boolean) => Promise<Refusal | null> }

async function send(account: string, values: Record<string, SettingValue>, sure: boolean, cancel?: boolean): Promise<Refusal | null> {
  const { [LEVEL]: level, ...rest } = values
  let part = false   // is something saved already
  try {
    if (level === undefined || Object.keys(rest).length) { await api.saveSettings(account, rest, sure); part = true }
    if (level !== undefined) await api.saveWrites(account, level as WritesLevel, cancel)
    return null
  } catch (e) {
    const ahead = stillAhead(e)
    return {
      error: errorText(e), answered: answered(e) && !part, ahead,
      agree: ahead ? (cancel) => send(account, values, sure, cancel) : asksFirst(e) ? () => send(account, values, true) : undefined,
    }
  }
}

/** Null: saved. */
export const saveSettings = (account: string, values: Record<string, SettingValue>) => send(account, values, false)
