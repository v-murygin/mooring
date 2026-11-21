import type * as React from 'react'
import { ChevronLeft } from 'lucide-react'
import { Link } from 'react-router-dom'

import { cn } from '@/lib/utils'

/** TWO widths, and the reason there are two rather than one.
 *
 *  One width for every route keeps the frame still between screens, and that
 *  is right about the annoyance and wrong about the cure: `max-w-2xl` is 672px,
 *  and a grid whose whole job is being scanned across is unusable at 672px.
 *
 *  So the rule is by SHAPE, not by route: content that is read runs narrow,
 *  content that is scanned across runs wide. Two values, no third, and the
 *  choice is made once here rather than as a `max-w` typed at each call site,
 *  which is the drift this component was written to stop.
 *
 *    narrow  max-w-2xl   prose, forms, reading - a measure that stays
 *                        readable. The default.
 *    wide    max-w-6xl   a grid compared across, such as one column per
 *                        machine, which needs the room to be a comparison.
 *
 *  The frame sits LEFT inside the space beside the rail, not centred: on a wide
 *  screen a centred column floats away from the nav it belongs to. The gutter
 *  grows with the width (16 / 24 / 32px), and the top keeps clear of the
 *  status bar in a standalone PWA (`black-translucent` draws the page under it).
 *
 *  It owns no vertical rhythm either - it is a block container and its children
 *  are spaced by the screen with `space-y-6` (`space-y-8` on a screen that
 *  composes other screens). `gap-*` on it silently produces 0px.
 *
 *  Emitted exactly ONCE per route, and never by a screen composed inside
 *  another one: a shell in both places nests the padding inside itself for a
 *  visibly narrower, double-padded body.
 *
 *  `underBar`: the screen starts with an `AppBar`, which already clears the
 *  status bar, so the body's top is a plain gap rather than the inset again. */
export function PageShell({ width = 'narrow', underBar = false, children }: {
  width?: 'narrow' | 'wide'
  underBar?: boolean
  children: React.ReactNode
}) {
  return (
    <div className={cn(
      'w-full px-4 pb-6 md:px-6 md:pb-8 xl:px-8',
      underBar ? 'pt-4 md:pt-6' : 'pt-[max(env(safe-area-inset-top),1rem)] md:pt-[max(env(safe-area-inset-top),1.5rem)]',
      width === 'wide' ? 'max-w-6xl' : 'max-w-2xl',
    )}>
      {children}
    </div>
  )
}

/** The one `h1` for the screen, and nothing else on a screen may be one.
 *
 *  A root screen's large title: `display` on a phone (the iOS large-title
 *  idiom), `title` from 768, where the rail already says where you are.
 *  `actions` sit on the right of the title row (an Add button, say);
 *  `children` stay beside the title itself.
 *
 *  `titleHidden` renders it `sr-only`, for a screen whose name is already
 *  printed beside it with `aria-current="page"`: a visible one would say it
 *  twice - but that screen still cannot start its outline at h2. */
export function PageHeader({ title, titleHidden, meta, back, nav, actions, children }: {
  title: string
  titleHidden?: boolean
  meta?: React.ReactNode
  back?: { to: string; label: string }
  nav?: React.ReactNode
  actions?: React.ReactNode
  children?: React.ReactNode
}) {
  return (
    <header className="flex flex-col gap-2">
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
            className="inline-flex items-center gap-1 rounded-sm text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <ChevronLeft aria-hidden="true" className="size-4 shrink-0" />
            {back.label}
          </Link>
        </p>
      )}
      <div className="flex min-w-0 items-start gap-3">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-x-3 gap-y-2">
          <h1 className={cn('text-balance text-display md:text-title', titleHidden && 'sr-only')}>{title}</h1>
          {children}
        </div>
        {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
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

/** The bar on top of a DETAIL screen (a session, the new-session flow), in
 *  place of `PageHeader`: those routes have no tab bar under 768, so the way
 *  out is this back chevron.
 *
 *  52px at least, plus the status-bar inset above it. iOS 26.1 standalone can
 *  read that inset as 0, which then degrades to "bar under the status bar",
 *  never to text under it, because the 52px is the bar's own.
 *
 *  It sits on the ground (the theme-color is `--ground`), sticky at the top of
 *  a scrolling page and inert as the first row of a fixed-height frame. The
 *  back link is the chevron alone on screen; its name is `back.label`, in an
 *  `sr-only` span, so it reads exactly as PageHeader's back link does. The
 *  title is the screen's one h1; `subtitle` is the line under it (a chip, a
 *  machine, an id) and `actions` the buttons at the right. */
export function AppBar({ back, title, subtitle, actions }: {
  back?: { to: string; label: string }
  title: string
  subtitle?: React.ReactNode
  actions?: React.ReactNode
}) {
  return (
    <header className="sticky top-0 z-30 border-b border-border bg-background/90 pt-safe backdrop-blur-xl">
      <div className="flex min-h-[52px] items-center gap-1 pl-safe pr-safe">
        <div className={cn('flex min-w-0 flex-1 items-center gap-1', back ? 'pl-1' : 'pl-4 md:pl-6')}>
          {back && (
            <Link
              to={back.to}
              className="inline-flex size-10 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-well hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring coarse:size-11"
            >
              <ChevronLeft aria-hidden="true" strokeWidth={1.75} className="size-6" />
              <span className="sr-only">{back.label}</span>
            </Link>
          )}
          <div className="flex min-w-0 flex-1 flex-col py-1.5">
            <h1 className="truncate text-lead md:text-title">{title}</h1>
            {subtitle && (
              <div className="flex min-w-0 items-center gap-2 text-meta text-muted-foreground">{subtitle}</div>
            )}
          </div>
        </div>
        {actions && <div className="flex shrink-0 items-center gap-2 pr-4 md:pr-6">{actions}</div>}
      </div>
    </header>
  )
}
