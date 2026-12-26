// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useAnswer } from "@/hooks/use-answer"
import { api } from "@/lib/api"
import { askAgainIn } from "./health"

export const useStatus = (account: string | null) =>
  useAnswer({
    queryKey: ["status", account], queryFn: () => api.status(account!), enabled: account != null,
    refetchInterval: ({ state: { data } }) => askAgainIn(data && [data]),
  })

export type StatusQuery = ReturnType<typeof useStatus>
