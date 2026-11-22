import type * as React from 'react'

import { cn } from '@/lib/utils'
import { toneRail, toneTint, type Tone } from '@/lib/tone'

/** An object on the page: a grouped card, flat on `--card` (Happy's grouped list card). A
 *  card carries state on its EDGE (the rail) and NEVER a tint, so a filled box keeps meaning
 *  that something is wrong. */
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

/** A block inset INSIDE a card: agent prose, a nested form, a refusal, a measurement group.
 *  A toned well's tint REPLACES `bg-well` and sits over its own `--surface` (a `/15` tint
 *  over the well fill drops tone text under 4:1), and its words stay `--foreground`: the
 *  tone is the rail and the icon. A well never contains another well. */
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
