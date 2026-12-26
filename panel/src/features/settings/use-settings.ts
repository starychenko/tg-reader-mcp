// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQuery } from "@tanstack/react-query"
import { useAnswer } from "@/hooks/use-answer"
import { api } from "@/lib/api"
import { isChecking } from "./draft"
import { levelOf, withLevel } from "./level"

const query = (account: string | null) => ({ queryKey: ["settings", account], queryFn: () => api.settings(account!).then(withLevel), enabled: account != null })

/** Asked again each 30 s for the queues, and sooner while a new key is being checked. The changes lie apart: nothing overwrites them. */
export const useSettings = (account: string | null) =>
  useAnswer({
    ...query(account), refetchInterval: ({ state: { data } }) => (data?.keys.some(isChecking) ? 10_000 : 30_000),
  })

/** Is the agent kept from messages in Telegram by the settings, so that a chat where it may write changes nothing? Not known: no. */
export function useNoSend(account: string | null) {
  const { data } = useQuery({ ...query(account), select: levelOf })
  return data !== undefined && data !== "send"
}
