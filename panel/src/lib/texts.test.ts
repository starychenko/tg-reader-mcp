// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { readdirSync, readFileSync } from "node:fs"
import path from "node:path"
import ts from "typescript"
import { expect, it } from "vitest"
import { LEFT } from "./left"

// What the owner reads is there in both languages, as in reader/lang.py: tr(<English>, <Ukrainian>). Both have the same values in them.
// A text in English alone is seen only between tags; in a string it looks like any other: toast("Saved").
const CYRILLIC = /\p{Script=Cyrillic}/u, LETTER = /\p{L}/u, TYPOGRAPHIC = /[\u2013\u2014\u2018-\u201d]/
const NO_WORDS = new Set(["2-digit"])   // of Intl

/** The text of a node itself: of a string, of a piece of a template, between tags. */
const own = (n: ts.Node) => (!ts.isIdentifier(n) && "text" in n ? String(n.text) : "")

function inside(n: ts.Node): ts.Node[] {
  const parts = [n]
  ts.forEachChild(n, (c) => { parts.push(...inside(c)) })
  return parts
}
const said = (n: ts.Node) => inside(n).map(own).join("")
const names = (n: ts.Node) => new Set(inside(n).filter(ts.isIdentifier).map((x) => x.text).filter((x) => x !== "plural"))
/** Is there a space at the start of a string, and at its end? */
const spaces = (n: ts.Node) => (ts.isStringLiteralLike(n) || ts.isTemplateExpression(n) ? [/^.\s/, /\s.$/].map((x) => x.test(n.getText())).join() : "")

function wrongPair(pair: ts.CallExpression) {
  const [en, uk] = pair.arguments
  if (!en || !uk || pair.arguments.length > 2) return "not two texts"
  const a = said(en), b = said(uk)
  if (!a.trim() || !b.trim()) return "not two texts"
  if (CYRILLIC.test(a) || TYPOGRAPHIC.test(a)) return "not plain English"
  if (!CYRILLIC.test(b) && LETTER.test(a + b) && !NO_WORDS.has(b)) return "not Ukrainian"
  const x = names(en), y = names(uk), other = [...x, ...y].filter((name) => !x.has(name) || !y.has(name))
  if (other.length) return `other values (${other.join(", ")})`
  return spaces(en) === spaces(uk) ? "" : "other spaces around"
}

/** What is wrong with the texts of a file, line by line. */
function wrong(source: string, name = "sample.tsx") {
  const file = ts.createSourceFile(name, source, ts.ScriptTarget.Latest, true), bad: string[] = []
  const say = (n: ts.Node, why: string) => {
    if (why) bad.push(`${name}:${file.getLineAndCharacterOfPosition(n.getStart()).line + 1}: ${why}: ${n.getText().trim().slice(0, 80)}`)
  }
  const look = (n: ts.Node): void => {
    if (ts.isCallExpression(n) && n.expression.getText() === "tr") return say(n, wrongPair(n))
    if (CYRILLIC.test(own(n))) say(n, "not in tr()")
    else if (ts.isJsxText(n) && /[a-z]{3}/i.test(n.text)) say(n, "in English alone")
    else if (ts.isStringLiteral(n) && /^uk(-UA)?$/.test(n.text) && name !== "lib/lang.ts") say(n, "the language is named in lib/lang.ts alone")
    ts.forEachChild(n, look)
  }
  ts.forEachChild(file, look)
  return bad
}

it.each([
  'x = tr("Chats", "Чати")',
  'x = tr(`${count(n)} ${plural(n, "chat", "chats")}`, `${count(n)} ${plural(n, "чат", "чати", "чатів")}`)',
  "x = <p title={y}>{tr(<>Chat <b>{y}</b></>, <>Чат <b>{y}</b></>)}</p>",
  'x = tr(".", ",") + tr<A | B>("numeric", "2-digit")',
  "x = /* чат */ <p>© 2026 {y} GB</p>",
])("takes %s", (source) => { expect(wrong(source)).toEqual([]) })

it.each([
  'x = "чат"', "x = `чат ${y}`", "x = `${y} чат`", 'x = y ? "чат" : ""', "x = <p>чат</p>", 'x = <p title="чат" />', "x = /чат/", 'x = say("Chat", "Чат")',
  "x = <p>Saved</p>",
  'x = tr("Chat")', 'x = tr("Chat", "Чат", 1)', 'x = tr("", "Чат")',
  'x = tr("чат", "чат")', 'x = tr("Chat", "Chat")', 'x = tr("The “chat”", "Чат")', 'x = tr("Chat – here", "Чат")',
  "x = tr(`${a} chats`, `${b} чатів`)", 'x = tr("chats", `${a} чатів`)', "x = tr(<>Chat <b>{y}</b></>, <>Чат {y}</>)",
  'x = tr("Chat ", "Чат")', "x = tr(` and ${a}`, `і ${a}`)",
  'x = a.localeCompare(b, "uk")', 'x = new Intl.NumberFormat("uk-UA")',
])("does not take %s", (source) => { expect(wrong(source)).toHaveLength(1) })

const SRC = path.resolve(import.meta.dirname, "..")

it("has every text of the panel in both languages", () => {
  const files = readdirSync(SRC, { recursive: true, encoding: "utf8" }).map((f) => f.replaceAll("\\", "/"))
    .filter((f) => /\.tsx?$/.test(f) && !f.endsWith(".test.ts") && !LEFT.has(/^features\/([^/]+)/.exec(f)?.[1] ?? ""))
  expect(files).toEqual(expect.arrayContaining(["app.tsx", "components/ui/sidebar.tsx", "lib/api.ts"]))
  expect(files.flatMap((f) => wrong(readFileSync(path.join(SRC, f), "utf8"), f))).toEqual([])
})

it("has a page of neither language, with the tag the server writes the language into", () => {
  const html = readFileSync(path.join(SRC, "../index.html"), "utf8")
  expect(html).not.toMatch(CYRILLIC)
  expect(html).toContain('<html lang="uk">')   // as reader/admin.py looks for it; "en" is only for a while, with npm run dev
})
