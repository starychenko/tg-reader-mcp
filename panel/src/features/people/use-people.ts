// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useAnswer } from "@/hooks/use-answer"
import { api } from "@/lib/api"
import { inAlphabet } from "./people"

export const usePeople = (account: string | null) =>
  useAnswer({ queryKey: ["people", account], queryFn: () => api.people(account!).then(inAlphabet), enabled: account != null })
