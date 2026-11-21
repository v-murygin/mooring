import type * as React from 'react'

import { cn } from '@/lib/utils'
import { toneRail, toneTint, type Tone } from '@/lib/tone'

/** An object on the page: a grouped card, flat on `--card` (Happy's grouped
 *  list card - no border, no shadow; the card plane itself separates it from
 *  the ground and the sidebar).
 *
 *  A card carries state on its EDGE and never on its fill. It gets the rail and
 *  it gets NO tint, ever - a list where every card carries a tone (one per
 *  session, say) would become a page of filled colour blocks with a hairline
 *  drawn beside each one, and a 3px edge next to a filled panel of the same hue
 *  is not a signature. It would also revive the thing the ladder exists to fix:
 *  when the only filled boxes are error tints, "this box has a background" reads
 *  as "something is wrong". */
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
        'rounded-lg bg-card p-4',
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
 *  than sitting on top of it. That is arithmetic, not taste: a `/15` tint
 *  composited over the well fill drops tone text to 3.90-4.26:1 in light. A
 *  toned well brings its own `--surface` under the tint (the tint is a layer
 *  behind the content, clipped to the padding box by `overflow-hidden`), so the
 *  pair is the measured "tint over surface" wherever the well lands - in a
 *  card, and also on a dialog, a sheet or the dock's raised cards, where the
 *  tint straight on `--raised` measures 3.24 (running) - 3.48 (bad) in dark.
 *  Even over surface, dark running and bad stay under 4.5:1 (3.90 / 4.23), so
 *  a toned well's words are `--foreground`: the tone is the rail and the icon
 *  (DESIGN.md 2.2).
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
        tone ? cn('relative isolate overflow-hidden bg-surface', toneRail[tone]) : 'bg-well',
        className,
      )}
    >
      {tone && <span aria-hidden="true" className={cn('absolute inset-0 -z-10', toneTint[tone])} />}
      {children}
    </div>
  )
}
