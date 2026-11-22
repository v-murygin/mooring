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

/** A heading over a surface. It owns NO outer margin, and neither does PanelCard: spacing is
 *  the parent's gap. `boxed={false}` is a heading over loose content such as a list of
 *  cards; a tone draws only when boxed. */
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
