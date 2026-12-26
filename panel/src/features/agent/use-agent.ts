// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQuery } from "@tanstack/react-query"
import { useAnswer } from "@/hooks/use-answer"
import { api } from "@/lib/api"
import { askAgainIn, countOpen } from "./requests"

const query = (account: string | null) => ({ queryKey: ["agent", account], queryFn: () => api.agent(account!), enabled: account != null })

/** For the page of the agent, which is asked for only while it is on screen. */
export const useAgent = (account: string | null) =>
  useAnswer({ ...query(account), refetchInterval: ({ state: { data } }) => askAgainIn(data) })

/** How many requests wait for the owner, for the menu of every page. Each answer the page of the agent gets counts here too. */
export function useWaiting(account: string | null) {
  const { data } = useQuery({ ...query(account), select: countOpen, refetchInterval: 30_000 })
  return data ?? 0
}
