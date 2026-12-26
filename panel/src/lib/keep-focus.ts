// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
/** A part of the row in that place of a list, or of the last row: the one that stood there may have left the view. */
export function inRow(list: ParentNode | null, row: number, part: string) {
  const rows = list?.querySelectorAll("[data-rows] > *") ?? []
  return rows[Math.min(row, rows.length - 1)]?.querySelector<HTMLElement>(part)
}

/** What was pressed may leave the page with what it did, and the focus with it: the keyboard goes on from `to`, or from the
    beginning of the page. A few frames, because the page is drawn anew a little later than the data come. */
export function keepFocus(to?: () => HTMLElement | null | undefined, frames = 10) {
  requestAnimationFrame(() => {
    if (document.activeElement === document.body) (to?.() ?? document.querySelector<HTMLElement>("main"))?.focus({ preventScroll: true })
    else if (frames > 1) keepFocus(to, frames - 1)
  })
}
