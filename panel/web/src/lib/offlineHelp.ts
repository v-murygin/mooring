import type { Machine, WatchdogCommand } from '@/api/machines'
import { secondsLabel } from '@/lib/age'

/** What core's `watchdog.status` returns (the client types it `unknown`). The
 *  heartbeat's `state.agent.crashloop` is the agent's crash-loop fuse. */
export interface WatchdogStatus {
  heartbeat: {
    at: string
    age_seconds: number
    version: string
    pid: number
    state?: { agent?: { crashloop?: boolean } } | null
  } | null
  commands: { id: number; command: string; status: string; requested_at: string; detail: string | null }[]
}

export type HelpStep = { text: string; commands?: string[] }

/** The watchdog is "running" when it beat within this many seconds. */
const FRESH_SECONDS = 90

/** The step the Restart / Start button belongs to, when there is one. */
export const ACTION_STEP = 2

export const CHECK_AGENT = 'launchctl print gui/$(id -u)/com.murygin.workflow-murygin.agent'
export const READ_LOG = 'tail -n 50 ~/.local/state/workflow-murygin/agent.log'

/** What to check when a Mac is offline, the one source for every
 *  placement. Words match docs/guides/troubleshooting.md. `action` is the
 *  watchdog command that can help, only while the watchdog itself is alive. */
export function offlineHelp(
  machine: Machine,
  watchdog: WatchdogStatus | null,
  now: number = Date.now(),
): { title: string; steps: HelpStep[]; action: 'restart' | 'start' | null } {
  const seen = machine.last_seen_at ? Date.parse(machine.last_seen_at) : NaN
  if (machine.asleep) return asleepHelp(machine, seen, now)
  const title = Number.isNaN(seen)
    ? `${machine.name} is offline - no heartbeat yet.`
    : `${machine.name} is offline - last heartbeat ${secondsLabel((now - seen) / 1000)} ago.`

  const beat = watchdog?.heartbeat ?? null
  const beatAt = beat ? Date.parse(beat.at) : NaN
  const alive = beat !== null && !Number.isNaN(beatAt) && (now - beatAt) / 1000 < FRESH_SECONDS
  const looping = alive && beat?.state?.agent?.crashloop === true
  const action = !alive ? null : looping ? 'start' : 'restart'

  const steps: HelpStep[] = [
    { text: 'Asleep or lid closed? Wake it. Sessions keep their state and show again.' },
    { text: 'Restarted? After a reboot the agent starts only after you log in at the Mac (FileVault).' },
  ]
  if (action === 'start') {
    steps.push({ text: 'The agent stopped after repeated crashes: read its log, then Start from the Watchdog section.' })
  } else if (action === 'restart') {
    steps.push({ text: 'The watchdog is running:' })
  }
  steps.push({ text: 'At the Mac, check the agent:', commands: [CHECK_AGENT, READ_LOG] })
  return { title, steps, action }
}

/** A Mac asleep: nothing to fix, only what wakes it. Words match docs/guides/troubleshooting.md. */
function asleepHelp(machine: Machine, seen: number, now: number) {
  const title = Number.isNaN(seen)
    ? `${machine.name} is asleep.`
    : `${machine.name} is asleep - last heartbeat ${secondsLabel((now - seen) / 1000)} ago.`
  const steps: HelpStep[] = [
    { text: 'Nothing starts or answers until it wakes. Sessions keep their state and show again.' },
    { text: 'To reach it with the lid closed, turn on Keep awake with the lid closed in the Tether app (Settings > Power).' },
  ]
  return { title, steps, action: null }
}

const NOUN = { start: 'Start', stop: 'Stop', restart: 'Restart' }

/** The Confirm's words for Start / Stop / Restart: the Watchdog section and
 *  this help ask the same question in the same words. */
export function watchdogConfirmText(command: Exclude<WatchdogCommand, 'update'>, machineName: string) {
  return {
    title: `${NOUN[command]} the watchdog on ${machineName}?`,
    detail: `The watchdog is what keeps the agent on ${machineName} running.`,
    confirmLabel: `${NOUN[command]} watchdog`,
  }
}
