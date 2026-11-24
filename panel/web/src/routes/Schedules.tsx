import { CalendarClock, Plus } from 'lucide-react'
import { useId, useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'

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
import { Button } from '@/components/ui/button'
import { nextLabel, runTone, scheduleState } from '@/lib/schedules'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { cn, errorText, folderLeaf } from '@/lib/utils'
import { usePoll } from '@/usePoll'

const STATE_WORDS = { paused: 'Paused', finished: 'Finished', waiting: 'Waiting to start' } as const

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
 *  zone other than New York beside it) or Paused / Finished, a lamp for the
 *  last run, and the Enabled switch. The link is named by the name alone. */
function ScheduleRow({ schedule: s, busy, onToggle }: {
  schedule: Schedule
  busy: boolean
  onToggle: (enabled: boolean) => void
}) {
  const titleId = useId()
  const subtitleId = useId()
  const state = scheduleState(s)
  // A once still waiting for its Mac will run: it reads as on, and off cancels it.
  const on = state === 'on' || state === 'waiting'
  const leaf = folderLeaf(s.cwd)
  const when = state === 'on' ? (s.next_run_at ? nextLabel(s.next_run_at, s.tz) : '-') : STATE_WORDS[state]
  return (
    <li className="group/item relative flex items-center">
      <span aria-hidden="true" data-divider=""
        className="pointer-events-none absolute left-[4.25rem] right-0 top-0 h-px bg-border group-first/item:hidden" />
      <Link to={`/schedules/${s.id}`} aria-labelledby={titleId} aria-describedby={subtitleId}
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
 *  Settings leads here, and back goes there. */
export function Schedules() {
  const { data, error, stale, refresh } = usePoll(listSchedules)
  const wide = useMediaQuery('(min-width: 768px)')
  const [busy, setBusy] = useState<number | null>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  const kind = error instanceof ApiError && error.status === 503 ? 'misconfigured' : 'unreachable'

  async function toggle(id: number, enabled: boolean) {
    setBusy(id)
    setRefusal(null)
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
          <ItemGroup>
            {data.map((s) => (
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
 *  way back to the list. */
function ScheduleFrame({ title, subtitle, children }: {
  title: string
  subtitle?: string
  children: ReactNode
}) {
  const wide = useMediaQuery('(min-width: 768px)')
  const back = { to: '/schedules', label: 'Schedules' }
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
