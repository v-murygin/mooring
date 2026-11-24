import { Pause, Play, Trash2, Zap } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import {
  deleteSchedule, runSchedule, updateSchedule, type ScheduleDetail, type ScheduleRun,
} from '@/api/schedules'
import { Confirm } from '@/components/Confirm'
import { Item, ItemGroup } from '@/components/ItemGroup'
import { Notice } from '@/components/Notice'
import { nextLine, runReason, runTone, scheduleState, wallTime, zoneCity } from '@/lib/schedules'
import { statusLabel, toneText } from '@/lib/tone'
import { cn, errorText } from '@/lib/utils'

const STATE_WORDS = { paused: 'Paused', finished: 'Finished', waiting: 'Waiting to start' } as const

/** A schedule's page below its header: what it does next, Run now,
 *  Pause / Resume and Delete, then its runs, newest first.
 *
 *  Pause and Resume send `enabled` and nothing else; a finished once has
 *  neither, since core could only refuse Resume. A `once` whose run is
 *  still waiting for its Mac reads as on: pausing it cancels that run. Every
 *  refusal is core's own words (Run now on an offline Mac: "<machine> is
 *  offline"). `onChanged` re-reads the schedule after each action. */
export function ScheduleRuns({ detail, onChanged }: {
  detail: ScheduleDetail
  onChanged: () => unknown
}) {
  const { schedule: s, runs, upcoming } = detail
  const navigate = useNavigate()
  const [asking, setAsking] = useState<'run' | 'delete' | null>(null)
  const [busy, setBusy] = useState(false)
  const [started, setStarted] = useState<number | null>(null)
  const [refusal, setRefusal] = useState<string | null>(null)
  const state = scheduleState(s)
  const on = state === 'on' || state === 'waiting'

  async function attempt(fn: () => Promise<void>) {
    setBusy(true)
    setRefusal(null)
    try {
      await fn()
    } catch (err) {
      setRefusal(errorText(err, 'core did not answer'))
    } finally {
      setBusy(false)
    }
  }

  const runNow = () => attempt(async () => {
    setStarted(null)
    const { session_id } = await runSchedule(s.id)
    setStarted(session_id)
    await onChanged()
  })
  const toggle = () => attempt(async () => {
    await updateSchedule(s.id, { enabled: !on })
    await onChanged()
  })
  const remove = () => attempt(async () => {
    await deleteSchedule(s.id)
    navigate('/schedules')
  })

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-2">
        <ItemGroup>
          {state === 'on' ? (
            <Item title={s.describe}
              subtitle={upcoming.length > 0 ? <span className="num">{nextLine(upcoming, s.tz)}</span> : undefined} />
          ) : (
            <Item title={s.describe} detail={STATE_WORDS[state]} />
          )}
          <Item icon={<Zap />} title="Run now" disabled={busy} onClick={() => setAsking('run')} />
          {state !== 'finished' && (
            <Item icon={on ? <Pause /> : <Play />} title={on ? 'Pause' : 'Resume'} disabled={busy} onClick={() => void toggle()} />
          )}
          <Item icon={<Trash2 />} title="Delete" destructive disabled={busy} onClick={() => setAsking('delete')} />
          {started !== null && (
            <Item title={`Started cs-${started}`} to={`/sessions/${started}`} chevron />
          )}
        </ItemGroup>
        {refusal && <Notice>{refusal}</Notice>}
      </div>

      <ItemGroup title="Runs" footer={runs.length > 0 ? `Times are ${zoneCity(s.tz)} time` : undefined}>
        {runs.length === 0
          ? <Item title={<span className="text-muted-foreground">No runs yet</span>} />
          : runs.map((r) => <RunRow key={r.id} run={r} machineName={s.machine_name} tz={s.tz} />)}
      </ItemGroup>

      {asking === 'run' && (
        <Confirm
          title={`Start ${s.name} now on ${s.machine_name}?`}
          detail="A manual run: it starts now even if the last run is still going, and the next scheduled time stays."
          confirmLabel="Start now"
          onConfirm={() => { setAsking(null); void runNow() }}
          onCancel={() => setAsking(null)}
        />
      )}
      {asking === 'delete' && (
        <Confirm
          title={`Delete ${s.name}?`}
          detail="Its past runs stay in the sessions list."
          confirmLabel="Delete"
          destructive
          onConfirm={() => { setAsking(null); void remove() }}
          onCancel={() => setAsking(null)}
        />
      )}
    </div>
  )
}

/** One run: its due on the schedule's clock, the reason muted under it, and
 *  at the right the status word in its tone and the session it started. */
function RunRow({ run: r, machineName, tz }: { run: ScheduleRun; machineName: string; tz: string }) {
  const reason = runReason(r.reason, machineName)
  return (
    <li className="group/item relative flex min-h-11 items-start gap-3 px-4 py-2.5 coarse:min-h-12">
      <span aria-hidden="true" data-divider=""
        className="pointer-events-none absolute left-4 right-0 top-0 h-px bg-border group-first/item:hidden" />
      <div className="flex min-w-0 flex-1 flex-col">
        <span className="num text-body">
          {wallTime(r.due_at, tz)}
          {r.manual && <span className="text-meta text-muted-foreground"> - manual</span>}
        </span>
        {reason && <span className="break-words text-meta text-muted-foreground text-pretty">{reason}</span>}
      </div>
      <div className="flex shrink-0 flex-col items-end gap-0.5">
        <span className={cn('text-meta font-medium', toneText[runTone(r.status)])}>{r.status}</span>
        {r.session_id !== null && (
          <Link to={`/sessions/${r.session_id}`}
            className="inline-flex items-center gap-1 rounded-sm text-meta text-foreground underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring coarse:-my-2 coarse:min-h-11 coarse:px-1">
            <span className="machine" translate="no">cs-{r.session_id}</span>
            {/* The flex gap draws the space; the text one keeps the link's name "cs-42 running". */}
            {r.display_state && <>{' '}<span>{statusLabel(r.display_state)}</span></>}
          </Link>
        )}
      </div>
    </li>
  )
}
