import { HeartPulse, MessagesSquare, Plus, Server, Settings2, type LucideIcon } from 'lucide-react'
import { NavLink } from 'react-router-dom'

import { Brand } from '@/components/Brand'
import { cn } from '@/lib/utils'

/** The four destinations, in DOM order. `place` is where each sits visually:
 *  under 768 New session takes the middle slot (order 3) between Machines and
 *  Health; from 768 it moves to the top of the rail and Settings drops to the
 *  bottom. CSS `order`, so the DOM - what a screen reader and Tab walk - keeps
 *  one copy of each link, New session last. */
const DESTINATIONS: { to: string; label: string; icon: LucideIcon; end?: boolean; place: string }[] = [
  // `end`: "/" is a prefix of every path.
  { to: '/', label: 'Sessions', icon: MessagesSquare, end: true, place: 'order-1' },
  { to: '/machines', label: 'Machines', icon: Server, place: 'order-2' },
  { to: '/health', label: 'Health', icon: HeartPulse, place: 'order-4' },
  { to: '/settings', label: 'Settings', icon: Settings2, place: 'order-5 md:mt-auto' },
]

const RING = 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring'

/** The ONE primary nav, restyled by breakpoint (DESIGN.md 6).
 *
 *  Under 768 it is a bottom tab bar: five equal slots, icon over a caption
 *  label, the active one in the foreground with a pill above its icon. From 768
 *  it is a 72px rail on the left: the mark, New session, the destinations as
 *  tiles, Settings pinned to the bottom, the active tile on a well.
 *
 *  `detail` (a session, the new-session flow) hides the tab bar under 768 -
 *  those screens own the bottom edge and carry a back chevron instead. The rail
 *  stays. App decides `detail` from the route; `data-detail` is what the CSS
 *  keys on, and what a test can read where CSS does not run.
 *
 *  `NavLink` writes `aria-current="page"` itself. */
export function AppNav({ detail }: { detail: boolean }) {
  return (
    <nav
      aria-label="Primary"
      data-detail={detail ? 'true' : 'false'}
      className={cn(
        'fixed inset-x-0 bottom-0 z-40 border-t border-border bg-raised/90 pb-safe pl-safe pr-safe shadow-float backdrop-blur-xl',
        'max-md:data-[detail=true]:hidden',
        'md:right-auto md:top-0 md:box-content md:flex md:w-[72px] md:flex-col md:items-center md:gap-4',
        'md:border-r md:border-t-0 md:bg-background md:pr-0 md:shadow-none md:backdrop-blur-none',
        'md:pt-[max(env(safe-area-inset-top),0.75rem)] md:pb-[max(env(safe-area-inset-bottom),0.75rem)]',
      )}
    >
      <Brand className="hidden md:flex" />
      <ul className="grid h-14 grid-cols-5 md:flex md:h-auto md:w-full md:flex-1 md:flex-col md:items-center md:gap-1">
        {DESTINATIONS.map(({ to, label, icon: Icon, end, place }) => (
          <li key={to} className={cn('flex', place)}>
            <NavLink
              to={to}
              end={end}
              className={({ isActive }) => cn(
                'flex w-full flex-col items-center justify-center gap-1 rounded-md text-caption',
                'md:min-h-14 md:w-16 md:rounded-lg md:py-1.5',
                RING,
                'focus-visible:ring-inset',
                isActive ? 'text-foreground md:bg-well' : 'text-muted-foreground hover:text-foreground',
              )}
            >
              {({ isActive }) => (
                <>
                  <span
                    aria-hidden="true"
                    className={cn('h-[3px] w-5 rounded-full md:hidden', isActive ? 'bg-foreground' : 'bg-transparent')}
                  />
                  <Icon aria-hidden="true" strokeWidth={1.75} className="size-5 shrink-0" />
                  <span className="max-w-full truncate px-0.5">{label}</span>
                </>
              )}
            </NavLink>
          </li>
        ))}
        <li className="order-3 flex items-center justify-center md:order-first md:mb-2">
          <NavLink
            to="/new"
            className={cn(
              'flex size-11 items-center justify-center rounded-full bg-primary text-primary-foreground hover:bg-primary/90',
              'aria-[current=page]:outline aria-[current=page]:outline-2 aria-[current=page]:outline-offset-2 aria-[current=page]:outline-border-strong',
              RING,
              'focus-visible:ring-offset-2 focus-visible:ring-offset-background',
            )}
          >
            <Plus aria-hidden="true" strokeWidth={1.75} className="size-5" />
            <span className="sr-only">New session</span>
          </NavLink>
        </li>
      </ul>
    </nav>
  )
}
