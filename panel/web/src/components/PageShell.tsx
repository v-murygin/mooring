import type * as React from 'react'
import { ChevronLeft } from 'lucide-react'
import { Link } from 'react-router-dom'

import { useShell } from '@/components/ShellContext'
import { cn } from '@/lib/utils'

/** TWO widths, and the reason there are two rather than one.
 *
 *  One width for every route keeps the frame still between screens, and that
 *  is right about the annoyance and wrong about the cure: a grid whose whole
 *  job is being scanned across is unusable at a reading measure.
 *
 *  So the rule is by SHAPE, not by route: content that is read runs narrow,
 *  content that is scanned across runs wide. Two values, no third, and the
 *  choice is made once here rather than as a `max-w` typed at each call site,
 *  which is the drift this component was written to stop.
 *
 *    narrow  800px      grouped lists, forms, reading - Happy's one content
 *                       width (`layout.maxWidth`), the same column the chat
 *                       and its dock use. The default.
 *    wide    max-w-6xl  a grid compared across, such as one column per
 *                       machine, which needs the room to be a comparison.
 *
 *  The column is CENTRED in the main panel (Happy): from 768 the sidebar is
 *  the nav, so there is no rail for the content to stay beside. The gutter
 *  grows with the width (16 / 24 / 32px). The top clears the status bar in a
 *  standalone PWA (`black-translucent` draws the page under it); the header's
 *  own 52 / 56px row is the rest of the gap.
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
      'mx-auto w-full px-4 pb-6 md:px-6 md:pb-8 xl:px-8',
      underBar ? 'pt-4 md:pt-6' : 'pt-safe',
      width === 'wide' ? 'max-w-6xl' : 'max-w-[800px]',
    )}>
      {children}
    </div>
  )
}

const BACK_LINK = 'inline-flex min-h-10 shrink-0 items-center gap-0.5 rounded-md pr-2 text-body text-muted-foreground hover:text-foreground active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring coarse:min-h-11'

/** The one `h1` for the screen, and nothing else on a screen may be one.
 *
 *  Happy's header. On a phone a 52px bar: the back link on the left, the
 *  title centred at `lead`, `actions` on the right - the two sides are equal
 *  columns, so the title sits in the true centre whatever is beside it. From
 *  768 a 56px row: the title at the left at `title`, the actions after it on
 *  the right. `children` stay beside the title itself; `meta` and `nav` are
 *  rows under it.
 *
 *  `backPhoneOnly` hides the back link from 768, where the sidebar is the way
 *  back. When the sidebar is hidden, the row leaves room on its left for the
 *  shell's floating "Show sidebar" button.
 *
 *  `titleHidden` renders it `sr-only`, for a screen whose name is already
 *  printed beside it with `aria-current="page"`: a visible one would say it
 *  twice - but that screen still cannot start its outline at h2. */
export function PageHeader({ title, titleHidden, meta, back, backPhoneOnly, nav, actions, children }: {
  title: string
  titleHidden?: boolean
  meta?: React.ReactNode
  back?: { to: string; label: string }
  backPhoneOnly?: boolean
  nav?: React.ReactNode
  actions?: React.ReactNode
  children?: React.ReactNode
}) {
  const { sidebarOpen } = useShell()
  const bare = titleHidden && !back && !actions && !children
  return (
    <header className="flex flex-col gap-2">
      <div
        className={cn(
          'grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,auto)_minmax(0,1fr)] items-center gap-2',
          'md:flex md:gap-3',
          !bare && 'min-h-[52px] md:min-h-14',
          !sidebarOpen && 'md:pl-12',
        )}
      >
        <div className="flex min-w-0 items-center md:contents">
          {/* THE ARROW IS WHAT MAKES IT A WAY BACK: a bare word would draw the
              one control for getting out of a screen like the links that go
              further in. The chevron is aria-hidden - the link text already
              names where it goes. */}
          {back && (
            <Link to={back.to} className={cn(BACK_LINK, '-ml-1.5', backPhoneOnly && 'md:hidden')}>
              <ChevronLeft aria-hidden="true" strokeWidth={1.75} className="size-6 shrink-0" />
              <span className="truncate">{back.label}</span>
            </Link>
          )}
        </div>
        <div className="flex min-w-0 items-center justify-center gap-x-3 gap-y-2 md:flex-1 md:flex-wrap md:justify-start">
          <h1 className={cn('truncate text-center text-lead md:text-left md:text-title', titleHidden && 'sr-only')}>
            {title}
          </h1>
          {children}
        </div>
        <div className="flex min-w-0 items-center justify-end gap-2 md:shrink-0">
          {actions}
        </div>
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

/** The bar on top of a DETAIL screen (the new-session flow, a machine), in
 *  place of `PageHeader`: under 768 those routes have no bottom bar, so the way
 *  out is this back chevron.
 *
 *  Happy's glass header: sticky, the ground at 80% under a blur, a hairline
 *  under it. 52px at least, plus the status-bar inset above it. iOS 26.1
 *  standalone can read that inset as 0, which then degrades to "bar under the
 *  status bar", never to text under it, because the 52px is the bar's own.
 *  Sticky at the top of a scrolling page, inert as the first row of a
 *  fixed-height frame.
 *
 *  The back link is the chevron alone on screen; its name is `back.label`, in
 *  an `sr-only` span. `backPhoneOnly` hides it from 768, where the sidebar is
 *  the way back. The title is the screen's one h1; `subtitle` is the line
 *  under it (a chip, a machine, an id) and `actions` the buttons at the right.
 *  With the sidebar hidden, the bar leaves room for the "Show sidebar" button. */
export function AppBar({ back, backPhoneOnly, title, subtitle, actions }: {
  back?: { to: string; label: string }
  backPhoneOnly?: boolean
  title: string
  subtitle?: React.ReactNode
  actions?: React.ReactNode
}) {
  const { sidebarOpen } = useShell()
  return (
    <header className="sticky top-0 z-30 border-b-hairline border-border bg-ground/80 pt-safe backdrop-blur-xl">
      <div className={cn('flex min-h-[52px] items-center gap-1 pl-safe pr-safe', !sidebarOpen && 'md:pl-12')}>
        <div className={cn('flex min-w-0 flex-1 items-center gap-1', back ? 'pl-1' : 'pl-4 md:pl-6', back && backPhoneOnly && 'md:pl-6')}>
          {back && (
            <Link
              to={back.to}
              className={cn(
                'inline-flex size-10 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-well hover:text-foreground active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring coarse:size-11',
                backPhoneOnly && 'md:hidden',
              )}
            >
              <ChevronLeft aria-hidden="true" strokeWidth={1.75} className="size-6" />
              <span className="sr-only">{back.label}</span>
            </Link>
          )}
          <div className="flex min-w-0 flex-1 flex-col py-1.5">
            <h1 className="truncate text-lead">{title}</h1>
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
