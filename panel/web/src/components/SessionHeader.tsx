// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/ChatHeaderView.tsx (MIT)

import { useId } from 'react'
import type * as React from 'react'
import { ChevronLeft, Info } from 'lucide-react'
import { Link } from 'react-router-dom'

import type { SessionDetail, SessionRow } from '@/api/sessions'
import { useShell } from '@/components/useShell'
import { StatusChip } from '@/components/StatusChip'
import { Button } from '@/components/ui/button'
import { cn, folderLeaf } from '@/lib/utils'

/** A session's name: its title, or its tmux name when it has none. */
export function sessionTitle(row: Pick<SessionRow, 'id' | 'title'>): string {
  return row.title || `cs-${row.id}`
}

/** `meta.label` when the session set one (`wm meta`), else the folder's name. */
export function projectName(row: Pick<SessionRow, 'meta' | 'cwd'>): string {
  const label = row.meta?.label
  if (typeof label === 'string' && label.trim()) return label
  return folderLeaf(row.cwd)
}

export function modelEffort(row: Pick<SessionRow, 'model' | 'effort'>): string {
  return `${row.model ?? '-'} / ${row.effort ?? '-'}`
}

/** A native select drawn with `ui/select`'s trigger classes. Native, because a
 *  short known list needs no portal, and because Radix Select does not answer
 *  `fireEvent.change` (DESIGN.md 7.2). 16px text, or iOS zooms on focus. */
export function NativeSelect({ className, ...props }: React.ComponentProps<'select'>) {
  return (
    <select
      className={cn(
        'flex h-10 w-full items-center rounded-md border border-input bg-transparent px-3 py-2 text-base focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:cursor-not-allowed disabled:opacity-50 coarse:h-11',
        className,
      )}
      {...props}
    />
  )
}

/** The top of the Session screen (spec 6.2, Happy's chat header): the back
 *  chevron below 768 (the sidebar is home from there), the title as a control
 *  that opens Session info, the status line (state, machine, cs-id, and
 *  "Archived" for an archived session, spec P9 - it may be opened by URL), the
 *  Chat / Terminal tabs and the info button.
 *
 *  The header is its own small grid, so the tabs are ONE element moved by area:
 *  a row under the title below 768, between the title and the info button from
 *  768. The title button's hit area covers the status line too (a stretched
 *  `::after`), while its name stays the title alone - the `h1` holds the
 *  button, not the other way round, so the heading is still a heading.
 *
 *  When the shell's sidebar is hidden, its "Show sidebar" button floats at the
 *  main panel's top-left, so the header keeps that corner clear from 768.
 *
 *  `oneTab`: an ended or external session has Chat alone, and a one-tab pill
 *  is a switch with nothing to switch to, so it is not drawn (spec 6.2). It
 *  stays in the page for a reader - the panel is still a tab panel - and shows
 *  itself only while it holds keyboard focus, as the skip link does. */
export function SessionHeader({ detail, infoOpen, onOpenInfo, onToggleInfo, infoRef, tabs, oneTab = false }: {
  detail: SessionDetail
  infoOpen: boolean
  onOpenInfo: () => void
  onToggleInfo: () => void
  infoRef?: React.Ref<HTMLButtonElement>
  tabs?: React.ReactNode
  oneTab?: boolean
}) {
  const s = detail.session
  const { sidebarOpen } = useShell()
  const hint = useId()

  return (
    <header
      data-sidebar-open={sidebarOpen}
      className={cn(
        'grid min-w-0 items-center gap-x-1 border-b-hairline border-border bg-ground/80 px-2 pt-safe backdrop-blur-xl [grid-area:head] md:px-4',
        "grid-cols-[auto_minmax(0,1fr)_auto] [grid-template-areas:'back_title_info'_'tabs_tabs_tabs']",
        "md:grid-cols-[minmax(0,1fr)_auto_auto] md:gap-x-3 md:[grid-template-areas:'title_tabs_info']",
        !sidebarOpen && 'md:pl-16',
      )}
    >
      <Link
        to="/"
        className="inline-flex size-10 items-center justify-center rounded-full text-foreground [grid-area:back] hover:bg-well focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring coarse:size-11 md:hidden"
      >
        <ChevronLeft aria-hidden="true" strokeWidth={1.75} className="size-6" />
        <span className="sr-only">Sessions</span>
      </Link>
      <div className="relative flex min-h-[3.25rem] min-w-0 flex-col justify-center py-1.5 [grid-area:title] max-md:px-1">
        <h1 className="min-w-0 text-lead font-semibold">
          <button
            type="button"
            onClick={onOpenInfo}
            aria-describedby={hint}
            className="block max-w-full truncate text-left outline-none after:absolute after:inset-0 after:rounded-md focus-visible:after:ring-2 focus-visible:after:ring-inset focus-visible:after:ring-ring"
          >
            {sessionTitle(s)}
          </button>
        </h1>
        <span id={hint} hidden>Opens session info</span>
        <div className="flex min-w-0 items-center gap-x-2 text-meta text-muted-foreground">
          <StatusChip status={s.display_state} />
          <span className="min-w-0 truncate">{s.machine_name}</span>
          <span className="machine shrink-0" translate="no">cs-{s.id}</span>
          {s.archived_at && <span className="shrink-0">Archived</span>}
        </div>
      </div>
      {tabs && (
        <div
          className={cn(
            'flex min-w-0 px-1 pb-2 [grid-area:tabs] md:p-0',
            oneTab && 'sr-only focus-within:not-sr-only',
          )}
        >
          {tabs}
        </div>
      )}
      <Button
        ref={infoRef}
        variant="ghost"
        size="icon"
        aria-label="Session info"
        aria-expanded={infoOpen}
        onClick={onToggleInfo}
        className="size-9 rounded-full [grid-area:info] aria-expanded:bg-well [&_svg]:size-5"
      >
        <Info aria-hidden="true" strokeWidth={1.75} />
      </Button>
    </header>
  )
}
