import type * as React from 'react'

import { PanelCard } from '@/components/Surface'
import type { Tone } from '@/lib/tone'

/** The eyebrow. It existed at 31 sites in three spellings and four elements.
 *
 *  `text-muted-foreground` and not `text-subtle`: an eyebrow names the block
 *  under it, which is a fact, and the subtle token is only ever allowed to carry
 *  something already stated elsewhere. */
export function SectionLabel({ children, as: As = 'h2' }: {
  children: React.ReactNode
  as?: 'h2' | 'h3' | 'legend' | 'span'
}) {
  return (
    <As className="text-eyebrow font-medium uppercase tracking-wide text-muted-foreground">
      {children}
    </As>
  )
}

/** An eyebrow over a surface. On exactly one screen (Health) a section already
 *  introduced a surface; this makes that the rule everywhere.
 *
 *  It owns NO outer margin, and neither does PanelCard. Section-to-section
 *  spacing is `space-y-6` on the parent, always. A component carrying its own
 *  `mb-6` doubles up wherever a parent already spaces its children, and thirteen
 *  agents each choosing between the two is thirteen vertical rhythms - which is
 *  the first thing a reader flipping Board -> Task -> Run would notice.
 *
 *  `boxed={false}` is an eyebrow over loose content: a Board column, where the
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
    <section className="space-y-2">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <SectionLabel as={as}>{title}</SectionLabel>
        {action}
      </div>
      {boxed ? <PanelCard tone={tone}>{children}</PanelCard> : children}
    </section>
  )
}
