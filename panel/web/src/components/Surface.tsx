import type * as React from 'react'

import { cn } from '@/lib/utils'
import { toneRail, toneTint, type Tone } from '@/lib/tone'

/** An object on the page: the middle rung of the three-step elevation ladder.
 *
 *  A card carries state on its EDGE and never on its fill. It gets the rail and
 *  it gets NO tint, ever - every Board task card carries a tone, so a tinted
 *  card would make a normal Board a page of filled colour blocks with a hairline
 *  drawn beside each one, and a 3px edge next to a filled panel of the same hue
 *  is not a signature. It would also revive the thing the ladder exists to fix:
 *  today the only filled boxes in the app are error tints, so "this box has a
 *  background" reads as "something is wrong". */
export function PanelCard({
  tone, as: As = 'div', className, children, ...rest
}: {
  tone?: Tone
  as?: 'div' | 'li' | 'section' | 'form'
  className?: string
  children: React.ReactNode
} & React.HTMLAttributes<HTMLElement>) {
  return (
    <As
      className={cn(
        'rounded-lg border border-border bg-surface p-3',
        tone && toneRail[tone],
        className,
      )}
      {...rest}
    >
      {children}
    </As>
  )
}

/** A block inset INSIDE a card: the top rung of the ladder. Agent prose, a
 *  nested form, a refusal, a measurement group. Four things, and that is the
 *  whole list.
 *
 *  A well carries its state on its FILL, and the tint REPLACES `bg-well` rather
 *  than sitting on top of it. That is arithmetic, not taste: a tint composited
 *  over the well fill drops tone text to 3.7-4.1:1 in light, where the same tint
 *  on the card's `--surface` measures 5.4-5.7:1. Dropping the fill puts the tint
 *  exactly where it was measured - which is also why "inside a card" is a hard
 *  requirement and not a description.
 *
 *  A well never contains another well. One level of inset, and if you want a
 *  third you want a second card. */
export function Well({ tone, className, children }: {
  tone?: Tone
  className?: string
  children: React.ReactNode
}) {
  return (
    <div
      className={cn(
        'rounded-md border border-border p-2',
        tone ? cn(toneRail[tone], toneTint[tone]) : 'bg-well',
        className,
      )}
    >
      {children}
    </div>
  )
}
