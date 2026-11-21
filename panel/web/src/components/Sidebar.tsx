// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/SidebarView.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/SidebarNavigator.tsx (MIT)

import type * as React from 'react'
import { PanelLeft } from 'lucide-react'
import { Link, useMatch } from 'react-router-dom'

import { AppNav } from '@/components/AppNav'
import { Brand } from '@/components/Brand'
import { useShell } from '@/components/useShell'
import { Button } from '@/components/ui/button'
import { SessionsPane } from '@/routes/Sessions'
import { cn } from '@/lib/utils'

/** The sidebar, from 768 (spec 5.1): the brand row, the sessions list and the
 *  Primary nav as its footer. It never navigates by itself - every row and
 *  every footer button opens in the main panel.
 *
 *  It stays mounted while hidden (`hidden`, so neither eye nor reader meets
 *  it), so the list keeps its switcher, search and filters across a hide and a
 *  show. The App mounts it only from 768, so below that the list exists once,
 *  on `/`.
 *
 *  `toggleRef` is the "Hide sidebar" button, so the shell can put focus back
 *  on it when "Show sidebar" brings the column back. */
export function Sidebar({ toggleRef }: { toggleRef?: React.Ref<HTMLButtonElement> }) {
  const { sidebarOpen, setSidebarOpen } = useShell()
  const session = useMatch('/sessions/:id')
  const home = useMatch('/')
  const currentId = session ? Number(session.params.id) : undefined
  return (
    <aside
      aria-label="Sidebar"
      hidden={!sidebarOpen}
      className={cn(
        'h-dvh min-h-0 min-w-0 flex-col border-r-hairline border-border bg-sidebar pl-safe',
        sidebarOpen ? 'flex' : 'hidden',
      )}
    >
      <div className="flex h-14 shrink-0 items-center justify-between gap-2 px-3 pt-safe">
        <Link
          to="/"
          aria-label="Sessions home"
          className="-ml-1 flex min-h-9 items-center rounded-md px-1 active:opacity-70 coarse:min-h-11 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          <Brand />
        </Link>
        <Button
          ref={toggleRef}
          variant="ghost"
          size="icon-sm"
          aria-label="Hide sidebar"
          onClick={() => setSidebarOpen(false)}
          className="text-muted-foreground hover:text-foreground"
        >
          <PanelLeft aria-hidden="true" strokeWidth={1.75} />
        </Button>
      </div>
      <SessionsPane
        variant="sidebar"
        heading={home ? 'h1' : 'h2'}
        currentId={currentId}
        className="flex-1"
      />
      <AppNav detail={false} />
    </aside>
  )
}
