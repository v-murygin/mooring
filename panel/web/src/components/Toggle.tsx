import type * as React from 'react'

import { Button } from '@/components/ui/button'

/** A pressed/unpressed pill. Four of them existed in three class strings, and
 *  one carried its state in text colour alone with no border at all - which the
 *  comment in CreateTask.tsx argues against by name.
 *
 *  `aria-pressed:` and NOT `data-[pressed]:`. Tailwind compiles the latter to a
 *  `[data-pressed]` attribute selector, which this component never sets, so
 *  every toggle would draw its pressed state identically to its unpressed one -
 *  silently, and strictly worse than what is there today. `aria-pressed:`
 *  compiles to `[aria-pressed="true"]`, which is exactly what is set here.
 *
 *  THE FILL IS `primary`, NOT `well`, and that is the second correction to this
 *  class string. `bg-well` against the `outline` variant's own `bg-background`
 *  is ground -> well: 1.13:1 in light and 1.25:1 in dark, at or under the
 *  just-noticeable difference - the same measurement index.css already rejected
 *  once for ground -> well, and it fails here for the same reason. The states
 *  this was hiding are not decoration: Board's scouts-only filter, Evidence's
 *  run picker, CreateTask's component/repo pair - the one required choice on
 *  that form - and Settings' theme picker, where "which one am I on" is the
 *  whole control. `aria-pressed` kept all of it correct for a screen reader, so
 *  it was invisible to anyone testing with one.
 *
 *  The border moves with the fill. `aria-pressed:border-border-strong` was a
 *  no-op: `outline` already draws `border-input` and `--input` IS
 *  `var(--border-strong)` (index.css), so the pressed rule set the colour the
 *  button already had. `border-primary` is the one that does something - it
 *  keeps a light hairline from ringing a near-black pill in light, and a dark
 *  one from ringing a near-white pill in dark.
 *
 *  Borrowing the `default` button's filled treatment does not make a toggle a
 *  primary action: `primary` is the near-black/near-white ink of the type
 *  ladder, not one of the six status colours, so it cannot be read as a status
 *  and it does not spend the boldness DESIGN.md reserves for the status rail.
 *  It also survives `outline`'s `hover:bg-accent` unaided - Tailwind registers
 *  the `aria-*` variants after the pseudo-class ones, so at equal specificity
 *  the pressed rule is emitted last and wins. Compiled through the installed
 *  Tailwind to be sure, because the reverse order would have made a pressed
 *  pill drop back to unpressed under the cursor.
 *
 *  The accessible name comes from `children` and must keep its identifying words
 *  in BOTH states: the Board appends a tick rather than substituting one, so the
 *  name never stops saying "scouts only". Append, do not replace. */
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
      className="aria-pressed:border-primary aria-pressed:bg-primary aria-pressed:text-primary-foreground"
    >
      {children}
    </Button>
  )
}
