// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Question } from "@/components/confirm-dialog"
import type { api, Setting, Settings, SettingValue, WritesLevel } from "@/lib/api"
import { tr } from "@/lib/lang"
import { aheadQuestion } from "@/lib/scheduled"

/** Its key among the settings of the page: it is changed, saved and put back with them, only the address on the server is its own. */
export const LEVEL = "writes"

/** Each lets the agent do what the one before it does. */
export const LEVELS: { id: WritesLevel; name: string; about: string }[] = [
  { id: "off", name: tr("Only read", "Лише читати"), about: tr("The agent changes nothing in Telegram.", "У Telegram агент нічого не змінює.") },
  {
    id: "self", name: tr("For me", "Для мене"),
    about: tr("Drafts, notes to Saved Messages, folders, archive, sound. Others do not see any of it.",
      "Чернетки, нотатки у Збережене, папки, архів, звук. Інші цього не бачать."),
  },
  {
    id: "send", name: tr("Messages too", "Ще й повідомлення"),
    about: tr("When you ask for it: at once in the chats where you allow that; in the others it sees, only after you confirm.",
      "Коли попросиш: одразу в чатах, де ти це дозволиш, в інших, які він бачить, після твого підтвердження."),
  },
]

export function withLevel({ writes, ...settings }: Awaited<ReturnType<typeof api.settings>>): Settings {
  const level: Setting = {
    key: LEVEL, kind: "level", value: writes, label: tr("Allowed", "Дозволено"), min: 0, max: 0, unit: "",
    help: tr('You allow writing at once on the Chats page, in the menu next to a chat.',
      'Писати одразу дозволяєш на сторінці "Чати", у меню біля чату.'),
  }
  return { ...settings, groups: [{ id: LEVEL, title: tr("What the agent may do in Telegram", "Що агент може робити в Telegram"), shared: false, items: [level] }, ...settings.groups] }
}

export const levelOf = (settings: Settings) => settings.groups.flatMap((g) => g.items).find((s) => s.kind === "level")?.value as WritesLevel | undefined

export const letsWrite = (values: Record<string, SettingValue>) => values[LEVEL] === "send"

/** `n`: how many messages agents have scheduled that are to be sent when they may write no more. */
export const lessQuestion = (n: number) =>
  aheadQuestion(tr("Stop the agent from writing messages?", "Заборонити агенту повідомлення?"), tr("Save", "Зберегти"), n)

export const WRITE_QUESTION: Question = {
  title: tr("Allow the agent to write messages?", "Дозволити агенту повідомлення?"), yes: tr("Allow", "Дозволити"), calm: true,
  text: tr("When you ask for it, the agent will be able to write to others in your name, edit and delete messages, and react to them. "
    + "Each of these will wait for you to confirm it, except in the chats where you let the agent write at once. You confirm deletions there too: "
    + "without asking, the agent only takes back what it has just written there itself. If you have already let it write at once in some chats, it will start there right away.",
    "Коли попросиш, агент зможе писати іншим від твого імені, правити й видаляти повідомлення, ставити реакції. Кожна така дія чекатиме твого підтвердження, крім чатів, де ти дозволиш писати одразу. "
      + "Видалення теж підтверджуєш; без питання агент прибере лише те, що сам щойно написав одразу. Якщо якимсь чатам уже дозволено писати одразу, там агент почне одразу."),
}
