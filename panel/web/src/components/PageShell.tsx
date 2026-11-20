import type * as React from 'react'
import { ChevronLeft } from 'lucide-react'
import { Link } from 'react-router-dom'

import { cn } from '@/lib/utils'

/** TWO widths, and the reason there are two rather than one.
 *
 *  Revision 1 had one, and the argument for it was that Board -> Task -> Run
 *  rewrapped and re-centred twice in two clicks. That argument is right about
 *  the annoyance and wrong about the cure: it put every route on `max-w-3xl`,
 *  which is 768px, and the Board is a four-lane board whose entire job is being
 *  scanned across. Squeezing it to 768px did not make the panel consistent, it
 *  made the one screen that is looked at daily unusable, and the owner said so
 *  in those words.
 *
 *  So the rule is by SHAPE, not by route: content that is read runs narrow,
 *  content that is scanned across runs wide. Two values, no third, and the
 *  choice is made once here rather than as a `max-w` typed at each call site,
 *  which is the drift this component was written to stop.
 *
 *    narrow  max-w-3xl   Task, Automation, Settings, Evidence - prose, forms,
 *                        and a measure that stays readable.
 *    wide    max-w-6xl   Board and Run - a lane grid and a stage grid, both of
 *                        which are comparisons and need the room to be one.
 *
 *  It owns no vertical rhythm either - it is a block container and its children
 *  are spaced by the screen with `space-y-6` (`space-y-8` on the two screens
 *  that compose other screens). `gap-*` on it silently produces 0px.
 *
 *  Emitted exactly ONCE per route, and never by a screen composed inside
 *  another one: Automation renders Schedules and Scouts, Settings renders Health
 *  and the ledger peek, and a shell in both places nests the padding inside
 *  itself for a visibly narrower, double-padded body. */
export function PageShell({ width = 'narrow', children }: {
  width?: 'narrow' | 'wide'
  children: React.ReactNode
}) {
  return (
    <div className={cn(
      'mx-auto w-full px-4 py-4',
      width === 'wide' ? 'max-w-6xl' : 'max-w-3xl',
    )}>
      {children}
    </div>
  )
}

/** The one `h1` for the screen, and nothing else on a screen may be one.
 *
 *  `titleHidden` renders it `sr-only`, and the Board is its only caller: the nav
 *  already prints the word "Board" 40px above with `aria-current="page"`, so a
 *  visible one would say it twice on the landing view - but the panel's landing
 *  screen still cannot start its outline at h2. */
export function PageHeader({ title, titleHidden, meta, back, nav, children }: {
  title: string
  titleHidden?: boolean
  meta?: React.ReactNode
  back?: { to: string; label: string }
  nav?: React.ReactNode
  children?: React.ReactNode
}) {
  return (
    <header className="space-y-2">
      {/* THE ARROW IS WHAT MAKES IT A WAY BACK. This rendered as a bare
          underlined `#421`, which is the same drawing every other task link in
          the panel uses to go DEEPER - so the one control for getting out of a
          screen looked exactly like the ones for getting further into it. The
          chevron is aria-hidden: the link text already names where it goes, and
          a screen reader announcing a chevron beside it says the same thing
          twice in two vocabularies. */}
      {back && (
        <p className="text-meta">
          <Link
            to={back.to}
            className="inline-flex items-center gap-1 text-muted-foreground underline underline-offset-2 hover:text-foreground"
          >
            <ChevronLeft aria-hidden="true" className="size-3.5 shrink-0" />
            {back.label}
          </Link>
        </p>
      )}
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2">
        <h1 className={cn('text-title', titleHidden && 'sr-only')}>{title}</h1>
        {children}
      </div>
      {meta && (
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">{meta}</div>
      )}
      {nav && (
        <div className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-1 text-meta">
          {nav}
        </div>
      )}
    </header>
  )
}
