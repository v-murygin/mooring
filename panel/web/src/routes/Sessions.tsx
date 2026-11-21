import type * as React from 'react'
import { useId, useState } from 'react'
import { ChevronDown, MessagesSquare } from 'lucide-react'
import { Link } from 'react-router-dom'

import { ApiError } from '@/api/client'
import { listMachines } from '@/api/machines'
import { listSessions, type SessionFilter, type SessionOrigin, type SessionRow as Row } from '@/api/sessions'
import { Banner } from '@/components/Banner'
import { EmptyState } from '@/components/EmptyState'
import { Loading } from '@/components/Loading'
import { Segmented } from '@/components/Segmented'
import { SessionRow } from '@/components/SessionRow'
import { Button } from '@/components/ui/button'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { cn } from '@/lib/utils'
import { usePoll } from '@/usePoll'

type View = NonNullable<SessionFilter['view']>

const VIEWS: { value: View; label: string }[] = [
  { value: 'active', label: 'Active' },
  { value: 'ended', label: 'Ended' },
  { value: 'all', label: 'All' },
]
const STATES = ['starting', 'running', 'needs_input', 'idle', 'ended']
const ORIGINS: SessionOrigin[] = ['platform', 'local', 'external']

/** From here the list is a pane beside the detail (spec 3, split view). */
export const SPLIT = '(min-width: 1024px)'

type Group = { key: string; title: string; rows: Row[] }

/** The state a row is grouped by. A silent machine's row keeps the group of
 *  the state core last had for it (spec 5: "stays in its group"). */
function groupState(row: Row): string {
  return row.display_state === 'unknown - machine offline' ? row.state : row.display_state
}

/** Presentation only: the rows exactly as core returned them for the current
 *  filters, split in place into three groups with core's order kept inside
 *  each. A group with no rows is not drawn. */
function grouped(rows: Row[]): Group[] {
  const groups: Group[] = [
    { key: 'needs', title: 'Needs you', rows: [] },
    { key: 'running', title: 'Running', rows: [] },
    { key: 'other', title: 'Other', rows: [] },
  ]
  for (const row of rows) {
    const state = groupState(row)
    const at = state === 'needs_input' ? 0 : state === 'running' || state === 'starting' ? 1 : 2
    groups[at].rows.push(row)
  }
  return groups.filter((g) => g.rows.length > 0)
}

/** A filter drawn as a pill: a native select (a short known list needs no
 *  portal, and Radix Select does not answer `fireEvent.change` - DESIGN.md
 *  7.2), its `<label>` kept for the reader and hidden from the eye. A set
 *  filter is the ink fill, so the row says at a glance what is narrowed.
 *  16px text under a coarse pointer, or iOS zooms the page on focus. */
function PillSelect({ label, value, onChange, children }: {
  label: string
  value: string
  onChange: (value: string) => void
  children: React.ReactNode
}) {
  const id = useId()
  const set = value !== ''
  return (
    <div className="relative shrink-0">
      <label htmlFor={id} className="sr-only">{label}</label>
      <select
        id={id}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className={cn(
          'h-9 appearance-none rounded-full pl-3 pr-8 text-meta font-medium outline-none coarse:h-11 coarse:text-base',
          'focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background',
          set ? 'bg-primary text-primary-foreground' : 'bg-well text-foreground hover:bg-border',
        )}
      >
        {children}
      </select>
      <ChevronDown
        aria-hidden="true"
        strokeWidth={1.75}
        className={cn(
          'pointer-events-none absolute right-3 top-1/2 size-4 -translate-y-1/2',
          set ? 'text-primary-foreground' : 'text-muted-foreground',
        )}
      />
    </div>
  )
}

/** Every session on every machine, newest activity first (spec 11.1), with
 *  its heading and filters: the whole of `/` under 1024, and the left pane of
 *  `/` and of a session from 1024. The filters are core's own query (`GET
 *  /api/sessions`), so the list is what core says matches, never a filter
 *  applied to a partial page here.
 *
 *  `heading` is `h2` beside a session, whose title is the screen's one `h1`;
 *  `currentId` marks that session's row `aria-current="page"`. */
export function SessionsPane({ heading = 'h1', currentId, className }: {
  heading?: 'h1' | 'h2'
  currentId?: number
  className?: string
}) {
  const [view, setView] = useState<View>('active')
  const [machineId, setMachineId] = useState('')
  const [state, setState] = useState('')
  const [origin, setOrigin] = useState('')

  const filter: SessionFilter = { view }
  if (machineId) filter.machine_id = Number(machineId)
  if (state) filter.state = state
  if (origin) filter.origin = origin as SessionOrigin
  const unfiltered = view === 'active' && !machineId && !state && !origin

  const sessions = usePoll(() => listSessions(filter), [view, machineId, state, origin])
  const machines = usePoll(listMachines)
  const Heading = heading
  // From 1024 the list is a 340-360px column whatever the route, so its rows
  // take the narrow layout there.
  const compact = useMediaQuery(SPLIT)

  return (
    <div className={cn('flex min-w-0 flex-col gap-4 px-4 pb-6 pt-safe md:px-6', className)}>
      <Heading className="pt-4 text-display text-balance md:text-title">Sessions</Heading>
      <div className="flex flex-col gap-3">
        <Segmented label="Sessions to show" value={view} options={VIEWS} onChange={(v) => setView(v as View)} />
        {/* One row that scrolls sideways on a phone; the fade sits on the
            row's own end padding, so it never dims a pill at rest. */}
        <div className="-m-1 flex gap-2 overflow-x-auto p-1 pr-8 scrollbar-none [mask-image:linear-gradient(to_left,transparent,black_2rem)]">
          <PillSelect label="Machine" value={machineId} onChange={setMachineId}>
            <option value="">Any machine</option>
            {(machines.data ?? []).map((m) => (
              <option key={m.id} value={String(m.id)}>{m.name}</option>
            ))}
          </PillSelect>
          <PillSelect label="Status" value={state} onChange={setState}>
            <option value="">Any status</option>
            {STATES.map((s) => <option key={s} value={s}>{s}</option>)}
          </PillSelect>
          <PillSelect label="Origin" value={origin} onChange={setOrigin}>
            <option value="">Any origin</option>
            {ORIGINS.map((o) => <option key={o} value={o}>{o}</option>)}
          </PillSelect>
        </div>
      </div>
      <SessionList
        poll={sessions}
        currentId={currentId}
        compact={compact}
        groupLevel={heading === 'h1' ? 'h2' : 'h3'}
        offerNew={unfiltered}
      />
    </div>
  )
}

function SessionList({ poll, currentId, compact, groupLevel, offerNew }: {
  poll: { data: Row[] | null; error: Error | null; stale: boolean }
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
  return (
    <div className="flex flex-col gap-6">
      {poll.stale && <Banner kind="stale" />}
      {poll.data.length === 0 ? (
        <EmptyState
          icon={MessagesSquare}
          action={offerNew ? (
            <Button asChild variant="outline" size="sm"><Link to="/new">Start a session</Link></Button>
          ) : undefined}
        >
          No sessions match.
        </EmptyState>
      ) : (
        grouped(poll.data).map((group) => (
          <GroupList key={group.key} group={group} level={groupLevel} currentId={currentId} compact={compact} />
        ))
      )}
    </div>
  )
}

function GroupList({ group, level: Level, currentId, compact }: {
  group: Group
  level: 'h2' | 'h3'
  currentId?: number
  compact: boolean
}) {
  const id = useId()
  const needs = group.key === 'needs'
  return (
    <section aria-labelledby={id} className="flex flex-col gap-2">
      <Level id={id} className="flex items-baseline gap-2 text-meta font-semibold text-foreground">
        {group.title}
        {/* The count of rows waiting on you is the one magenta number. */}
        <span className={cn('num font-medium', needs ? 'text-st-blocked' : 'text-muted-foreground')}>
          {group.rows.length}
        </span>
      </Level>
      <ul className="flex flex-col gap-2">
        {group.rows.map((row) => (
          <SessionRow key={row.id} row={row} current={row.id === currentId} compact={compact} />
        ))}
      </ul>
    </section>
  )
}

/** `/`: the list. From 1024 it is the left pane and the right one asks for a
 *  pick. The pane stays the first child either way, so crossing the width
 *  keeps its filters. */
export function Sessions() {
  const split = useMediaQuery(SPLIT)
  return (
    <div className="lg:grid lg:h-dvh lg:grid-cols-[340px_minmax(0,1fr)] xl:grid-cols-[360px_minmax(0,1fr)]">
      <SessionsPane className="max-w-3xl lg:min-h-0 lg:max-w-none lg:overflow-y-auto lg:overscroll-contain lg:border-r lg:border-border" />
      {split && (
        <div className="flex min-w-0 items-center justify-center p-8">
          <EmptyState icon={MessagesSquare}>Pick a session</EmptyState>
        </div>
      )}
    </div>
  )
}
