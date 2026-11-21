import type * as React from 'react'

import { Button } from '@/components/ui/button'

/** A pressed/unpressed pill (a filter, the Debug switch, a recent folder). Its
 *  state is carried by fill and border, never by text colour alone. A choice of
 *  one out of a few is `Segmented`, not a row of these.
 *
 *  `aria-pressed:` and NOT `data-[pressed]:`. Tailwind compiles the latter to a
 *  `[data-pressed]` attribute selector, which this component never sets, so
 *  every toggle would draw its pressed state identically to its unpressed one -
 *  silently, and strictly worse than what is there today. `aria-pressed:`
 *  compiles to `[aria-pressed="true"]`, which is exactly what is set here.
 *
 *  THE FILL IS `primary`, NOT `well`. `bg-well` against the page is ground ->
 *  well, about 1.2:1 in either theme, at the just-noticeable difference - and
 *  "is this on" is the whole control. `aria-pressed` keeps it correct for a
 *  screen reader, so a weak fill is invisible to anyone testing with one. The
 *  border moves with the fill, so no hairline rings the ink pill.
 *
 *  `primary` is the ink of the type ladder, not a status colour, so a pressed
 *  pill cannot be read as a state. The pressed hover is spelled out
 *  (`aria-pressed:hover:`) so the cursor dims the ink instead of falling back to
 *  `outline`'s well hover.
 *
 *  The accessible name comes from `children` and must keep its identifying words
 *  in BOTH states: a caller appends a tick rather than substituting one, so the
 *  name never stops saying "needs input only". Append, do not replace. */
export function Toggle({ pressed, onToggle, children, size = 'default' }: {
  pressed: boolean
  onToggle: () => void
  children: React.ReactNode
  size?: 'default' | 'sm'
}) {
  return (
    <Button
      type="button"
      variant="outline"
      size={size}
      aria-pressed={pressed}
      onClick={onToggle}
      className="rounded-full aria-pressed:border-primary aria-pressed:bg-primary aria-pressed:text-primary-foreground aria-pressed:hover:bg-primary/90"
    >
      {children}
    </Button>
  )
}
