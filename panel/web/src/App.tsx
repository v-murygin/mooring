import { useEffect, useRef } from 'react'
import { BrowserRouter, NavLink, Route, Routes, useLocation } from 'react-router-dom'

import { Health } from './routes/Health'
import { Machines } from './routes/Machines'
import { NewSession } from './routes/NewSession'
import { Session } from './routes/Session'
import { Sessions } from './routes/Sessions'
import { Settings } from './routes/Settings'
import { cn } from '@/lib/utils'

/** The active link is `--foreground`, the others `--muted-foreground`.
 *  `NavLink` writes `aria-current="page"` itself. */
function navTone({ isActive }: { isActive: boolean }): string {
  return isActive ? 'text-foreground' : 'text-muted-foreground'
}

/** The routed screen. A client-side route swap is not a page load, so on a
 *  route CHANGE `<main>` takes focus: a keyboard reader lands at the top of the
 *  new content and a screen reader hears its heading. The first render is
 *  skipped, because a page load already starts at the top of the document.
 *  `useLocation` only answers below the router, hence a separate component. */
function RoutedMain() {
  const { pathname } = useLocation()
  const main = useRef<HTMLElement>(null)
  const arrived = useRef(false)
  useEffect(() => {
    if (!arrived.current) {
      arrived.current = true
      return
    }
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

export default function App() {
  return (
    <BrowserRouter>
      <div className="border-b border-border">
        <nav className="flex w-full flex-wrap items-center gap-x-4 gap-y-1 px-4 py-2 text-body">
          {/* `end`: "/" is a prefix of every path. */}
          <NavLink to="/" end className={navTone}>Sessions</NavLink>
          <NavLink to="/machines" className={navTone}>Machines</NavLink>
          <NavLink to="/health" className={navTone}>Health</NavLink>
          <NavLink to="/settings" className={navTone}>Settings</NavLink>
          <NavLink to="/new" className={(state) => cn('ml-auto', navTone(state))}>
            New session
          </NavLink>
        </nav>
      </div>
      <RoutedMain />
    </BrowserRouter>
  )
}
