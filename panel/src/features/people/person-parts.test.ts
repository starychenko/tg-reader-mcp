// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { createElement } from "react"
import { renderToStaticMarkup } from "react-dom/server"
import { expect, it } from "vitest"
import { GroupBadges } from "./person-parts"

it("shows the first groups of a person and names the rest behind their number", () => {
  const badges = (n: number) => renderToStaticMarkup(createElement(GroupBadges, { groups: ["Apple", "Garmin", "LEGO", "Склад", "Сайт"].slice(0, n) }))
  expect(badges(3)).not.toContain("+")
  expect(badges(5)).toContain("+2")
  expect(badges(5)).toContain("і ще: Склад, Сайт")
})
