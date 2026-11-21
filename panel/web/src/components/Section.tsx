import type * as React from 'react'

import { PanelCard } from '@/components/Surface'
import type { Tone } from '@/lib/tone'

/** A section's heading. It existed at 31 sites in three spellings and four
 *  elements, so it is spelled here once.
 *
 *  Happy's grouped-list section title: `meta` 500 in the muted colour, sentence
 *  case (Happy writes it in capitals; the panel keeps its no-all-caps rule).
 *  Still a real heading element, so the page's outline is unchanged. */
export function SectionLabel({ children, as: As = 'h2' }: {
  children: React.ReactNode
  as?: 'h2' | 'h3' | 'legend' | 'span'
}) {
  return (
    <As className="text-meta font-medium text-muted-foreground text-balance">
      {children}
    </As>
  )
}

/** A heading over a surface, the rule on every screen.
 *
 *  It owns NO outer margin, and neither does PanelCard. Section-to-section
 *  spacing is the parent's gap, always. A component carrying its own
 *  `mb-6` doubles up wherever a parent already spaces its children, and thirteen
 *  agents each choosing between the two is thirteen vertical rhythms - which is
 *  the first thing a reader flipping Sessions -> Session -> Machines would
 *  notice.
 *
 *  `boxed={false}` is a heading over loose content: a list of cards, where the
 *  cards below are themselves the objects and a container around them would nest
 *  two identical drawings at the same rung of the ladder. A tone only draws when
 *  boxed, because the rail is an edge of the surface. */
export function Section({ title, as = 'h2', tone, boxed = true, action, children }: {
  title: string
  as?: 'h2' | 'h3'
  tone?: Tone
  boxed?: boolean
  action?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <section className="flex flex-col gap-1.5">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-4">
        <SectionLabel as={as}>{title}</SectionLabel>
        {action}
      </div>
      {boxed ? <PanelCard tone={tone}>{children}</PanelCard> : children}
    </section>
  )
}
