import { Component, lazy, Suspense, useEffect, useRef, type ReactNode } from 'react'
import { PanelLeft } from 'lucide-react'
import { BrowserRouter, Route, Routes, useLocation, useMatch } from 'react-router-dom'

import { AppNav } from './components/AppNav'
import { Loading } from './components/Loading'
import { Notice } from './components/Notice'
import { ShellProvider } from './components/ShellContext'
import { useShell } from './components/useShell'
import { Sidebar } from './components/Sidebar'
import { Button } from './components/ui/button'

import { Health } from './routes/Health'
import { Machines } from './routes/Machines'
import { NewSession } from './routes/NewSession'
import { Session } from './routes/Session'
import { Sessions, WIDE } from './routes/Sessions'
import { Settings } from './routes/Settings'
import { useShortcuts } from '@/lib/shortcuts'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { cn } from '@/lib/utils'

// The palette and the schedule screens are the only users of `cmdk`: each loads as its own
// chunk, so the main one leaves it out. The palette's open state lives in `lib/shortcuts`,
// so a Cmd+K pressed before its chunk arrives opens it once it has.
const CommandPalette = lazy(() => import('./components/CommandPalette').then((m) => ({ default: m.CommandPalette })))
const schedules = () => import('./routes/Schedules')
const Schedules = lazy(() => schedules().then((m) => ({ default: m.Schedules })))
const NewSchedule = lazy(() => schedules().then((m) => ({ default: m.NewSchedule })))
const SchedulePage = lazy(() => schedules().then((m) => ({ default: m.SchedulePage })))
// The machine shell is the only user of `@xterm/xterm`: its chunk is the only one with it.
const MachineShellPage = lazy(() => import('./routes/Shell').then((m) => ({ default: m.Shell })))

/** Renders `fallback` in place of children that threw. A chunk fails to load when the tab
 *  predates a deploy (the old hashed file is gone) or the Access session expired; React keeps
 *  a lazy component's rejection, so only a reload tries the chunk again. */
class Boundary extends Component<{ fallback: ReactNode; children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  render() {
    return this.state.failed ? this.props.fallback : this.props.children
  }
}

/** A screen in a chunk of its own, while that chunk loads, or a notice if it cannot. */
function Later({ children }: { children: ReactNode }) {
  return (
    <Boundary
      fallback={
        <div className="flex flex-col items-start gap-3 p-6">
          <Notice>Could not load this screen.</Notice>
          <Button variant="outline" onClick={() => window.location.reload()}>Reload</Button>
        </div>
      }
    >
      <Suspense fallback={<Loading />}>{children}</Suspense>
    </Boundary>
  )
}

/** The routed screen. On a route CHANGE `<main>` takes focus, so a keyboard or screen reader
 *  lands on the new content; the first render is skipped, so Tab still reaches the skip link.
 *  Paths are compared, not runs, because StrictMode runs an effect twice on mount. */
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
        <Route path="/machines/:id/shell" element={<Later><MachineShellPage /></Later>} />
        <Route path="/schedules" element={<Later><Schedules /></Later>} />
        <Route path="/schedules/new" element={<Later><NewSchedule /></Later>} />
        <Route path="/schedules/:id" element={<Later><SchedulePage /></Later>} />
        <Route path="/health" element={<Health />} />
        <Route path="/settings" element={<Settings />} />
      </Routes>
    </main>
  )
}

/** The frame around every screen: the skip link, the one Primary nav, and the columns.
 *  Under 768 one stack under Happy's floating bar; DETAIL routes (a session, new session,
 *  a machine's detail or its shell, a schedule or its form) hide the bar and get no padding for it.
 *  From 768 a grid of the sidebar (mounted only there) and the main panel, each scrolling
 *  on its own; the sidebar toggles move focus between them. `#main` is focusable, so the
 *  skip link moves focus. The palette and shortcuts live once, below the router. */
function Shell() {
  // Every hook runs on every render; `||` between the calls would skip one.
  const session = useMatch('/sessions/:id')
  const create = useMatch('/new')
  const machines = useMatch('/machines')
  const machineShell = useMatch('/machines/:id/shell')
  // `/schedules/new` matches this too: both are details.
  const schedule = useMatch('/schedules/:id')
  const { search } = useLocation()
  const machine = machines !== null && new URLSearchParams(search).has('machine')
  const detail = session !== null || create !== null || machine || machineShell !== null || schedule !== null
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
      {/* A palette that cannot load is left out; the screen stays. */}
      <Boundary fallback={null}>
        <Suspense fallback={null}>
          <CommandPalette />
        </Suspense>
      </Boundary>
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
