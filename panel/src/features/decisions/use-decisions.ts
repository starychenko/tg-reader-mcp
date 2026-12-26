// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useAnswer } from "@/hooks/use-answer"
import { api } from "@/lib/api"

export const useDecisions = (account: string | null) =>
  useAnswer({ queryKey: ["decisions", account], queryFn: () => api.decisions(account!), enabled: account != null })
