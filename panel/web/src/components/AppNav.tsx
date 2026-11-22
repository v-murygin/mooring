// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/TabBar.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/SidebarView.tsx (MIT)

import { CalendarClock, HeartPulse, MessagesSquare, Monitor, Settings, SquarePen, type LucideIcon } from 'lucide-react'
import { NavLink } from 'react-router-dom'

import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import { shortcutHint } from '@/lib/shortcuts'
import { cn } from '@/lib/utils'

/** The five destinations, in DOM order. `place` says where each one is drawn:
 *  Sessions only on a phone (from 768 the sidebar's brand row is home),
 *  Schedules and Health only from 768 (on a phone both are reached from
 *  Settings). One copy of each
 *  link either way, so the DOM - what a screen reader and Tab walk - never
 *  changes with the width. */
const DESTINATIONS: { to: string; label: string; icon: LucideIcon; end?: boolean; place?: string }[] = [
  // `end`: "/" is a prefix of every path.
  { to: '/', label: 'Sessions', icon: MessagesSquare, end: true, place: 'md:hidden' },
  { to: '/machines', label: 'Machines', icon: Monitor },
  { to: '/schedules', label: 'Schedules', icon: CalendarClock, place: 'max-md:hidden' },
  { to: '/health', label: 'Health', icon: HeartPulse, place: 'max-md:hidden' },
  { to: '/settings', label: 'Settings', icon: Settings },
]

const RING = 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background'

/** The ONE primary nav (spec 5.2), drawn by breakpoint.
 *
 *  Under 768 it is Happy's floating bottom bar: a glass capsule holding
 *  Sessions / Machines / Settings (icon over a caption label, the current one
 *  on a well pill), and to its right a separate round ink button for New
 *  session, whose name is `sr-only`. App renders it there.
 *
 *  From 768 it is the sidebar's footer, and the Sidebar renders it: Machines,
 *  Schedules, Health and Settings as icon buttons (label `sr-only`, a tooltip
 *  for the pointer) - 28px with no gap for a mouse, which needs no more, and
 *  44px under a coarse pointer - and New session as the ink "New session" pill
 *  on the right. The pill says its words only where the footer has room for
 *  them on one line, a container query per pointer, each measured: 15.5rem for
 *  a mouse (the words show from a 907px window, as they did with three icons),
 *  20rem for a finger (four 44px icons and the worded pill). The icons sit
 *  with no gap and a finger's footer pads 10px, so the four 44px targets and
 *  the round key still fit one row in the 250px sidebar of an 820px iPad. In
 *  a narrower sidebar the pill is a round ink key with the pen, named by the
 *  same `sr-only` words. The row may still wrap at the largest text sizes rather
 *  than overflow.
 *
 *  `detail` (a session, the new-session flow, a machine's detail) hides the
 *  bar under 768 - those screens own the bottom edge and carry a back chevron
 *  instead. App decides it from the route; `data-detail` is what the CSS keys
 *  on, and what a test can read where CSS does not run.
 *
 *  The New session key's tooltip names its shortcut, "New session (N)" (spec P7).
 *
 *  `NavLink` writes `aria-current="page"` itself. */
export function AppNav({ detail }: { detail: boolean }) {
  return (
    <TooltipProvider delayDuration={400}>
      <nav
        aria-label="Primary"
        data-detail={detail ? 'true' : 'false'}
        className={cn(
          'fixed inset-x-3 bottom-[max(env(safe-area-inset-bottom),12px)] z-40 flex items-center gap-3 pl-safe pr-safe',
          'max-md:data-[detail=true]:hidden',
          'md:static md:flex-wrap md:justify-between md:gap-2 md:border-t-hairline md:border-border md:px-3 coarse:md:px-2.5 md:pt-2.5 md:[container-type:inline-size]',
          'md:pb-[max(env(safe-area-inset-bottom),0.625rem)]',
        )}
      >
        <ul
          className={cn(
            'flex h-14 min-w-0 flex-1 items-center rounded-full border-hairline border-border bg-raised/80 px-1.5 shadow-float backdrop-blur-xl',
            'md:h-auto md:flex-none md:gap-0 md:rounded-none md:border-0 md:bg-transparent md:p-0 md:shadow-none md:backdrop-blur-none',
          )}
        >
          {DESTINATIONS.map(({ to, label, icon: Icon, end, place }) => (
            <li key={to} className={cn('flex min-w-0 flex-1 md:flex-none', place)}>
              <Tooltip>
                <TooltipTrigger asChild>
                  <NavLink
                    to={to}
                    end={end}
                    // A string, not NavLink's function form: the tooltip
                    // trigger's Slot merges `className` as text. The current
                    // link is keyed on the `aria-current` NavLink writes.
                    className={cn(
                      'flex h-11 w-full min-w-0 flex-col items-center justify-center gap-0.5 rounded-full text-caption text-muted-foreground hover:text-foreground active:opacity-70',
                      'md:size-7 md:rounded-md md:hover:bg-well coarse:md:size-11',
                      'aria-[current=page]:bg-well aria-[current=page]:text-foreground',
                      RING,
                    )}
                  >
                    <Icon aria-hidden="true" strokeWidth={1.75} className="size-5 shrink-0 md:size-4 coarse:md:size-5" />
                    <span className="max-w-full truncate px-1 md:sr-only">{label}</span>
                  </NavLink>
                </TooltipTrigger>
                <TooltipContent side="top" className="max-md:hidden">{label}</TooltipContent>
              </Tooltip>
            </li>
          ))}
        </ul>
        <Tooltip>
          <TooltipTrigger asChild>
            <NavLink
              to="/new"
              className={cn(
                'flex size-14 shrink-0 items-center justify-center gap-1.5 rounded-full bg-primary text-primary-foreground shadow-float hover:bg-primary/90 active:opacity-70',
                'md:h-9 md:w-auto md:px-2.5 md:shadow-none coarse:md:h-11 coarse:md:px-3.5 md:[@container(min-width:20rem)]:px-3 md:[@media(pointer:fine)]:[@container(min-width:15.5rem)]:px-3',
                'aria-[current=page]:outline aria-[current=page]:outline-2 aria-[current=page]:outline-offset-2 aria-[current=page]:outline-border-strong',
                RING,
              )}
            >
              <SquarePen aria-hidden="true" strokeWidth={1.75} className="size-5 md:size-4" />
              <span className="sr-only text-meta font-semibold md:[@container(min-width:20rem)]:not-sr-only md:[@media(pointer:fine)]:[@container(min-width:15.5rem)]:not-sr-only">New session</span>
            </NavLink>
          </TooltipTrigger>
          <TooltipContent side="top" className="max-md:hidden">{shortcutHint('new')}</TooltipContent>
        </Tooltip>
      </nav>
    </TooltipProvider>
  )
}
