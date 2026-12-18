import { CalendarClock, Plus } from 'lucide-react'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom'

import { ApiError } from '@/api/client'
import { getSchedule, listSchedules, updateSchedule, type Schedule } from '@/api/schedules'
import { Banner } from '@/components/Banner'
import { EmptyState } from '@/components/EmptyState'
import { ItemGroup } from '@/components/ItemGroup'
import { Lamp } from '@/components/Lamp'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { AppBar, PageHeader, PageShell } from '@/components/PageShell'
import { ProjectAvatar } from '@/components/ProjectAvatar'
import { ScheduleForm } from '@/components/ScheduleForm'
import { ScheduleRuns } from '@/components/ScheduleRuns'
import { Segmented } from '@/components/Segmented'
import { NativeSelect } from '@/components/SessionHeader'
import { Button } from '@/components/ui/button'
import { matchesFilter, nextLabel, runTone, scheduleFilter, scheduleState } from '@/lib/schedules'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { cn, errorText, folderLeaf } from '@/lib/utils'
import { usePoll } from '@/usePoll'

const STATE_WORDS = { paused: 'Paused', finished: 'Finished', waiting: 'Waiting to start' } as const

const STATES = [
  { value: 'all', label: 'All' },
  { value: 'on', label: 'On' },
  { value: 'paused', label: 'Paused' },
  { value: 'finished', label: 'Finished' },
]

function Dot() {
  return <span aria-hidden="true" className="px-1">·</span>
}

/** A schedule's on/off switch in the list: the row's own control, beside
 *  its link and never inside it. The track is drawn as New worktree's. */
function EnabledSwitch({ checked, label, disabled, onChange }: {
  checked: boolean
  label: string
  disabled: boolean
  onChange: () => void
}) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} disabled={disabled}
      onClick={onChange}
      className="inline-flex h-11 w-12 shrink-0 items-center justify-center rounded-full focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50">
      <span aria-hidden="true"
        className={cn('relative h-6 w-10 rounded-full transition-colors duration-150 motion-reduce:transition-none', checked ? 'bg-primary' : 'bg-input')}>
        <span className={cn(
          'absolute left-0.5 top-0.5 size-5 rounded-full bg-background shadow-sm transition-transform duration-150 motion-reduce:transition-none',
          checked && 'translate-x-4',
        )} />
      </span>
    </button>
  )
}

/** One schedule: the project's face, the name, "<describe> . machine .
 *  folder", the next run on the schedule's own clock (core's describe names a
 *  zone other than the server's beside it) or Paused / Finished, a lamp for the
 *  last run, and the Enabled switch. The link is named by the name alone, and
 *  carries the list's filter, so the schedule's back link returns to it. */
function ScheduleRow({ schedule: s, busy, onToggle }: {
  schedule: Schedule
  busy: boolean
  onToggle: (enabled: boolean) => void
}) {
  const titleId = useId()
  const subtitleId = useId()
  const listSearch = useLocation().search
  const state = scheduleState(s)
  // A once still waiting for its Mac will run: it reads as on, and off cancels it.
  const on = state === 'on' || state === 'waiting'
  const leaf = folderLeaf(s.cwd)
  const when = state === 'on' ? (s.next_run_at ? nextLabel(s.next_run_at, s.tz) : '-') : STATE_WORDS[state]
  return (
    <li className="group/item relative flex items-center">
      <span aria-hidden="true" data-divider=""
        className="pointer-events-none absolute left-[4.25rem] right-0 top-0 h-px bg-border group-first/item:hidden" />
      <Link to={`/schedules/${s.id}`} state={{ listSearch }} aria-labelledby={titleId} aria-describedby={subtitleId}
        className="flex min-h-16 min-w-0 flex-1 items-center gap-3 py-2.5 pl-4 pr-2 transition-colors duration-[80ms] hover:bg-well/50 active:bg-well focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring">
        <ProjectAvatar seed={`${s.machine_id}:${s.cwd}`} name={leaf} faded={!on} />
        {/* On a phone the next run is a third line, so the name keeps the
            width; from 768 it sits at the right. */}
        <span className="flex min-w-0 flex-1 flex-col md:flex-row md:items-center md:gap-3">
          <span className="flex min-w-0 flex-1 flex-col">
            <span id={titleId} className="truncate text-body font-medium">{s.name}</span>
            <span id={subtitleId} className="line-clamp-2 text-meta text-muted-foreground">
              {s.describe}<Dot />{s.machine_name}<Dot /><span className="machine" translate="no">{leaf}</span>
            </span>
          </span>
          <span className="flex min-w-0 items-center gap-2 text-meta text-muted-foreground md:max-w-[45%] md:shrink-0">
            {s.last_run && (
              <>
                <Lamp tone={runTone(s.last_run.status)} />
                <span className="sr-only">{`last run ${s.last_run.status}`}</span>
              </>
            )}
            <span className="num truncate">{when}</span>
          </span>
        </span>
      </Link>
      {state === 'finished' ? <span className="pr-3 w-12" /> : (
        <span className="pr-3">
          <EnabledSwitch checked={on} label={`Enabled ${s.name}`} disabled={busy} onChange={() => onToggle(!on)} />
        </span>
      )}
    </li>
  )
}

/** `/schedules`: every schedule, by name. On a phone it has no tab:
 *  Settings leads here, and back goes there. The filter (state, and the
 *  machine once the rows span two) works on the rows already loaded and is
 *  kept in the URL, so a reload or a shared link keeps it. */
export function Schedules() {
  const { data, error, stale, refresh } = usePoll(listSchedules)
  const [params, setParams] = useSearchParams()
  const wide = useMediaQuery('(min-width: 768px)')
  const [busy, setBusy] = useState<number | null>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  const machineSelect = useId()
  const toolbar = useRef<HTMLDivElement>(null)
  // Rows switched under the current filter stay listed until it changes, so a
  // switch never vanishes from under the focus that pressed it.
  const [kept, setKept] = useState<{ search: string; ids: number[] }>({ search: '', ids: [] })
  const search = params.toString()
  const kind = error instanceof ApiError && error.status === 503 ? 'misconfigured' : 'unreachable'

  function setParam(key: 'state' | 'machine', value: string) {
    setKept({ search: '', ids: [] })
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      if (value && value !== 'all') next.set(key, value)
      else next.delete(key)
      return next
    }, { replace: true })
  }

  // The machines the rows name, from the rows themselves: a select only once
  // there are two. A machine none of them names filters nothing.
  const machines = [...new Map(data?.map((s) => [s.machine_id, s.machine_name])).entries()]
    .sort(([, a], [, b]) => a.localeCompare(b))
  const asked = scheduleFilter(params)
  const known = machines.some(([id]) => id === asked.machine)
  const filter = { ...asked, machine: known ? asked.machine : null }
  const keptIds = kept.search === search ? kept.ids : []
  const now = Date.now()
  const shown = data?.filter((s) => keptIds.includes(s.id) || matchesFilter(s, filter, now)) ?? []

  // Once the rows are in, a `?machine=` none of them names is dropped, so it
  // cannot start filtering later when such a machine's schedule appears.
  const staleMachine = data !== null && params.has('machine') && !known
  useEffect(() => {
    if (!staleMachine) return
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      next.delete('machine')
      return next
    }, { replace: true })
  }, [staleMachine, setParams])

  function showAll() {
    setKept({ search: '', ids: [] })
    setParams({}, { replace: true })
    // The button leaves with the empty state; the focus goes to the "All" segment.
    toolbar.current?.querySelector('button')?.focus()
  }

  async function toggle(id: number, enabled: boolean) {
    setBusy(id)
    setRefusal(null)
    setKept((prev) => ({ search, ids: prev.search === search ? [...prev.ids, id] : [id] }))
    try {
      await updateSchedule(id, { enabled })
      await refresh()
    } catch (err) {
      setRefusal(errorText(err, 'core did not answer'))
    } finally {
      setBusy(null)
    }
  }

  return (
    <PageShell>
      <div className="flex flex-col gap-6">
        <PageHeader
          title="Schedules"
          back={wide ? undefined : { to: '/settings', label: 'Settings' }}
          // With none, the empty state carries the one New schedule link.
          actions={data && data.length === 0 ? undefined : (
            <Button asChild variant="ghost" size="icon">
              <Link to="/schedules/new">
                <Plus aria-hidden="true" strokeWidth={1.75} className="!size-5" />
                <span className="sr-only">New schedule</span>
              </Link>
            </Button>
          )}
        />
        {error && <Banner kind={data ? 'stale' : kind} />}
        {!error && stale && data && <Banner kind="stale" />}
        {refusal && <Notice>{refusal}</Notice>}
        {!data && !error && <Loading what="Loading schedules" level="rows" count={3} />}
        {data && data.length === 0 && (
          <EmptyState icon={CalendarClock} action={(
            <Button asChild variant="pill">
              <Link to="/schedules/new"><Plus aria-hidden="true" strokeWidth={1.75} />New schedule</Link>
            </Button>
          )}>
            No schedules yet
          </EmptyState>
        )}
        {data && data.length > 0 && (
          <div ref={toolbar} className="flex flex-wrap items-center gap-2">
            <Segmented label="Schedules to show" value={filter.state} options={STATES}
              onChange={(v) => setParam('state', v)} />
            {machines.length > 1 && (
              <>
                <label htmlFor={machineSelect} className="sr-only">Machine</label>
                <NativeSelect id={machineSelect} value={filter.machine === null ? '' : String(filter.machine)}
                  onChange={(e) => setParam('machine', e.target.value)}
                  className="h-8 w-auto min-w-0 max-w-full rounded-full text-body coarse:h-11 coarse:text-base">
                  <option value="">All machines</option>
                  {machines.map(([id, name]) => <option key={id} value={String(id)}>{name}</option>)}
                </NativeSelect>
              </>
            )}
          </div>
        )}
        {data && data.length > 0 && shown.length === 0 && (
          <EmptyState icon={CalendarClock} action={(
            <Button variant="pill" onClick={showAll}>Show all</Button>
          )}>
            No schedules match
          </EmptyState>
        )}
        {shown.length > 0 && (
          <ItemGroup>
            {shown.map((s) => (
              <ScheduleRow key={s.id} schedule={s} busy={busy === s.id} onToggle={(on) => void toggle(s.id, on)} />
            ))}
          </ItemGroup>
        )}
      </div>
    </PageShell>
  )
}

/** The frame of a schedule screen: under 768 the glass bar with a back
 *  chevron (the tab bar is hidden here), from 768 the page header with a
 *  way back to the list, with the filter the list had when the row was opened. */
function ScheduleFrame({ title, subtitle, children }: {
  title: string
  subtitle?: string
  children: ReactNode
}) {
  const wide = useMediaQuery('(min-width: 768px)')
  const listSearch = (useLocation().state as { listSearch?: unknown } | null)?.listSearch
  const back = { to: `/schedules${typeof listSearch === 'string' && listSearch.startsWith('?') ? listSearch : ''}`, label: 'Schedules' }
  return (
    <>
      {!wide && <AppBar back={back} title={title} subtitle={subtitle} />}
      <PageShell underBar={!wide}>
        <div className="flex flex-col gap-6">
          {wide && (
            <PageHeader title={title} back={back}
              meta={subtitle ? <span className="text-meta text-muted-foreground">{subtitle}</span> : undefined} />
          )}
          {children}
        </div>
      </PageShell>
    </>
  )
}

/** `/schedules/new`, `?from=<session id>` to prefill from a session. */
export function NewSchedule() {
  return (
    <ScheduleFrame title="New schedule">
      <ScheduleForm />
    </ScheduleFrame>
  )
}

/** `/schedules/<id>`: what it does next and its actions, its runs, then the
 *  edit form. Re-read every 15 s; the form keeps what is being typed. */
export function SchedulePage() {
  const { id } = useParams()
  const scheduleId = Number(id)
  const { data, error, stale, refresh } = usePoll(() => getSchedule(scheduleId), [scheduleId])
  const missing = error instanceof ApiError && error.status === 404
  const kind = error instanceof ApiError && error.status === 503 ? 'misconfigured' : 'unreachable'
  const s = data?.schedule
  return (
    <ScheduleFrame title={s?.name ?? 'Schedule'}
      subtitle={s ? `${s.machine_name} · ${folderLeaf(s.cwd)}` : undefined}>
      {missing && <Notice tone="warn">{`No schedule ${id}. It may have been deleted.`}</Notice>}
      {error && !missing && <Banner kind={data ? 'stale' : kind} />}
      {!error && stale && data && <Banner kind="stale" />}
      {!data && !error && <Loading what="Loading the schedule" level="rows" count={3} />}
      {data && !missing && (
        <>
          <ScheduleRuns detail={data} onChanged={refresh} />
          <ScheduleForm key={data.schedule.id} schedule={data.schedule} upcoming={data.upcoming}
            onSaved={() => void refresh()} />
        </>
      )}
    </ScheduleFrame>
  )
}
