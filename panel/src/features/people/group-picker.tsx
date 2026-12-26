// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { PlusIcon, XIcon } from "lucide-react"
import { useRef, useState, type KeyboardEvent, type RefObject } from "react"
import { flushSync } from "react-dom"
import { Button } from "@/components/ui/button"
import { Field, FieldDescription, FieldError, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import type { PeopleGroup } from "@/lib/api"
import { count } from "@/lib/format"
import { tr } from "@/lib/lang"
import { cn } from "@/lib/utils"
import { GROUP, NEW_NAME, offerGroups, tidy } from "./groups"

/** So many stand under the field; the rest on request. */
const MOST = 8
const PILL = "h-auto min-h-6 max-w-full py-1 text-left font-normal text-foreground wrap-anywhere whitespace-normal touch:min-h-10 touch:px-3 touch:has-[>svg]:px-3"
const optionId = (i: number) => `person-group-${i}`

/** The groups of a person: the chosen ones above the field, each goes away with a click, under it those to choose from. */
export function GroupPicker({ groups, chosen, typed, input, error, onChange, onTyped }: {
  groups: PeopleGroup[]
  chosen: string[]
  /** what is typed and not chosen yet: the window asks about it before it saves */
  typed: string
  input: RefObject<HTMLInputElement | null>
  error: string | undefined
  onChange: (chosen: string[]) => void
  onTyped: (typed: string) => void
}) {
  const picked = useRef<HTMLDivElement>(null)
  const [moved, setMoved] = useState<number | null>(null)   // the option the arrows went to
  const [all, setAll] = useState(false)
  const offer = offerGroups(groups, chosen, typed), found = all ? offer.found : offer.found.slice(0, MOST)
  const options = offer.create ? [...found, offer.create] : found
  // Enter takes the first one for what is typed, but not another group for the name of a chosen one
  const active = moved ?? (tidy(typed) && !offer.chosen ? 0 : -1)
  const full = chosen.length >= GROUP.perPerson

  // on a phone the focus would open the keyboard over the window
  const toInput = () => { if (matchMedia("(pointer: fine)").matches) input.current?.focus() }
  const type = (text: string) => { setMoved(null); onTyped(text) }
  const choose = (name: string) => { onChange([...chosen, name]); type(""); toInput() }
  const remove = (name: string) => {
    flushSync(() => onChange(chosen.filter((c) => c !== name)))
    const left = picked.current?.querySelectorAll("button"), next = left?.[Math.min(chosen.indexOf(name), left.length - 1)]
    if (next) next.focus(); else toInput()   // the pressed button is gone
  }

  function onKeyDown(e: KeyboardEvent) {
    if (e.nativeEvent.isComposing) return
    if (e.key === "Enter") {
      if (active < 0 && !tidy(typed)) return   // it sends the form, as in any other field
      e.preventDefault()
      const name = options[active]
      if (name) choose(name); else if (offer.chosen) type("")
    } else if ((e.key === "ArrowDown" || e.key === "ArrowUp") && options.length) {
      e.preventDefault()
      const to = e.key === "ArrowDown" ? (active + 1) % options.length : (active > 0 ? active : options.length) - 1
      setMoved(to)
      document.getElementById(optionId(to))?.scrollIntoView({ block: "nearest" })
    }
  }

  return (
    <Field data-invalid={!!error} className="gap-2">
      <FieldLabel htmlFor="person-groups">{tr("Groups of people", "Групи людей")}</FieldLabel>
      {chosen.length > 0 && (
        <div ref={picked} role="group" aria-label={tr("Chosen groups", "Вибрані групи")} className="flex flex-wrap gap-1.5">
          {chosen.map((g) => (
            <Button key={g} type="button" variant="outline" size="xs" aria-label={tr(`Remove the group ${g}`, `Прибрати групу ${g}`)} onClick={() => remove(g)}
              className={cn(PILL, "border-primary/50 bg-primary/6 dark:border-primary/50 dark:bg-primary/15")}>{g}<XIcon className="text-muted-foreground" /></Button>
          ))}
        </div>
      )}
      {/* in a box of its own: Field gives .sr-only its full width back, and a long text would let the window scroll sideways */}
      <div className="contents"><span role="status" className="sr-only">{chosen.length > 0 && tr(`Chosen: ${chosen.join(", ")}`, `Вибрано: ${chosen.join(", ")}`)}</span></div>
      <Input id="person-groups" ref={input} value={typed} onChange={(e) => type(e.target.value)} onKeyDown={onKeyDown} readOnly={full} maxLength={GROUP.name} autoComplete="off"
        placeholder={groups.length ? tr("Find or create a group", "Знайти або створити групу") : NEW_NAME}
        role="combobox" aria-expanded={options.length > 0} aria-controls="person-groups-list" aria-autocomplete="list"
        aria-activedescendant={options[active] ? optionId(active) : undefined} aria-invalid={!!error} aria-describedby={error ? "person-groups-error" : undefined} />
      {error && <FieldError id="person-groups-error">{error}</FieldError>}
      {full && <FieldDescription>{tr(`A person can be in ${GROUP.perPerson} groups at most. To add another one, remove one of those chosen.`,
        `Це вже ${GROUP.perPerson} груп, більше не можна. Щоб додати іншу, прибери одну з вибраних.`)}</FieldDescription>}
      {offer.chosen && (
        <FieldDescription className="wrap-anywhere">{tr(`The group "${offer.chosen}" is already chosen.`, `Групу "${offer.chosen}" вже вибрано.`)}</FieldDescription>
      )}
      {options.length > 0 && (
        // not from the field: on a phone the keyboard would close and the list would jump away from under the finger
        <div id="person-groups-list" role="listbox" aria-label={tr("Groups to choose from", "Групи, які можна вибрати")} className="flex flex-wrap gap-1.5"
          onMouseDown={(e) => e.preventDefault()}>
          {options.map((name, i) => (
            <Button key={name} id={optionId(i)} type="button" role="option" tabIndex={-1} aria-selected={i === active} variant="outline" size="xs"
              className={cn(PILL, "aria-selected:border-ring aria-selected:bg-accent aria-selected:ring-2 aria-selected:ring-ring/50", name === offer.create && "border-dashed")}
              onClick={() => choose(name)}>{name === offer.create ? <><PlusIcon />{tr(`Create the group "${name}"`, `Створити групу "${name}"`)}</> : name}</Button>
          ))}
        </div>
      )}
      {offer.found.length > found.length && (
        <Button type="button" variant="ghost" size="xs" className="font-normal text-muted-foreground touch:h-10" onClick={() => { setAll(true); toInput() }}>
          {tr("Show more", "Показати ще")} ({count(offer.found.length - found.length)})
        </Button>
      )}
    </Field>
  )
}
