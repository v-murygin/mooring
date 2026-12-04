import { fetchJson } from '@/api/client'

export interface Account {
  number: number
  email: string | null
  alias: string | null
  active: boolean
  usage: Record<string, unknown> | null
  login_expires_at: string | null
}

/** NULL on the machine until its agent's first report. */
export interface Accounts {
  active: number | null
  accounts: Account[]
  auto_running: boolean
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
  /** Derived from `accounts.auto_running`; null while `accounts` is. */
  cswap_auto: boolean | null
  roots: string[] | null
  accounts: Accounts | null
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
