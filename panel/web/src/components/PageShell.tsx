import type * as React from 'react'
import { ChevronLeft } from 'lucide-react'
import { Link } from 'react-router-dom'

import { cn } from '@/lib/utils'

/** TWO widths, and the reason there are two rather than one.
 *
 *  One width for every route keeps the frame still between screens, and that
 *  is right about the annoyance and wrong about the cure: `max-w-3xl` is 768px,
 *  and a grid whose whole job is being scanned across is unusable at 768px.
 *
 *  So the rule is by SHAPE, not by route: content that is read runs narrow,
 *  content that is scanned across runs wide. Two values, no third, and the
 *  choice is made once here rather than as a `max-w` typed at each call site,
 *  which is the drift this component was written to stop.
 *
 *    narrow  max-w-3xl   prose, forms, a session's detail - a measure that
 *                        stays readable. The default.
 *    wide    max-w-6xl   a grid compared across, such as one column per
 *                        machine, which needs the room to be a comparison.
 *
 *  It owns no vertical rhythm either - it is a block container and its children
 *  are spaced by the screen with `space-y-6` (`space-y-8` on a screen that
 *  composes other screens). `gap-*` on it silently produces 0px.
 *
 *  Emitted exactly ONCE per route, and never by a screen composed inside
 *  another one: a shell in both places nests the padding inside itself for a
 *  visibly narrower, double-padded body. */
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
 *  `titleHidden` renders it `sr-only`, for a screen whose name the nav already
 *  prints 40px above with `aria-current="page"`: a visible one would say it
 *  twice - but that screen still cannot start its outline at h2. */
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
      {/* THE ARROW IS WHAT MAKES IT A WAY BACK. A bare underlined `#421` is
          the same drawing every link to a session uses to go DEEPER - so the
          one control for getting out of a screen would look exactly like the
          ones for getting further into it. The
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
