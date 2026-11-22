import type * as React from 'react'
import { ChevronLeft } from 'lucide-react'
import { Link } from 'react-router-dom'

import { useShell } from '@/components/useShell'
import { cn } from '@/lib/utils'

/** TWO widths, by SHAPE rather than route: `narrow` (800px, Happy's content width and the
 *  chat's column, the default) for what is read, `wide` (max-w-6xl) for a grid compared
 *  across. The column is centred; the gutter grows with the width, and the top clears a
 *  standalone PWA's status bar. No vertical rhythm of its own (`gap-*` here is 0px), and
 *  ONCE per route, never inside a composed screen. `underBar`: an `AppBar` already clears
 *  the status bar. */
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

/** The one `h1` for the screen (Happy's header): a 52px bar on a phone with the title in
 *  the true centre, a 56px row from 768. `backPhoneOnly` hides the back link from 768;
 *  with the sidebar hidden the row leaves room for "Show sidebar". `titleHidden` renders it
 *  `sr-only` for a screen whose name is already printed beside it. */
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

/** The bar on top of a DETAIL screen in place of `PageHeader` (Happy's glass header): the
 *  way out under 768, where those routes have no bottom bar. At least 52px plus the
 *  status-bar inset; iOS 26.1 standalone may read the inset as 0, which leaves the bar under
 *  the status bar, never its text. The back chevron is named by an `sr-only` `back.label`. */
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
