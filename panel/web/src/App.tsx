import { useEffect, useRef } from 'react'
import { PanelLeft } from 'lucide-react'
import { BrowserRouter, Route, Routes, useLocation, useMatch } from 'react-router-dom'

import { AppNav } from './components/AppNav'
import { CommandPalette } from './components/CommandPalette'
import { ShellProvider } from './components/ShellContext'
import { useShell } from './components/useShell'
import { Sidebar } from './components/Sidebar'
import { Button } from './components/ui/button'

import { Health } from './routes/Health'
import { Machines } from './routes/Machines'
import { NewSession } from './routes/NewSession'
import { NewSchedule, SchedulePage, Schedules } from './routes/Schedules'
import { Session } from './routes/Session'
import { Sessions, WIDE } from './routes/Sessions'
import { Settings } from './routes/Settings'
import { useShortcuts } from '@/lib/shortcuts'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { cn } from '@/lib/utils'

/** The routed screen. A client-side route swap is not a page load, so on a
 *  route CHANGE `<main>` takes focus: a keyboard reader lands at the top of the
 *  new content and a screen reader hears its heading. The first render is
 *  skipped, because a page load already starts at the top of the document -
 *  and Tab from there must reach the skip link first, not land past the nav.
 *  `useLocation` only answers below the router, hence a separate component.
 *
 *  It compares paths rather than counting runs: StrictMode runs an effect
 *  twice on mount in development, and a "first run done" flag would let that
 *  second run focus `<main>` on a plain page load. */
function RoutedMain({ className }: { className?: string }) {
  const { pathname } = useLocation()
  const main = useRef<HTMLElement>(null)
  const shown = useRef(pathname)
  useEffect(() => {
    if (shown.current === pathname) return
    shown.current = pathname
    // From 768 `<main>` is its own scroller: a new screen starts at its top,
    // not at the old one's scroll offset.
    if (main.current) main.current.scrollTop = 0
    main.current?.focus()
  }, [pathname])
  return (
    // Every path here needs its own entry in wm_panel/main.py: the SPA is served
    // by an enumeration, not a catch-all (tests/test_main.py compares the two).
    <main id="main" ref={main} tabIndex={-1} className={cn('min-w-0 outline-none', className)}>
      <Routes>
        <Route path="/" element={<Sessions />} />
        <Route path="/sessions/:id" element={<Session />} />
        <Route path="/new" element={<NewSession />} />
        <Route path="/machines" element={<Machines />} />
        <Route path="/schedules" element={<Schedules />} />
        <Route path="/schedules/new" element={<NewSchedule />} />
        <Route path="/schedules/:id" element={<SchedulePage />} />
        <Route path="/health" element={<Health />} />
        <Route path="/settings" element={<Settings />} />
      </Routes>
    </main>
  )
}

/** The frame around every screen (spec 4): the skip link, the one Primary
 *  nav, and the column layout.
 *
 *  Under 768, one stack: the screen, and Happy's floating bottom bar (the
 *  Primary nav) over it. A session, the new-session flow, a machine's detail
 *  (`/machines?machine=<id>`) and a schedule or its form (`/schedules/<id>`,
 *  `/schedules/new`) are DETAIL routes: they hide the bar and
 *  own the bottom edge themselves, so they get no bottom padding for it. Root
 *  screens are padded by the bar's height plus its gap and inset, so the last
 *  row of a list clears it.
 *
 *  From 768, a grid: the sidebar (`clamp(250px, 30vw, 360px)`, the list and
 *  the Primary nav as its footer) and the main panel, each scrolling on its
 *  own. The sidebar is mounted only from 768, so below that the list exists
 *  once, on `/` - and its poll runs on every route from 768 (spec 7 delta 1).
 *  "Hide sidebar" takes the column away and the main panel takes the width;
 *  "Show sidebar" floats at the main panel's top-left until it is pressed.
 *  Focus moves from one toggle to the other, so it is never dropped on the
 *  body.
 *
 *  The skip link is the first thing in the body, ahead of the nav, so Tab from
 *  a page load reaches it first. `#main` is focusable (`tabIndex={-1}`), so
 *  following it moves focus as well as scroll.
 *
 *  The command palette (Cmd+K) and the keyboard shortcuts belong to the
 *  shell: one of each for every screen, below the router they navigate. */
function Shell() {
  // Every hook runs on every render; `||` between the calls would skip one.
  const session = useMatch('/sessions/:id')
  const create = useMatch('/new')
  const machines = useMatch('/machines')
  // `/schedules/new` matches this too: both are details.
  const schedule = useMatch('/schedules/:id')
  const { search } = useLocation()
  const machine = machines !== null && new URLSearchParams(search).has('machine')
  const detail = session !== null || create !== null || machine || schedule !== null
  const wide = useMediaQuery(WIDE)
  const { sidebarOpen, setSidebarOpen } = useShell()
  useShortcuts()

  const hide = useRef<HTMLButtonElement>(null)
  const show = useRef<HTMLButtonElement>(null)
  const was = useRef(sidebarOpen)
  useEffect(() => {
    if (was.current === sidebarOpen) return
    was.current = sidebarOpen
    ;(sidebarOpen ? hide : show).current?.focus()
  }, [sidebarOpen])

  return (
    <>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-[max(env(safe-area-inset-top),1rem)] focus:z-50 focus:rounded-md focus:bg-primary focus:px-4 focus:py-2.5 focus:text-body focus:font-medium focus:text-primary-foreground focus:shadow-float focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2 focus:ring-offset-background"
      >
        Skip to content
      </a>
      {!wide && <AppNav detail={detail} />}
      <div
        className={cn(
          wide
            ? cn('grid h-dvh', sidebarOpen ? 'grid-cols-[clamp(250px,30vw,360px)_minmax(0,1fr)]' : 'grid-cols-[minmax(0,1fr)]')
            : 'min-h-dvh',
          !wide && !detail && 'pb-[calc(3.5rem_+_max(env(safe-area-inset-bottom),_12px)_+_0.75rem)]',
        )}
      >
        {wide && <Sidebar toggleRef={hide} />}
        {wide && !sidebarOpen && (
          <Button
            ref={show}
            variant="ghost"
            size="icon-sm"
            aria-label="Show sidebar"
            onClick={() => setSidebarOpen(true)}
            className="fixed left-[max(env(safe-area-inset-left),0.75rem)] top-[calc(max(env(safe-area-inset-top),0px)_+_0.625rem)] z-40 border-hairline border-border bg-raised/80 text-muted-foreground shadow-float backdrop-blur-xl hover:text-foreground"
          >
            <PanelLeft aria-hidden="true" strokeWidth={1.75} />
          </Button>
        )}
        <RoutedMain className={wide ? 'min-h-0 overflow-y-auto overscroll-contain' : undefined} />
      </div>
      <CommandPalette />
    </>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <ShellProvider>
        <Shell />
      </ShellProvider>
    </BrowserRouter>
  )
}
