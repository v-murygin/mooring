import { fetchJson } from '@/api/client'

/** One account of one agent on the Mac, from its heartbeat. `id` counts from 1 within its
 *  agent (Claude's cswap number, Codex's home folder); `active` marks the one a session of
 *  that agent without an account runs on. `usage` is `{fiveHour: {pct, resetsAt},
 *  sevenDay: {pct, resetsAt}}` or null. */
export interface Account {
  agent: string
  id: number
  label: string
  active: boolean
  signed_in: boolean
  usage: Record<string, unknown> | null
}

/** An account as every list names it: `#2 - work`. */
export function accountLabel(a: Pick<Account, 'id' | 'label'>): string {
  return a.label ? `#${a.id} - ${a.label}` : `#${a.id}`
}

/** One model an agent offers, as Claude names it: `value` is what a session stores and
 *  core checks, `label` what a picker shows, `efforts` the levels it takes (none: no
 *  effort choice). */
export interface AgentModel {
  value: string
  label: string
  efforts: string[]
}

/** One agent on the Mac, from its heartbeat: its models, the Mooring modes it keeps and what
 *  it can do (the table `agent.identified` carries). Claude's also says whether cswap's
 *  automatic account switch runs. Read it through `lib/agents`. */
export interface AgentReport {
  agent: string
  version: string | null
  signed_in: boolean | null
  models: AgentModel[]
  default_model: string | null
  modes: string[]
  capabilities: Record<string, boolean>
  /** The first version Mooring runs, or null; `below_min` when the Mac's is older. */
  min_version: string | null
  below_min: boolean
  auto_switch?: { running: boolean }
  /** False when the owner turned the agent off on this Mac: no new session of it starts there,
   *  its sessions still resume. */
  enabled?: boolean
  /** An ACP agent the owner added on the Mac, shown by its `label`. */
  custom?: boolean
  label?: string
}

export interface Machine {
  id: number
  name: string
  online: boolean
  /** Asleep, not gone: a closed lid with sleep allowed, or a Power Nap beat. Nothing runs on it. */
  asleep?: boolean
  last_seen_at: string | null
  agent_version: string | null
  cswap_version: string | null
  roots: string[] | null
  /** Every agent's accounts in one list; null until the Mac's first report. Read it
   *  through `lib/agents`. */
  accounts: Account[] | null
  /** The agents the Mac runs; null until its first report. Read it through `lib/agents`. */
  agents: AgentReport[] | null
  recent_folders: string[] | null
  has_watchdog: boolean
  non_ended_sessions: number
}

/** Runs commands now: online and not asleep (a Power Nap beat is online but asleep). */
export const reachable = (m: { online: boolean; asleep?: boolean }) => m.online && !m.asleep

/** The word for a machine's reach: online, asleep or offline. */
export const reachWord = (m: { online: boolean; asleep?: boolean }): 'online' | 'asleep' | 'offline' =>
  m.asleep ? 'asleep' : m.online ? 'online' : 'offline'

export interface PanelHealth {
  core: {
    ok: boolean
    db: string
    outbox_undelivered: number
    outbox_oldest_age_seconds: number | null
  }
  /** null when the machine list could not be read - not the same as no machines. */
  machines: { machine_id: number; name: string; online: boolean; asleep?: boolean; last_seen_at: string | null }[] | null
}

export type WatchdogCommand = 'start' | 'stop' | 'restart' | 'update'

const send = <T>(method: string, path: string, body?: unknown) =>
  fetchJson<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })

export async function listMachines(): Promise<Machine[]> {
  const data = await fetchJson<{ machines: Machine[] }>('/machines')
  return data.machines
}

export const addMachine = (name: string) =>
  send<{ machine_id: number; code: string; expires_at: string }>('POST', '/machines', { name })

export async function renameMachine(id: number, name: string): Promise<void> {
  await send('PATCH', `/machines/${id}`, { name })
}

export async function removeMachine(id: number): Promise<void> {
  await send('DELETE', `/machines/${id}`)
}

export const switchAccount = (id: number, account: number) =>
  send<{ command_id: string }>('POST', `/machines/${id}/switch-account`, { account })

export const listFolders = (id: number, path: string) =>
  fetchJson<{ entries: { name: string; git: boolean }[] }>(
    `/machines/${id}/folders?path=${encodeURIComponent(path)}`,
  )

export const watchdogStatus = (id: number) => fetchJson<unknown>(`/machines/${id}/watchdog`)

/** `tag` goes only with `update` (core requires it there and ignores it elsewhere). */
export const watchdogCommand = (id: number, command: WatchdogCommand, tag?: string) =>
  send<unknown>(
    'POST',
    `/machines/${id}/watchdog/${command}`,
    command === 'update' && tag !== undefined ? { tag } : {},
  )

export const getConfig = () => fetchJson<{ install_command: string }>('/config')

export const getHealth = () => fetchJson<PanelHealth>('/health')
