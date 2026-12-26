// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { AppQuestion } from "@/lib/api"
import { count, plural } from "@/lib/format"
import { tr } from "@/lib/lang"

type Account = AppQuestion["accounts"][number]

function mayDo({ writes, direct }: Account) {
  if (writes === "off") return tr("only read", "лише читати")
  const alone = tr("change what others do not see: drafts, notes to Saved Messages, folders, archive, sound",
    "міняти те, чого інші не бачать: чернетки, нотатки у Збережене, папки, архів, звук")
  if (writes === "self") return alone
  const chats = tr(`${count(direct)} ${plural(direct, "chat", "chats")}`, `${count(direct)} ${plural(direct, "чаті", "чатах")}`)
  return alone + (direct
    ? tr(`; write to others in your name: in ${chats} at once, in the rest after you have confirmed it`,
      `; писати іншим від твого імені: у ${chats} одразу, в решті після твого підтвердження`)
    : tr("; write to others in your name after you have confirmed it", "; писати іншим від твого імені після твого підтвердження"))
}

/** What the app gets with a yes, in lines of a name and its text. */
export function givenBy({ accounts, closed, chosen }: AppQuestion): [name: string, text: string][] {
  const does = [...new Set(accounts.map(mayDo))]
  const titles = accounts.map((a) => a.title).join(", "), all = tr("read all of them", "читати всі")
  return [
    [plural(accounts.length, tr("Account", "Акаунт"), tr("Accounts", "Акаунти")), titles || tr("none is connected yet", "ще жодного не підключено")],
    [tr("Chats", "Чати"), chosen != null ? tr(`read only those you have chosen, now ${count(chosen)}`, `читати лише вибрані тобою, зараз ${count(chosen)}`)
      : !closed ? all
      : tr(`${all}, but not those closed to the agent (${count(closed)})`, `${all}, крім закритих для агента (${count(closed)})`)],
    ...(does.length < 2 ? does.map((text) => [tr("In Telegram", "У Telegram"), text] as [string, string])
      : accounts.map((a) => [tr(`In Telegram, ${a.title}`, `У Telegram, ${a.title}`), mayDo(a)] as [string, string])),
  ]
}

/** What the owner has to look at twice before a yes, and the site it is about. */
export function doubtsOf({ host, to, loopback }: AppQuestion): [text: string, site: string][] {
  const doubts: [string, string][] = []
  if (loopback) {
    doubts.push([tr("Any program on this computer can receive the access. It goes to",
      "Отримати доступ може будь-яка програма на цьому компʼютері. Він піде на"), to])
  } else if (to !== host) doubts.push([tr("The access goes to another site:", "Доступ піде на інший сайт:"), to])
  for (const name of new Set([host, to])) {
    if (/(^|\.)xn--/.test(name)) {
      doubts.push([tr("Letters of other alphabets in the address may only look like a site you know:",
        "Літери інших абеток в адресі можуть лише вдавати знайомий сайт:"), name])
    }
  }
  return doubts
}
