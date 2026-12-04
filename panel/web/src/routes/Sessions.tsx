// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/SessionsList.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/EmptyMainScreen.tsx (MIT)

import type * as React from 'react'
import { useEffect, useId, useState } from 'react'
import { Archive, CheckCheck, ChevronDown, ChevronRight, MessagesSquare, Monitor, Search, SlidersHorizontal, SquarePen } from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'

import { ApiError } from '@/api/client'
import { listMachines, reachable, reachWord } from '@/api/machines'
import { archiveEnded, listSessionsPage, type SessionFilter, type SessionOrigin, type SessionRow as Row } from '@/api/sessions'
import { Banner } from '@/components/Banner'
import { BrandMark } from '@/components/Brand'
import { Confirm } from '@/components/Confirm'
import { EmptyState } from '@/components/EmptyState'
import { Loading } from '@/components/Loading'
import { Segmented } from '@/components/Segmented'
import { NativeSelect, projectName, sessionTitle } from '@/components/SessionHeader'
import { SessionRow } from '@/components/SessionRow'
import { useShell } from '@/components/useShell'
import { Button } from '@/components/ui/button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import { clearAttention, setAttention } from '@/lib/attention'
import { isUnread, markAllRead, useSeen, type Seen } from '@/lib/seen'
import { shortcutHint } from '@/lib/shortcuts'
import { readJson, writeJson } from '@/lib/storage'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { cn } from '@/lib/utils'
import { usePoll } from '@/usePoll'

type View = NonNullable<SessionFilter['view']>

const VIEWS: { value: View; label: string }[] = [
  { value: 'active', label: 'Active' },
  { value: 'ended', label: 'Ended' },
  { value: 'all', label: 'All' },
]
const VIEW_PARAMS: View[] = ['active', 'ended', 'all', 'archived']
const STATES = ['starting', 'running', 'needs_input', 'idle', 'ended']
const ORIGINS: SessionOrigin[] = ['platform', 'local', 'external']

/** From here the shell has its sidebar, and the list lives there. */
export const WIDE = '(min-width: 768px)'

const COLLAPSED_KEY = 'wm.sessions.collapsed'

type Group = { key: string; title: string; offline: boolean; needs: boolean; rows: Row[] }

/** Waiting on you. A silent machine's row keeps the state core last had for
 *  it ("stays in its group"), so a question on a Mac that just went
 *  quiet is still counted. */
function waiting(row: Row): boolean {
  const silent = row.display_state === 'unknown - machine offline' || row.display_state === 'unknown - machine asleep'
  const state = silent ? row.state : row.display_state
  return state === 'needs_input'
}

/** Presentation only: the rows exactly as core returned them for
 *  the current filters, split into "Needs you" first and then one group per
 *  machine in the order its first row appears, core's order kept inside each.
 *  A group with no rows is not drawn. */
function grouped(rows: Row[]): Group[] {
  const needs: Group = { key: 'needs', title: 'Needs you', offline: false, needs: true, rows: [] }
  const machines = new Map<number, Group>()
  for (const row of rows) {
    if (waiting(row)) {
      needs.rows.push(row)
      continue
    }
    let group = machines.get(row.machine_id)
    if (!group) {
      group = { key: `m${row.machine_id}`, title: row.machine_name, offline: !row.online, needs: false, rows: [] }
      machines.set(row.machine_id, group)
    }
    group.rows.push(row)
  }
  return [needs, ...machines.values()].filter((g) => g.rows.length > 0)
}

/** The search box's filter over the rows already loaded:
 *  title, project, machine and folder, case-insensitive. No request. */
function matches(row: Row, query: string): boolean {
  const q = query.trim().toLowerCase()
  if (!q) return true
  return [sessionTitle(row), projectName(row), row.machine_name, row.cwd]
    .some((value) => value.toLowerCase().includes(q))
}

/** Every session on every machine, newest activity first, with its switcher, search, view
 *  and filters. The filters are core's own query; only the search box filters what is
 *  loaded. `page` is the whole of `/` under 768; `sidebar` is the shell's sidebar from 768
 *  (an `sr-only` heading, the screen's h1 only on `/`). While mounted it puts the waiting
 *  count in the tab title and the favicon. */
export function SessionsPane({ variant = 'page', heading = 'h1', currentId, className }: {
  variant?: 'page' | 'sidebar'
  heading?: 'h1' | 'h2'
  currentId?: number
  className?: string
}) {
  // `?view=` only picks where the list starts; the switch below is local.
  const [params] = useSearchParams()
  const [view, setView] = useState<View>(() => {
    const asked = params.get('view') as View | null
    return asked && VIEW_PARAMS.includes(asked) ? asked : 'active'
  })
  const [machineId, setMachineId] = useState('')
  const [state, setState] = useState('')
  const [origin, setOrigin] = useState('')
  const [query, setQuery] = useState('')

  const filter: SessionFilter = { view }
  if (machineId) filter.machine_id = Number(machineId)
  if (state) filter.state = state
  if (origin) filter.origin = origin as SessionOrigin
  const unfiltered = view === 'active' && !machineId && !state && !origin

  const sessions = usePoll(() => listSessionsPage(filter), [view, machineId, state, origin])
  const rows = sessions.data?.sessions ?? null
  const seen = useSeen(rows ?? [])
  const [confirmArchive, setConfirmArchive] = useState(false)
  const [archiveError, setArchiveError] = useState(false)
  // What core really archived, said after the bulk call (the dialog's count
  // came from the last poll and can differ).
  const [archivedNote, setArchivedNote] = useState<number | null>(null)
  const switchView = (next: View) => {
    setArchiveError(false)
    setArchivedNote(null)
    setView(next)
  }
  const machines = usePoll(listMachines)
  const Heading = heading
  const sidebar = variant === 'sidebar'

  const asking = (rows ?? []).filter(waiting).length
  useEffect(() => { setAttention(asking) }, [asking])
  useEffect(() => () => clearAttention(), [])

  const switcher = (
    <MachineSwitcher
      value={machineId}
      onChange={setMachineId}
      machines={machines.data ?? []}
      sidebar={sidebar}
    />
  )
  const filters = (
    <Filters
      state={state}
      origin={origin}
      onState={setState}
      onOrigin={setOrigin}
      onMarkAllRead={() => {
        // Nothing loaded, or no row with a time: nothing to read, and the
        // browser's clock is never a stand-in for core's.
        if (rows?.some((r) => r.last_activity_at)) markAllRead(rows)
      }}
    />
  )
  const search = <SearchBox value={query} onChange={setQuery} hint={sidebar} />
  // Ended rows that "Archive all ended" would take: the view as
  // core filtered it, so only offered while no status or origin narrows it.
  const endedCount = view === 'ended' && !state && !origin ? rows?.length ?? 0 : 0
  const archiveAll = endedCount > 0 && (
    <Button variant="ghost" size="sm" className="self-start text-muted-foreground" onClick={() => { setArchiveError(false); setConfirmArchive(true) }}>
      <Archive aria-hidden="true" strokeWidth={1.75} />Archive all ended
    </Button>
  )
  const archiveNotes = (
    <>
      {archiveError && <p role="alert" className="text-meta text-st-warn">Not archived - try again</p>}
      {archivedNote !== null && (
        <p role="status" className="text-meta text-muted-foreground">
          Archived {archivedNote} {archivedNote === 1 ? 'session' : 'sessions'}
        </p>
      )}
    </>
  )
  const confirm = confirmArchive && (
    <Confirm
      title={`Archive ${endedCount} ended ${endedCount === 1 ? 'session' : 'sessions'}?`}
      detail="They leave the lists. Show archived brings them back."
      confirmLabel="Archive"
      onCancel={() => setConfirmArchive(false)}
      onConfirm={() => {
        archiveEnded(machineId ? Number(machineId) : undefined).then(
          (result) => { setConfirmArchive(false); setArchivedNote(result.archived); sessions.refresh() },
          () => { setConfirmArchive(false); setArchiveError(true) },
        )
      }}
    />
  )
  const segmented = (
    <Segmented label="Sessions to show" value={view} options={VIEWS} onChange={(v) => switchView(v as View)} />
  )
  const list = (
    <SessionList
      poll={sessions}
      view={view}
      seen={seen}
      onView={switchView}
      onChanged={sessions.refresh}
      query={query}
      currentId={currentId}
      compact={sidebar}
      groupLevel={heading === 'h1' ? 'h2' : 'h3'}
      offerNew={unfiltered && !query.trim()}
    />
  )

  if (sidebar) {
    return (
      <div className={cn('flex min-h-0 min-w-0 flex-col', className)}>
        <div className="flex flex-col gap-2 px-3 pb-3">
          <Heading className="sr-only">Sessions</Heading>
          {switcher}
          {search}
          <div className="flex items-center justify-between gap-2">
            {segmented}
            {filters}
          </div>
          {archiveAll}
          {archiveNotes}
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain px-2 pb-3">{list}</div>
        {confirm}
      </div>
    )
  }

  return (
    <div className={cn('flex min-w-0 flex-col gap-3 px-4 pb-6 pt-safe', className)}>
      <div className="flex min-h-[52px] items-center justify-between gap-2">
        {switcher}
        {filters}
      </div>
      <Heading className="text-balance text-display">Sessions</Heading>
      {search}
      <div>{segmented}</div>
      {archiveAll}
      {archiveNotes}
      <div className="pt-1">{list}</div>
      {confirm}
    </div>
  )
}

/** The machine filter, drawn as Happy's switcher ("All machines v"). The
 *  control is a native select, because a short known list needs no portal and
 *  Radix Select does not answer `fireEvent.change` (DESIGN.md 11.2) - laid
 *  transparent over the drawing of its current choice, so the drawing sizes
 *  and truncates like text (a select sizes itself by its options, not by the
 *  font it is drawn in). An offline machine says so in its option. 16px text
 *  under a coarse pointer, or iOS zooms on focus. */
function MachineSwitcher({ value, onChange, machines, sidebar }: {
  value: string
  onChange: (value: string) => void
  machines: { id: number; name: string; online: boolean; asleep?: boolean }[]
  sidebar: boolean
}) {
  const id = useId()
  const label = (m: { name: string; online: boolean; asleep?: boolean }) => (reachable(m) ? m.name : `${m.name} (${reachWord(m)})`)
  const picked = machines.find((m) => String(m.id) === value)
  return (
    <div
      className={cn(
        'relative flex min-w-0 items-center gap-1.5 font-semibold text-foreground active:opacity-70',
        'has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring has-[:focus-visible]:ring-offset-2 has-[:focus-visible]:ring-offset-background',
        sidebar
          ? 'h-9 w-full rounded-full bg-well pl-3 pr-2.5 text-body hover:bg-border coarse:h-11'
          : '-ml-2 h-11 max-w-[70%] rounded-md pl-2 pr-1.5 text-lead hover:bg-well',
      )}
    >
      <span aria-hidden="true" className="min-w-0 flex-1 truncate">{picked ? label(picked) : 'All machines'}</span>
      <ChevronDown aria-hidden="true" strokeWidth={1.75} className="size-4 shrink-0 text-muted-foreground" />
      <label htmlFor={id} className="sr-only">Machine</label>
      <select
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="absolute inset-0 size-full cursor-pointer appearance-none opacity-0 coarse:text-base"
      >
        <option value="">All machines</option>
        {machines.map((m) => (
          <option key={m.id} value={String(m.id)}>{label(m)}</option>
        ))}
      </select>
    </div>
  )
}

/** `id="sessions-search"` is the hook the `/` shortcut focuses. */
const SEARCH_ID = 'sessions-search'

/** `hint`: the sidebar's box, which `/` focuses (from 768), names the key in a
 *  tooltip to its right, off the list. */
function SearchBox({ value, onChange, hint = false }: {
  value: string
  onChange: (value: string) => void
  hint?: boolean
}) {
  const id = SEARCH_ID
  const input = (
    <input
      id={id}
      type="search"
      value={value}
      onChange={(e) => onChange(e.target.value)}
      placeholder="Search"
      autoComplete="off"
      spellCheck={false}
      className={cn(
        'h-9 w-full rounded-full bg-well pl-9 pr-3 text-body text-foreground placeholder:text-muted-foreground coarse:h-11 coarse:text-base',
        'outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
      )}
    />
  )
  return (
    <div className="relative">
      <label htmlFor={id} className="sr-only">Search sessions</label>
      <Search
        aria-hidden="true"
        strokeWidth={1.75}
        className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
      />
      {hint ? (
        <TooltipProvider delayDuration={400}>
          <Tooltip>
            <TooltipTrigger asChild>{input}</TooltipTrigger>
            <TooltipContent side="right">{shortcutHint('search')}</TooltipContent>
          </Tooltip>
        </TooltipProvider>
      ) : input}
    </div>
  )
}

/** Status and Origin, the two filters used least, behind one button. A dot on
 *  the button says one of them is set, so a narrowed list is never a mystery. */
function Filters({ state, origin, onState, onOrigin, onMarkAllRead }: {
  state: string
  origin: string
  onState: (value: string) => void
  onOrigin: (value: string) => void
  onMarkAllRead: () => void
}) {
  const set = state !== '' || origin !== ''
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="ghost" size="icon-sm" aria-label="Filters" className="relative shrink-0 text-muted-foreground hover:text-foreground">
          <SlidersHorizontal aria-hidden="true" strokeWidth={1.75} />
          {set && <span aria-hidden="true" className="absolute right-1 top-1 size-2 rounded-full bg-foreground" />}
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-64">
        <div className="flex flex-col gap-3 p-1.5">
          <FilterSelect label="Status" value={state} onChange={onState}>
            <option value="">Any status</option>
            {STATES.map((s) => <option key={s} value={s}>{s}</option>)}
          </FilterSelect>
          <FilterSelect label="Origin" value={origin} onChange={onOrigin}>
            <option value="">Any origin</option>
            {ORIGINS.map((o) => <option key={o} value={o}>{o}</option>)}
          </FilterSelect>
          <Button variant="ghost" size="sm" className="justify-start text-muted-foreground" onClick={onMarkAllRead}>
            <CheckCheck aria-hidden="true" strokeWidth={1.75} />Mark all read
          </Button>
        </div>
      </PopoverContent>
    </Popover>
  )
}

function FilterSelect({ label, value, onChange, children }: {
  label: string
  value: string
  onChange: (value: string) => void
  children: React.ReactNode
}) {
  const id = useId()
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-meta font-medium text-muted-foreground">{label}</label>
      <NativeSelect id={id} value={value} onChange={(e) => onChange(e.target.value)} className="h-9 text-body coarse:text-base">
        {children}
      </NativeSelect>
    </div>
  )
}

function SessionList({ poll, view, seen, onView, onChanged, query, currentId, compact, groupLevel, offerNew }: {
  poll: { data: { sessions: Row[]; archived_count: number } | null; error: Error | null; stale: boolean }
  view: View
  seen: Seen
  onView: (view: View) => void
  onChanged: () => void
  query: string
  currentId?: number
  compact: boolean
  groupLevel: 'h2' | 'h3'
  offerNew: boolean
}) {
  // Core down: the banner and NO list - an empty list here would read as
  // "nothing is waiting on you".
  if (poll.data === null) {
    if (poll.error) {
      const kind = poll.error instanceof ApiError && poll.error.status === 503 ? 'misconfigured' : 'unreachable'
      return <Banner kind={kind} />
    }
    return <Loading level="rows" what="Loading sessions" />
  }
  const rows = poll.data.sessions.filter((row) => matches(row, query))
  const archivedCount = poll.data.archived_count
  return (
    <div className="flex flex-col gap-4">
      {poll.stale && <Banner kind="stale" />}
      {view === 'archived' && (
        <h3 className="px-3 text-meta font-medium text-foreground">Archived sessions</h3>
      )}
      {rows.length === 0 ? (
        <EmptyState
          icon={MessagesSquare}
          action={offerNew ? (
            <Button asChild variant="pill"><Link to="/new">Start a session</Link></Button>
          ) : undefined}
        >
          No sessions match.
        </EmptyState>
      ) : (
        grouped(rows).map((group) => (
          <GroupList
            key={group.key}
            group={group}
            level={groupLevel}
            currentId={currentId}
            compact={compact}
            seen={seen}
            onChanged={onChanged}
          />
        ))
      )}
      {(view === 'ended' || view === 'all') && archivedCount > 0 && (
        <Button variant="ghost" size="sm" className="justify-start text-muted-foreground" onClick={() => onView('archived')}>
          <Archive aria-hidden="true" strokeWidth={1.75} />Show archived ({archivedCount})
        </Button>
      )}
    </div>
  )
}

/** The machines whose group the reader folded. A stored value that is not a list of ids
 *  reads as none, so a bad value never takes the list down. */
function foldedMachines(): number[] {
  const ids = readJson<unknown>(COLLAPSED_KEY, [])
  return Array.isArray(ids) ? ids.filter((x): x is number => typeof x === 'number') : []
}

function storeFolded(machineId: number, folded: boolean): void {
  const ids = foldedMachines().filter((x) => x !== machineId)
  writeJson(COLLAPSED_KEY, folded ? [...ids, machineId] : ids)
}

/** One group: "Needs you" with its count in the one orange number, or a
 *  machine under Happy's thin machine header (a hairline, the name, a
 *  hairline), then its rows on one card. */
function GroupList({ group, level: Level, currentId, compact, seen, onChanged }: {
  group: Group
  level: 'h2' | 'h3'
  currentId?: number
  compact: boolean
  seen: Seen
  onChanged: () => void
}) {
  const id = useId()
  const listId = useId()
  const machineId = group.rows[0].machine_id
  const holdsCurrent = !group.needs && group.rows.some((row) => row.id === currentId)
  const [collapsed, setCollapsed] = useState(
    () => !group.needs && !holdsCurrent && foldedMachines().includes(machineId),
  )

  const toggle = () => {
    storeFolded(machineId, !collapsed)
    setCollapsed(!collapsed)
  }
  // Opening a session opens the group that holds it.
  useEffect(() => {
    if (!holdsCurrent) return
    setCollapsed(false)
    storeFolded(machineId, false)
  }, [holdsCurrent, currentId, machineId])

  return (
    <section aria-labelledby={id} className="flex flex-col gap-1.5">
      {group.needs ? (
        <Level id={id} className="flex items-baseline gap-1.5 px-3 text-meta font-medium text-foreground">
          {group.title}
          <span className="num text-st-blocked">{group.rows.length}</span>
        </Level>
      ) : (
        <Level id={id}>
          <button
            type="button"
            aria-expanded={!collapsed}
            aria-controls={listId}
            onClick={toggle}
            className="flex w-full min-w-0 items-center gap-1.5 px-3 text-left text-caption font-normal text-muted-foreground"
          >
            <span aria-hidden="true" className="h-px w-3 shrink-0 bg-border" />
            {collapsed
              ? <ChevronRight aria-hidden="true" strokeWidth={1.75} className="size-3 shrink-0" />
              : <ChevronDown aria-hidden="true" strokeWidth={1.75} className="size-3 shrink-0" />}
            <Monitor aria-hidden="true" strokeWidth={1.75} className="size-3 shrink-0" />
            <span className="min-w-0 truncate">
              {group.title}
              {group.offline && ' (offline)'}
            </span>
            {collapsed && <span className="num shrink-0"> {group.rows.length}</span>}
            <span aria-hidden="true" className="h-px min-w-3 flex-1 bg-border" />
          </button>
        </Level>
      )}
      {/* Not rendered while folded: a `hidden` attribute loses to the `flex` class. */}
      {!collapsed && <ul id={listId} className="flex flex-col rounded-lg bg-card p-1">
        {group.rows.map((row) => (
          <SessionRow
            key={row.id}
            row={row}
            current={row.id === currentId}
            compact={compact}
            unread={isUnread(row, seen, currentId ?? null)}
            onChanged={onChanged}
          />
        ))}
      </ul>}
    </section>
  )
}

/** `/`. Under 768 it is the list itself. From 768 the list is the sidebar's,
 *  on every route, so the main panel shows Happy's empty main screen: the
 *  mark, "Pick a session" and a way to start one - never a stretched list. */
export function Sessions() {
  const wide = useMediaQuery(WIDE)
  const { sidebarOpen } = useShell()
  if (!wide) return <SessionsPane variant="page" />
  return (
    <div className="flex min-h-dvh flex-col items-center justify-center gap-4 p-8 text-center">
      {/* The screen's h1 is the sidebar list's heading; a hidden sidebar
          takes it out of the page, so the placeholder says it instead. */}
      {!sidebarOpen && <h1 className="sr-only">Sessions</h1>}
      <BrandMark className="size-[72px] text-subtle" />
      <p className="text-lead text-muted-foreground">Pick a session</p>
      <TooltipProvider delayDuration={400}>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button asChild variant="pill">
              <Link to="/new">
                <SquarePen aria-hidden="true" strokeWidth={1.75} />
                Start a session
              </Link>
            </Button>
          </TooltipTrigger>
          <TooltipContent side="bottom">{shortcutHint('new')}</TooltipContent>
        </Tooltip>
      </TooltipProvider>
    </div>
  )
}
