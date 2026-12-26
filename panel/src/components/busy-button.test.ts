// Copyright (c) 2026 Yevhenii Starychenko. AGPL-3.0-only with the additional terms of NOTICE.
import { expect, it, vi } from "vitest"
import { BusyButton } from "./busy-button"

it("takes no presses while busy, but stays where the keyboard can be", () => {
  const onClick = vi.fn(), propsOf = (busy: boolean) => BusyButton({ busy, onClick }).props
  propsOf(false).onClick()
  expect(onClick).toHaveBeenCalledOnce()
  const { "aria-disabled": still, disabled, onClick: press } = propsOf(true), click = { preventDefault: vi.fn() }
  press(click)
  expect({ still, disabled }).toEqual({ still: true, disabled: undefined })
  expect(onClick).toHaveBeenCalledOnce()
  expect(click.preventDefault).toHaveBeenCalledOnce()   // nor does Enter in a field: it presses the button that sends the form
})
