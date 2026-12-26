// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createContext } from "react"
import { tr } from "@/lib/lang"

/** How many requests of the agent wait for the owner, for the bar of a page: on a phone the menu with the number is closed. */
export const Waiting = createContext(0)

export const waitingText = (n: number) => tr(`Agent, requests waiting: ${n}`, `Агент, запитів чекає: ${n}`)
