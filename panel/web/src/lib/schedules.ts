import type { Recurrence, RunStatus, Schedule } from '@/api/schedules'
import type { Tone } from '@/lib/tone'

/** This browser's zone: a new schedule's zone, first in the picker. */
export const DEFAULT_TZ = Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'

const DAY_MS = 24 * 60 * 60 * 1000

function parts(iso: string, tz: string): Record<string, string> | null {
  const at = Date.parse(iso)
  if (Number.isNaN(at)) return null
  const out: Record<string, string> = {}
  const format = new Intl.DateTimeFormat('en-US', {
    timeZone: tz, weekday: 'short', year: 'numeric', month: 'short', day: 'numeric',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  })
  for (const p of format.formatToParts(new Date(at))) out[p.type] = p.value
  return out
}

/** The zone's city, as core's describe names it: the last IANA segment,
 *  `_` read as a space ("New York", "Berlin"). */
export function zoneCity(tz: string): string {
  return (tz.split('/').pop() ?? tz).replace(/_/g, ' ')
}

/** A time on the schedule's own clock (`tz`), as core's describe, Telegram
 *  and the notices write it: "Mon Nov 23 09:00". The browser's zone plays no
 *  part, so every front says the same time for the same run. */
export function wallTime(iso: string, tz: string): string {
  const p = parts(iso, tz)
  return p ? `${p.weekday} ${p.month} ${p.day} ${p.hour}:${p.minute}` : '-'
}

/** The list's "next Mon 09:00" on the schedule's clock; past a week the date
 *  is said instead of the weekday, "next Dec 1 09:00". */
export function nextLabel(iso: string, tz: string, now: number = Date.now()): string {
  const p = parts(iso, tz)
  if (!p) return '-'
  const soon = Date.parse(iso) - now < 6 * DAY_MS
  return soon ? `next ${p.weekday} ${p.hour}:${p.minute}` : `next ${p.month} ${p.day} ${p.hour}:${p.minute}`
}

/** "Next (New York time): Mon Nov 23 09:00, ..." - the times listed with
 *  the zone they are in. */
export function nextLine(upcoming: string[], tz: string): string {
  return `Next (${zoneCity(tz)} time): ${upcoming.map((iso) => wallTime(iso, tz)).join(', ')}`
}

/** `YYYY-MM-DD HH:MM` on the schedule's clock, comparable as text with a
 *  `once` rule's date and time. */
function stamp(iso: string, tz: string): string {
  const at = Date.parse(iso)
  if (Number.isNaN(at)) return ''
  const p: Record<string, string> = {}
  const format = new Intl.DateTimeFormat('en-US', {
    timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  })
  for (const part of format.formatToParts(new Date(at))) p[part.type] = part.value
  return `${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`
}

/** A run's status in the one scale: started is good, failed and
 *  missed are bad, the rest are idle. The word is always printed beside it. */
export function runTone(status: RunStatus | null | undefined): Tone {
  switch (status) {
    case 'started': return 'good'
    case 'failed': case 'missed': return 'bad'
    default: return 'idle'
  }
}

/** What a schedule is doing now. A disabled `once` whose time has passed
 *  (on its own clock) is finished, not paused: Resume could only answer
 *  "That time has passed" - unless its run is still waiting for the Mac, when
 *  it will yet start. The same rule as the Telegram card's, so both fronts
 *  name the same state; a once paused (or run by hand) before its time is
 *  paused. */
export type ScheduleState = 'on' | 'paused' | 'finished' | 'waiting'

export function scheduleState(
  s: Pick<Schedule, 'enabled' | 'recurrence' | 'last_run' | 'tz'>, now: number = Date.now(),
): ScheduleState {
  if (s.enabled) return 'on'
  const r = s.recurrence
  if (r.kind === 'once') {
    if (s.last_run?.status === 'waiting') return 'waiting'
    if (stamp(new Date(now).toISOString(), s.tz) >= `${r.date} ${r.time}`) return 'finished'
  }
  return 'paused'
}

/** The list's filter, kept in the URL as `?state=` and `?machine=`. "On"
 *  takes a once still waiting for its Mac too, as its row reads on. */
export type ScheduleFilter = { state: 'all' | 'on' | 'paused' | 'finished'; machine: number | null }

const FILTER_STATES: readonly ScheduleFilter['state'][] = ['on', 'paused', 'finished']

/** The filter a URL asks for; an unknown state or a machine that is not an id
 *  filters nothing. */
export function scheduleFilter(params: URLSearchParams): ScheduleFilter {
  const state = params.get('state') as ScheduleFilter['state'] | null
  const machine = params.get('machine') ?? ''
  return {
    state: state && FILTER_STATES.includes(state) ? state : 'all',
    machine: /^[1-9][0-9]{0,17}$/.test(machine) ? Number(machine) : null,
  }
}

export function matchesFilter(
  s: Pick<Schedule, 'enabled' | 'recurrence' | 'last_run' | 'tz' | 'machine_id'>,
  filter: ScheduleFilter, now: number = Date.now(),
): boolean {
  if (filter.machine !== null && s.machine_id !== filter.machine) return false
  if (filter.state === 'all') return true
  const state = scheduleState(s, now)
  return filter.state === 'on' ? state === 'on' || state === 'waiting' : state === filter.state
}

/** A waiting run's reason is a code (`offline`, `overlap`); every other reason
 *  is core's own sentence and is printed as it is. */
export function runReason(reason: string | null, machineName: string): string | null {
  if (reason === 'offline') return `waiting for ${machineName}`
  if (reason === 'overlap') return 'waiting for the previous run to finish its turn'
  return reason
}

/** A rule in one key order with `days` filled in, so a rule read back from
 *  core compares equal to the same rule built by the form. */
export function canonicalRule(r: Recurrence): string {
  switch (r.kind) {
    case 'once': return JSON.stringify([r.kind, r.date, r.time])
    case 'daily': return JSON.stringify([r.kind, r.time, [...(r.days ?? [])].sort((a, b) => a - b)])
    case 'interval': return JSON.stringify([r.kind, r.every_minutes])
    case 'monthly': return JSON.stringify([r.kind, r.day, r.time])
  }
}
