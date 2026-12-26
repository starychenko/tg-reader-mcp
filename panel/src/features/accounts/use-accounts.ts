// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useEffect, useState } from "react"
import { askAgainIn } from "@/features/status/health"
import { useAnswer } from "@/hooks/use-answer"
import { api, type Account } from "@/lib/api"
import { accountOf, withAccount } from "@/lib/account-url"

export interface AccountsState {
  list: Account[] | undefined
  /** the account of this tab: from its address, else the first one; it does not change while the page lives */
  current: string | null
  /** its entry; undefined when the address names an account that is gone */
  own: Account | undefined
  several: boolean
  error: Error | null
  fetching: boolean
  refetch: () => unknown
}

export function useAccounts(): AccountsState {
  const { data: list, error, isFetching, refetch } = useAnswer({
    queryKey: ["accounts"], queryFn: api.accounts, refetchInterval: ({ state: { data } }) => askAgainIn(data),
  })
  const [current, setCurrent] = useState(() => accountOf(location.search))
  if (current == null && list?.[0]) setCurrent(String(list[0].id))
  const own = list?.find((a) => String(a.id) === current)
  const several = (list?.length ?? 0) > 1

  useEffect(() => {
    if (several && own) history.replaceState(history.state, "", withAccount(location.href, own.id))
  }, [several, own])

  return { list, current, own, several, error, fetching: isFetching, refetch }
}
