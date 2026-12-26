// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { TriangleAlertIcon } from "lucide-react"
import { useEffect, useState } from "react"
import { BusyButton } from "@/components/busy-button"
import { LoadError } from "@/components/load-error"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Card, CardContent, CardFooter, CardHeader } from "@/components/ui/card"
import { Spinner } from "@/components/ui/spinner"
import { useAnswer } from "@/hooks/use-answer"
import { useReturns } from "@/hooks/use-returns"
import { useSettled } from "@/hooks/use-settled"
import { api, errorText, type AppQuestion } from "@/lib/api"
import { tr } from "@/lib/lang"
import { doubtsOf, givenBy } from "./connect"

const PANEL = tr("Unofficial Telegram MCP", "Неофіційний Telegram MCP")

/** Where an app sends the browser of the owner to be let in: reader/oauth.py, AUTHORIZE. A page of its own, without the menu: the
    answer takes him back to the app. What is wrong with the question is said here, and nobody is sent anywhere with it. */
export function ConnectPage() {
  const { data, error, isFetching, refetch } = useAnswer({ queryKey: ["app"], queryFn: () => api.askApp(location.search.slice(1)), staleTime: Infinity })
  const [answering, setAnswering] = useState<"yes" | "no" | null>(null)
  const [refused, setRefused] = useState("")
  const failure = refused || (error && errorText(error))
  useEffect(() => { document.title = `${tr("Connect an app", "Підключити застосунок")} - ${PANEL}` }, [])

  async function answer(question: AppQuestion, yes: boolean) {
    setAnswering(yes ? "yes" : "no")
    try {
      location.assign((await api.answerApp(question.id, yes)).to)   // the buttons stay busy: the page goes away
    } catch (e) {
      setRefused(errorText(e))
      setAnswering(null)
    }
  }
  const again = async () => {
    await refetch()   // another question about the same: the old one may be answered already
    setRefused("")
  }

  return (
    <main tabIndex={-1} aria-busy={!data && !failure} className="mx-auto flex min-h-dvh w-full max-w-xl flex-col justify-center gap-4 px-4 py-6 outline-none">
      <p className="text-center text-sm text-muted-foreground">{PANEL}</p>
      {failure ? (
        <LoadError title={tr("Could not connect the app", "Не вдалося підключити застосунок")} text={failure} onRetry={() => void again()} busy={isFetching} />
      ) : data ? <Question question={data} answering={answering} onAnswer={(yes) => void answer(data, yes)} /> : (
        <p role="status" className="flex items-center justify-center gap-2 text-sm">
          <Spinner role="none" aria-hidden /> {tr("Asking the app who it is...", "Питаємо застосунок, хто він...")}
        </p>
      )}
    </main>
  )
}

export function Question({ question: q, answering, onAnswer }: { question: AppQuestion; answering: "yes" | "no" | null; onAnswer: (yes: boolean) => void }) {
  const busy = !useSettled(`${q.id} ${useReturns()}`) || answering != null
  return (
    <Card className="gap-5 py-5 shadow-none">
      <CardHeader className="gap-3 px-5">
        <h1 className="text-base font-semibold tracking-tight">{tr("Connect an app?", "Підключити застосунок?")}</h1>
        <p className="text-sm text-muted-foreground">
          <strong className="block text-xl leading-snug font-semibold wrap-anywhere text-foreground">{q.host}</strong>
          <span className="wrap-anywhere">{tr(`calls itself "${q.name}"`, `називає себе "${q.name}"`)}</span>
        </p>
      </CardHeader>
      <CardContent className="grid gap-4 px-5">
        {doubtsOf(q).map(([text, site]) => (
          <Alert key={text + site} role="note" className="border-warning/40 bg-warning/8 text-warning">
            <TriangleAlertIcon />
            {/* the name of a site is broken only where it is longer than the line */}
            <AlertDescription className="text-foreground">
              <p>{text} <strong className="inline-block max-w-full font-medium wrap-anywhere">{site}</strong></p>
            </AlertDescription>
          </Alert>
        ))}
        <dl className="grid gap-3">
          {givenBy(q).map(([name, text]) => (
            <div key={name}>
              <dt className="text-xs wrap-anywhere text-muted-foreground">{name}</dt>
              <dd className="mt-0.5 text-sm wrap-anywhere">{text}</dd>
            </div>
          ))}
        </dl>
        <p className="text-sm text-muted-foreground">
          {tr("It gets the same access as your agent, with every later change of it. You can take it back on the Agent page. "
            + "Agree only if you have just started this in the app yourself.",
            'Це той самий доступ, що має твій агент, з усіма його майбутніми змінами. Відкликати його можна на сторінці "Агент". '
              + "Погоджуйся, лише якщо ти сам щойно почав це в застосунку.")}
        </p>
      </CardContent>
      <CardFooter className="gap-3 px-5 sm:justify-end">
        <BusyButton variant="outline" className="max-sm:flex-1" busy={busy} onClick={() => onAnswer(false)}>
          {answering === "no" && <Spinner />}{tr("Cancel", "Скасувати")}
        </BusyButton>
        <BusyButton className="max-sm:flex-1" busy={busy} onClick={() => onAnswer(true)}>
          {answering === "yes" && <Spinner />}{tr("Connect", "Підключити")}
        </BusyButton>
      </CardFooter>
    </Card>
  )
}
