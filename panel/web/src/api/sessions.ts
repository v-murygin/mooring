import { ApiError, fetchJson, socketUrl } from '@/api/client'

export type SessionOrigin = 'platform' | 'local' | 'external'

export type SessionFilter = {
  view?: 'active' | 'ended' | 'all'
  machine_id?: number
  state?: string
  origin?: SessionOrigin
}

/** One open dialog on a session (core `states.Marker`, as stored in `markers`). */
export interface Marker {
  id: number
  kind: string
  tool_name?: string | null
  options?: string[]
  multi?: boolean
  text?: string | null
}

/** core's `serialize_session`, minus the report fields the list leaves out. */
export interface SessionRow {
  id: number
  machine_id: number
  machine_name: string
  online: boolean
  account: number | null
  origin: SessionOrigin
  title: string | null
  cwd: string
  model: string | null
  effort: string | null
  permission_mode: string | null
  state: 'starting' | 'running' | 'needs_input' | 'idle' | 'ended'
  /** `state`, or "unknown - machine offline" when the machine is silent. Read it, never `state`, for display. */
  display_state: string
  needs_input_kind: string | null
  markers: Marker[]
  generation: number
  meta: Record<string, unknown>
  created_at: string
  last_activity_at: string | null
  ended_at: string | null
  end_reason: string | null
  tmux_name: string | null
}

export interface SessionEvent {
  id: number
  event_id: string
  type: string
  at: string
  payload: Record<string, unknown> | null
}

export interface AnswerOffer {
  buttons: { choice: string; label: string }[]
  reason: string | null
}

export interface SessionDetail {
  session: SessionRow & {
    markers: Marker[]
    report: string | null
    report_status: string | null
    report_attachments: unknown
  }
  events: SessionEvent[]
  answer: AnswerOffer
}

export interface NewSessionBody {
  machine_id: number
  cwd: string
  model: string
  effort: string
  permission_mode: string
  prompt?: string
  title?: string
  switch_to?: number
  resume_from?: string
}

/** Resuming a `local` or `external` row needs model, effort and permission_mode
 *  (core answers 400 without them); a platform row may omit them. */
export interface ResumeBody {
  model?: string
  effort?: string
  permission_mode?: string
  message?: string
  switch_to?: number
}

export type CommandState = 'pending' | 'claimed' | 'done' | 'failed' | 'expired'

export interface CommandStatus {
  id: string
  type: string
  status: CommandState
  detail: string | null
}

const post = <T>(path: string, body?: unknown) =>
  fetchJson<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body ?? {}),
  })

export async function listSessions(filter: SessionFilter = {}): Promise<SessionRow[]> {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(filter)) {
    if (value !== undefined) query.set(key, String(value))
  }
  const qs = query.toString()
  const data = await fetchJson<{ sessions: SessionRow[] }>(`/sessions${qs ? `?${qs}` : ''}`)
  return data.sessions
}

export const getSession = (id: number) => fetchJson<SessionDetail>(`/sessions/${id}`)

export const createSession = (body: NewSessionBody) =>
  post<{ session_id: number; command_id: string }>('/sessions', body)

export const stopSession = (id: number) => post<{ command_id: string }>(`/sessions/${id}/stop`)

export const resumeSession = (id: number, body: ResumeBody) =>
  post<{ command_id: string }>(`/sessions/${id}/resume`, body)

/** A 409 (the dialog is no longer open) rejects with `ApiError` status 409. */
export const answer = (
  id: number,
  body: { marker_id: number; choice: string; generation: number; text?: string },
) => post<{ keys: string; expect: string }>(`/sessions/${id}/answers`, body)

export const reopenAnswer = (id: number, markerId: number, generation: number) =>
  post<{ reopened: boolean }>(`/sessions/${id}/answers/${markerId}/reopen`, { generation })

export async function getCommand(commandId: string): Promise<CommandStatus> {
  const data = await fetchJson<{ command: CommandStatus }>(`/commands/${commandId}`)
  return data.command
}

const TERMINAL: CommandState[] = ['done', 'failed', 'expired']

/** Polls until the command is `done`, `failed` or `expired`. The 170 s ceiling is
 *  core's worst case before it settles a command (a claim just inside the 60 s
 *  pending window + the 90 s claimed timeout + one 15 s scheduler tick = 165 s)
 *  plus a margin. On timeout, the last status seen. A poll that fails is retried
 *  until the ceiling; if none ever answered, the last error is thrown. */
export async function waitForCommand(
  commandId: string,
  opts: { intervalMs?: number; timeoutMs?: number } = {},
): Promise<CommandStatus> {
  const { intervalMs = 2000, timeoutMs = 170_000 } = opts
  const deadline = Date.now() + timeoutMs
  let last: CommandStatus | null = null
  let lastError: unknown = null
  for (;;) {
    try {
      last = await getCommand(commandId)
      if (TERMINAL.includes(last.status)) return last
    } catch (err) {
      lastError = err
    }
    if (Date.now() + intervalMs > deadline) break
    await new Promise((resolve) => setTimeout(resolve, intervalMs))
  }
  if (last === null) throw lastError instanceof Error ? lastError : new ApiError('error', 0)
  return last
}

/** What to tell the owner when a command did not succeed; null otherwise. */
export function commandOutcomeText(machineName: string, status: CommandStatus): string | null {
  if (status.status === 'expired') return `${machineName} is unreachable - not done`
  if (status.status === 'failed') return `Failed: ${status.detail ?? 'no detail'}`
  return null
}

export const sessionSocketUrl = (id: number) => socketUrl(`/ws/session/${id}`)
