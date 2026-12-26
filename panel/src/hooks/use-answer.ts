// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { useQuery } from "@tanstack/react-query"
import { useState } from "react"

/** useQuery whose last error stays while it is asked again. Without data the library forgets it at once, and what shows it would leave
    the page with the very button that was pressed to ask. */
export function useAnswer<T>(options: Parameters<typeof useQuery<T>>[0]) {
  const query = useQuery(options)
  const [last, setLast] = useState(query.error)
  const error = query.isFetching && query.data === undefined ? last : query.error
  if (error !== last) setLast(error)
  return { ...query, error }
}
