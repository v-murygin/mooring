import { useEffect, useRef } from 'react'
import { BrowserRouter, Route, Routes, useLocation, useMatch } from 'react-router-dom'

import { AppNav } from './components/AppNav'

import { Health } from './routes/Health'
import { Machines } from './routes/Machines'
import { NewSession } from './routes/NewSession'
import { Session } from './routes/Session'
import { Sessions } from './routes/Sessions'
import { Settings } from './routes/Settings'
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
function RoutedMain() {
  const { pathname } = useLocation()
  const main = useRef<HTMLElement>(null)
  const shown = useRef(pathname)
  useEffect(() => {
    if (shown.current === pathname) return
    shown.current = pathname
    main.current?.focus()
  }, [pathname])
  return (
    // Every path here needs its own entry in wm_panel/main.py: the SPA is served
    // by an enumeration, not a catch-all (tests/test_main.py compares the two).
    <main id="main" ref={main} tabIndex={-1} className="outline-none">
      <Routes>
        <Route path="/" element={<Sessions />} />
        <Route path="/sessions/:id" element={<Session />} />
        <Route path="/new" element={<NewSession />} />
        <Route path="/machines" element={<Machines />} />
        <Route path="/health" element={<Health />} />
        <Route path="/settings" element={<Settings />} />
      </Routes>
    </main>
  )
}

/** The frame around every screen: the skip link, the one Primary nav and the
 *  padding that keeps content out from under it.
 *
 *  A session and the new-session flow are DETAIL routes: under 768 they hide
 *  the tab bar and own the bottom edge themselves, so they get no bottom
 *  padding for it. The rail stays at every route, so `md:` always pads for it.
 *  The bottom padding is the bar's own height - 56px plus `pb-safe`'s
 *  `max(inset, 8px)` - so the last row of a list clears it exactly.
 *
 *  The skip link is the first thing in the body, ahead of the nav, so Tab from
 *  a page load reaches it first. `#main` is focusable (`tabIndex={-1}`), so
 *  following it moves focus as well as scroll. */
function Shell() {
  // Both hooks run on every render; `||` between the calls would skip one.
  const session = useMatch('/sessions/:id')
  const create = useMatch('/new')
  const detail = session !== null || create !== null
  return (
    <>
      <a
        href="#main"
        className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-[max(env(safe-area-inset-top),1rem)] focus:z-50 focus:rounded-md focus:bg-primary focus:px-4 focus:py-2.5 focus:text-body focus:font-medium focus:text-primary-foreground focus:shadow-float focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2 focus:ring-offset-background"
      >
        Skip to content
      </a>
      <AppNav detail={detail} />
      <div
        className={cn(
          'min-h-dvh md:pl-[calc(72px_+_env(safe-area-inset-left))]',
          !detail && 'max-md:pb-[calc(3.5rem_+_max(env(safe-area-inset-bottom),_8px))]',
        )}
      >
        <RoutedMain />
      </div>
    </>
  )
}

export default function App() {
  return (
    <BrowserRouter>
      <Shell />
    </BrowserRouter>
  )
}
