import { ApiError, fetchJson, socketUrl } from '@/api/client'
import { reloadForAccess } from '@/lib/access'

export type SessionOrigin = 'platform' | 'external'

export type SessionFilter = {
  view?: 'active' | 'ended' | 'all' | 'archived'
  machine_id?: number
  state?: string
  origin?: SessionOrigin
}

/** One open dialog on a session (core `states.Marker`, as stored in `markers`).
 *  `request_id` is the agent's request it waits on; null for a marker nothing can answer
 *  (`startup`, `quota`). An approval's `options` are the decisions it offers. */
export interface Marker {
  id: number
  kind: string
  request_id: string | null
  tool_name?: string | null
  options?: string[]
  multi?: boolean
  text?: string | null
}

/** What a session's agent can do (`agent.identified`'s `capabilities`); null until the agent
 *  has identified itself. The fronts read these, never the agent's name. */
export type Capabilities = Record<string, boolean>

/** A session's own git worktree: set from the start result;
 *  `removed_at` once removed, `kept_at` (+ `has_changes`) once the automatic
 *  cleanup left it alone, `base` the HEAD it was made from. */
export interface Worktree {
  path: string
  branch: string
  repo: string
  base?: string
  removed_at?: string
  kept_at?: string
  has_changes?: boolean
}

/** core's `serialize_session`, minus the report fields the list leaves out. */
export interface SessionRow {
  id: number
  machine_id: number
  machine_name: string
  online: boolean
  asleep?: boolean
  /** The account the session is pinned to; null for a session on the Mac's active
   *  account, which follows a switch of the Mac. */
  account: number | null
  origin: SessionOrigin
  /** The owner's own name, from the start or a rename; it wins over `agent_title`. */
  title: string | null
  /** The name the session's agent gave its conversation, kept current as it changes. */
  agent_title?: string | null
  cwd: string
  model: string | null
  effort: string | null
  permission_mode: string | null
  state: 'starting' | 'running' | 'needs_input' | 'idle' | 'ended'
  /** `state`, or "unknown - machine offline" / "unknown - machine asleep" when the machine is
   *  silent or asleep. Read it, never `state`, for display. */
  display_state: string
  needs_input_kind: string | null
  markers: Marker[]
  generation: number
  meta: Record<string, unknown>
  created_at: string
  last_activity_at: string | null
  ended_at: string | null
  end_reason: string | null
  /** Why the last turn failed; `usage_limit` while the session is paused at the limit. */
  last_error?: string | null
  tmux_name: string | null
  /** The agent the session runs (`claude`, `codex`, ...). */
  agent: string
  /** The agent's own id of the conversation; null until the agent says it. */
  agent_session_id?: string | null
  capabilities?: Capabilities | null
  /** The 0.4.0 columns are optional here so a row from an older core, or a
   *  fixture written before them, still types; core 0.4.0 always sends them. */
  archived_at?: string | null
  forked_from?: number | null
  worktree?: Worktree | null
  schedule_id?: number | null
  /** When the current start or resume was confirmed; null until it is (each
   *  resume clears it). Optional for a fixture written before it. */
  start_result_at?: string | null
  /** Optional for a row from an older core or a fixture written before it. */
  pr?: Pr | null
  pr_status?: PrStatus | null
}

/** A session's pull request as the agent read it with gh: metadata only. */
export interface Pr {
  number: number
  url: string
  state: 'open' | 'draft' | 'merged' | 'closed'
  checks: 'failing' | 'pending' | 'passing' | 'none'
  conflict: boolean
  review: 'approved' | 'changes_requested' | 'required' | 'none'
}

/** The one status core derives from a `Pr` (`prs.status`). */
export type PrStatus =
  | 'merged' | 'closed' | 'conflict' | 'checks_failing' | 'changes_requested'
  | 'checks_pending' | 'approved' | 'open' | 'draft'

export interface SessionEvent {
  id: number
  event_id: string
  type: string
  at: string
  payload: Record<string, unknown> | null
}

/** One question of a dialog the panel answers as a form (core's `answer.questions`). */
export interface AnswerQuestion {
  text: string
  options: string[]
  multi: boolean
}

/** The answer to one question: option indexes, and one line of free text. */
export interface QuestionAnswer {
  picks: number[]
  other?: string | null
}

/** An approval's decisions, as core offers them; the panel writes its own labels. */
export type Decision = 'allow' | 'allow_always' | 'deny'

export interface AnswerOffer {
  buttons: { decision: Decision }[]
  reason: string | null
  /** A dialog with several questions or a multi-select one: `buttons` is empty then. */
  questions?: AnswerQuestion[]
}

export interface SessionDetail {
  session: SessionRow & {
    markers: Marker[]
    report: string | null
    report_status: string | null
    report_attachments: unknown
    /** The first `start` command's prompt: what Duplicate prefills. */
    start_prompt?: string | null
    /** Another session's worktree (removed or not) that holds this session's
     *  folder, for a session with no worktree of its own, such as a fork. */
    in_worktree?: Pick<Worktree, 'path' | 'repo'> | null
  /** Continue on the Mac was asked for during a turn and waits
   *  for the turn to end. */
  handoff_pending?: boolean
  /** A stop sent after the newest start or resume, a handoff's too,
   *  waits, was taken or is done, and the session has not ended. */
  stopping?: boolean
  /** For an ended `handed_off` row: the command that opens the
   *  conversation again on its Mac (ids only); null for any other row. */
  continue_command?: string | null
  /** Where a hand-started session runs, from its entrypoint;
   *  null for one with none. */
  runs_in?: 'terminal' | 'desktop' | 'ide' | null
  }
  events: SessionEvent[]
  answer: AnswerOffer
}

export interface NewSessionBody {
  machine_id: number
  cwd: string
  /** One of the Mac's reported agents; a fork leaves it out and takes its source's. */
  agent?: string
  model: string
  effort: string
  permission_mode: string
  prompt?: string
  title?: string
  /** Pins the session to this account; left out, it runs on the Mac's active account. */
  account?: number
  resume_from?: string
  /** The source session's id: core takes its folder and conversation. */
  fork_from?: number
  /** With `fork_from`: the `uuid` of the prompt's transcript line the copy ends after. */
  fork_at?: string
  worktree?: boolean
  /** Another agent's conversation the new session continues: the Mac hands it over as a file. */
  carry_from?: CarryFrom
}

export interface CarryFrom {
  agent: string
  conversation: string
  account: number | null
}

/** Resuming a `local` or `external` row needs model, effort and permission_mode
 *  (core answers 400 without them); a platform row may omit them. */
export interface ResumeBody {
  model?: string
  effort?: string
  permission_mode?: string
  message?: string
  /** Left out, the session keeps its pin; null unpins it (the Mac's active account);
   *  a number pins it to that account. */
  account?: number | null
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

/** The list with core's `archived_count` (every archived row, of
 *  `machine_id` when the filter names one). */
export async function listSessionsPage(
  filter: SessionFilter = {},
): Promise<{ sessions: SessionRow[]; archived_count: number }> {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(filter)) {
    if (value !== undefined) query.set(key, String(value))
  }
  const qs = query.toString()
  const data = await fetchJson<{ sessions: SessionRow[]; archived_count?: number }>(
    `/sessions${qs ? `?${qs}` : ''}`,
  )
  return { sessions: data.sessions, archived_count: data.archived_count ?? 0 }
}

export async function listSessions(filter: SessionFilter = {}): Promise<SessionRow[]> {
  return (await listSessionsPage(filter)).sessions
}

export const getSession = (id: number) => fetchJson<SessionDetail>(`/sessions/${id}`)

export const createSession = (body: NewSessionBody) =>
  post<{ session_id: number; command_id: string }>('/sessions', body)

export const stopSession = (id: number) => post<{ command_id: string }>(`/sessions/${id}/stop`)

export const resumeSession = (id: number, body: ResumeBody) =>
  post<{ command_id: string }>(`/sessions/${id}/resume`, body)

/** Continue on the Mac. `command_id` when the stop was sent (follow it with
 *  `waitForCommand`); `pending` when the session is in a turn and core sends the stop once
 *  the turn ends. A refusal rejects with `ApiError` carrying core's text. */
export type HandoffResult = { command_id: string } | { pending: true }

export const handoffSession = (id: number) => post<HandoffResult>(`/sessions/${id}/handoff`)

/** What core hands back for a consumed marker: the agent's request and the answer to give
 *  it, a decision or the whole answer of a question. A 409 (the dialog is no longer open)
 *  rejects with `ApiError` status 409. */
export type Answered =
  | { request_id: string; decision: string }
  | { request_id: string; answers: Record<string, string> }

export const answer = (
  id: number,
  body: { marker_id: number; generation: number; decision: Decision },
) => post<Answered>(`/sessions/${id}/answers`, body)

/** The same endpoint for a dialog with `questions`: one answer per question, in order. */
export const answerQuestions = (
  id: number,
  body: { marker_id: number; generation: number; answers: QuestionAnswer[] },
) => post<Answered>(`/sessions/${id}/answers`, body)

/** Only an ended session can be archived (409 otherwise); idempotent. */
export const archiveSession = (id: number) => post<{ session: SessionRow }>(`/sessions/${id}/archive`)

export const unarchiveSession = (id: number) => post<{ session: SessionRow }>(`/sessions/${id}/unarchive`)

/** The owner's name for the session; null clears it, so the agent's name shows again. */
export const renameSession = (id: number, title: string | null) =>
  post<{ session: SessionRow }>(`/sessions/${id}/title`, { title })

export const archiveEnded = (machineId?: number) =>
  post<{ archived: number }>(
    '/sessions/archive-ended', machineId === undefined ? {} : { machine_id: machineId },
  )

/** Queues the agent's `worktree_remove`; follow it with `waitForCommand`. */
export const removeWorktree = (id: number) =>
  post<{ command_id: string }>(`/sessions/${id}/worktree/remove`)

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

// --- agent queries: answered live by the session's Mac, never core.
// A 503 is "machine offline", a 504 "machine did not answer", a 409 the
// agent's reason (`outside_roots`, `no_folder`, a git refusal...).

/** One `/` suggestion: a slash command of the live session, as Claude reported it. */
export interface CommandItem {
  name: string
  description: string | null
  argument_hint: string | null
}

/** One `@` suggestion: a path relative to the session's folder. */
export interface FileItem {
  path: string
  dir: boolean
}

/** One changed file. `added` / `removed` are null for a binary file. */
export interface ChangedFile {
  path: string
  status: string
  added: number | null
  removed: number | null
  binary: boolean
}

export interface Changes {
  repo: string
  branch: string | null
  head: string | null
  files: ChangedFile[]
  truncated: boolean
}

export interface FileDiff {
  path: string
  text: string
  truncated: boolean
  binary: boolean
}

export async function listCommands(id: number): Promise<CommandItem[]> {
  const data = await fetchJson<{ items?: CommandItem[] }>(`/sessions/${id}/commands`)
  return data.items ?? []
}

export async function listFiles(id: number, q: string, signal?: AbortSignal): Promise<FileItem[]> {
  const data = await fetchJson<{ items?: FileItem[] }>(
    `/sessions/${id}/files?q=${encodeURIComponent(q)}`, { signal },
  )
  return data.items ?? []
}

export async function getChanges(id: number): Promise<Changes> {
  const data = await fetchJson<Partial<Changes>>(`/sessions/${id}/changes`)
  return {
    repo: data.repo ?? '', branch: data.branch ?? null, head: data.head ?? null,
    files: data.files ?? [], truncated: data.truncated === true,
  }
}

export async function getDiff(id: number, path: string): Promise<FileDiff> {
  const data = await fetchJson<Partial<FileDiff>>(
    `/sessions/${id}/diff?path=${encodeURIComponent(path)}`,
  )
  return {
    path: data.path ?? path, text: data.text ?? '', truncated: data.truncated === true,
    binary: data.binary === true,
  }
}

/** Uploads one file to the session's Mac and answers the absolute
 *  path the agent wrote it to. XHR rather than fetch, for upload progress.
 *  `name` is given apart from the file: a pasted or re-encoded image has no
 *  name of its own, and the agent refuses one without an allowlisted
 *  extension (`bad_name`). `onProgress` gets 0..1. A refusal rejects with
 *  `ApiError` carrying the status and the shim's detail (413, 415, 409, 503,
 *  504); a network failure with status 0. */
export function uploadAttachment(
  id: number,
  file: Blob,
  name: string,
  onProgress?: (fraction: number) => void,
): Promise<{ path: string; name: string; size: number }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', `/_api/sessions/${id}/attachments`)
    xhr.withCredentials = true
    xhr.setRequestHeader('Content-Type', file.type || 'application/octet-stream')
    xhr.setRequestHeader('X-WM-Filename', encodeURIComponent(name))
    if (onProgress) {
      xhr.upload.onprogress = (e) => {
        if (e.lengthComputable && e.total > 0) onProgress(e.loaded / e.total)
      }
    }
    xhr.onerror = () => reject(new ApiError('error', 0))
    xhr.onabort = () => reject(new ApiError('error', 0))
    xhr.onload = () => {
      let body: unknown = null
      try {
        body = xhr.responseText ? JSON.parse(xhr.responseText) : null
      } catch {
        // Not JSON: Cloudflare Access answered instead of the panel, as
        // `fetchJson` reads it.
        reloadForAccess()
        reject(new ApiError('access', 0))
        return
      }
      const detail = (body as { detail?: string } | null)?.detail
      if ((xhr.status === 401 || xhr.status === 403) && detail === 'access_required') {
        reloadForAccess()
        reject(new ApiError('access', 0))
        return
      }
      if (xhr.status < 200 || xhr.status >= 300) {
        reject(new ApiError('error', xhr.status, detail))
        return
      }
      const out = body as { path?: unknown; name?: unknown; size?: unknown } | null
      if (!out || typeof out.path !== 'string') {
        reject(new ApiError('error', xhr.status, 'no path in the answer'))
        return
      }
      onProgress?.(1)
      resolve({
        path: out.path,
        name: typeof out.name === 'string' ? out.name : name,
        size: typeof out.size === 'number' ? out.size : file.size,
      })
    }
    xhr.send(file)
  })
}
