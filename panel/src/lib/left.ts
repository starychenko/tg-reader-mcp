// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
/** The folders of features/ that are in Ukrainian alone so far: texts.test.ts and english.test.ts skip them. Whoever puts the texts of
 *  a folder into tr() takes it out of here; with the last one this file goes too. */
export const LEFT: ReadonlySet<string> = new Set<string>([
  "chats", "status",

  "people", "decisions",

  "settings", "agent",

  "signin", "accounts", "shell",
])
