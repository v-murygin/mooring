import { fetchJson } from '@/api/client'

/** A schedule's rule. Times are wall time in the schedule's `tz`,
 *  `HH:MM` 24 h; ISO weekdays, 1 = Monday. core stores it normalized: a daily
 *  rule always carries `days` (`[]` = every day). */
export type Recurrence =
  | { kind: 'once'; date: string; time: string }
  | { kind: 'daily'; time: string; days?: number[] }
  | { kind: 'interval'; every_minutes: number }
  | { kind: 'monthly'; day: number; time: string }

export type Overlap = 'skip' | 'wait' | 'parallel'

export type RunStatus = 'waiting' | 'started' | 'skipped' | 'missed' | 'failed' | 'cancelled'

/** The POST body. Optional fields are left out to take core's
 *  default; only `title` and `account` take null, which clears them on a
 *  PATCH. `account` pins each run's session to that account; null runs it on the
 *  Mac's active account. */
export interface ScheduleBody {
  name: string
  machine_id: number
  cwd: string
  prompt: string
  title?: string | null
  /** One of the Mac's reported agents; its model, effort, mode and account follow it. */
  agent: string
  model: string
  effort: string
  permission_mode: string
  account?: number | null
  worktree?: boolean
  recurrence: Recurrence
  tz?: string
  overlap?: Overlap
  catch_up_minutes?: number
  enabled?: boolean
}

export interface LastRun {
  status: RunStatus
  due_at: string
  session_id: number | null
  reason: string | null
}

/** core's schedule view: every column but `deleted_at`, plus `machine_name`,
 *  `describe` and `last_run` (the run with the newest due). `next_run_at` is
 *  null while paused, and once a `once` has run (it is then `enabled: false`). */
export interface Schedule {
  id: number
  name: string
  machine_id: number
  cwd: string
  prompt: string
  title: string | null
  agent: string
  model: string
  effort: string
  permission_mode: string
  account: number | null
  worktree: boolean
  recurrence: Recurrence
  tz: string
  anchor_at: string
  overlap: Overlap
  catch_up_minutes: number
  enabled: boolean
  next_run_at: string | null
  created_by: string
  created_at: string
  updated_at: string
  machine_name: string
  describe: string
  last_run: LastRun | null
}

export interface ScheduleRun {
  id: number
  schedule_id: number
  due_at: string
  manual: boolean
  status: RunStatus
  reason: string | null
  session_id: number | null
  created_at: string
  updated_at: string
  /** The session's display state (as on `/api/sessions`); null without a session. */
  display_state: string | null
}

export interface ScheduleDetail {
  schedule: Schedule
  /** The last 50, newest due first. */
  runs: ScheduleRun[]
  /** The next five times; `[]` while paused. */
  upcoming: string[]
}

const send = <T>(method: string, path: string, body?: unknown) =>
  fetchJson<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })

export async function listSchedules(): Promise<Schedule[]> {
  return (await fetchJson<{ schedules: Schedule[] }>('/schedules')).schedules
}

export const getSchedule = (id: number) => fetchJson<ScheduleDetail>(`/schedules/${id}`)

export async function createSchedule(body: ScheduleBody): Promise<Schedule> {
  return (await send<{ schedule: Schedule }>('POST', '/schedules', body)).schedule
}

/** Send only what changed: `enabled: false` is a pause and cancels a waiting
 *  run, as does a new `recurrence` or `tz`. */
export async function updateSchedule(id: number, body: Partial<ScheduleBody>): Promise<Schedule> {
  return (await send<{ schedule: Schedule }>('PATCH', `/schedules/${id}`, body)).schedule
}

export async function deleteSchedule(id: number): Promise<void> {
  await send('DELETE', `/schedules/${id}`)
}

/** A manual run due now. 409 `<machine> is offline` when it cannot start. */
export const runSchedule = (id: number) =>
  send<{ run_id: number; session_id: number }>('POST', `/schedules/${id}/run`, {})

/** The rule's words and its next five times; a 400 carries the field's error. */
export const previewSchedule = (recurrence: Recurrence, tz: string) =>
  send<{ describe: string; upcoming: string[] }>('POST', '/schedules/preview', { recurrence, tz })
