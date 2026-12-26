// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import type { Question } from "@/components/confirm-dialog"
import type { api, Setting, Settings, SettingValue, WritesLevel } from "@/lib/api"

/** Its key among the settings of the page: it is changed, saved and put back with them, only the address on the server is its own. */
export const LEVEL = "writes"

/** Each lets the agent do what the one before it does. */
export const LEVELS: { id: WritesLevel; name: string; about: string }[] = [
  { id: "off", name: "Лише читати", about: "У Telegram агент нічого не змінює." },
  { id: "self", name: "Для мене", about: "Чернетки, нотатки у Збережене, папки, архів, звук. Інші цього не бачать." },
  { id: "send", name: "Ще й повідомлення", about: "Коли попросиш: у вибраних чатах одразу, в інших після твого підтвердження." },
]

export function withLevel({ writes, ...settings }: Awaited<ReturnType<typeof api.settings>>): Settings {
  const level: Setting = {
    key: LEVEL, kind: "level", value: writes, label: "Дозволено", min: 0, max: 0, unit: "",
    help: 'Чати, у які агент пише одразу, вибираєш на сторінці "Чати" в меню біля чату.',
  }
  return { ...settings, groups: [{ id: LEVEL, title: "Що агент може робити в Telegram", shared: false, items: [level] }, ...settings.groups] }
}

export const levelOf = (settings: Settings) => settings.groups.flatMap((g) => g.items).find((s) => s.kind === "level")?.value as WritesLevel | undefined

export const letsWrite = (values: Record<string, SettingValue>) => values[LEVEL] === "send"

export const WRITE_QUESTION: Question = {
  title: "Дозволити агенту повідомлення?", yes: "Дозволити", calm: true,
  text: "Коли попросиш, агент зможе писати іншим від твого імені, правити й видаляти повідомлення, ставити реакції. Кожна така дія чекатиме твого підтвердження, крім чатів, де ти дозволиш писати одразу. "
    + "Видалення теж підтверджуєш; без питання агент прибере лише те, що сам щойно написав одразу. Якщо якимсь чатам уже дозволено писати одразу, там агент почне одразу.",
}
