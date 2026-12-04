import { describe, expect, it } from 'vitest'

import type { Machine } from '@/api/machines'
import { offlineHelp, type WatchdogStatus } from './offlineHelp'

const NOW = Date.parse('2026-11-21T12:00:00Z')
const ago = (seconds: number) => new Date(NOW - seconds * 1000).toISOString()

const machine = { id: 2, name: 'studio', online: false, last_seen_at: ago(5 * 60), has_watchdog: true } as Machine

const beat = (seconds: number, crashloop = false): WatchdogStatus => ({
  heartbeat: { at: ago(seconds), age_seconds: seconds, version: '0.4.0', pid: 1, state: { agent: { crashloop } } },
  commands: [],
})

describe('offlineHelp', () => {
  it('without a watchdog: the title, wake, reboot and the two commands, no action', () => {
    const help = offlineHelp(machine, null, NOW)
    expect(help.title).toBe('studio is offline - last heartbeat 5m ago.')
    expect(help.action).toBeNull()
    expect(help.steps.map((s) => s.text)).toEqual([
      'Asleep or lid closed? Wake it. Sessions keep their state and show again.',
      'Restarted? After a reboot the agent starts only after you log in at the Mac (FileVault).',
      'At the Mac, check the agent:',
    ])
    expect(help.steps.flatMap((s) => s.commands ?? [])).toEqual([
      'launchctl print gui/$(id -u)/com.murygin.workflow-murygin.agent',
      'tail -n 50 ~/.local/state/workflow-murygin/agent.log',
    ])
  })

  it('a watchdog that beat under 90 s ago offers Restart', () => {
    const help = offlineHelp(machine, beat(30), NOW)
    expect(help.action).toBe('restart')
    expect(help.steps[2].text).toBe('The watchdog is running:')
  })

  it('a stale watchdog offers nothing', () => {
    expect(offlineHelp(machine, beat(120), NOW).action).toBeNull()
    expect(offlineHelp(machine, { heartbeat: null, commands: [] }, NOW).action).toBeNull()
  })

  it('the crash-loop fuse offers Start, and says why', () => {
    const help = offlineHelp(machine, beat(10, true), NOW)
    expect(help.action).toBe('start')
    expect(help.steps[2].text).toBe('The agent stopped after repeated crashes: read its log, then Start from the Watchdog section.')
  })

  it('a machine never seen says so', () => {
    expect(offlineHelp({ ...machine, last_seen_at: null }, null, NOW).title).toBe('studio is offline - no heartbeat yet.')
  })
})

describe('a Mac asleep', () => {
  it('says asleep and what wakes it, with no watchdog action', () => {
    const help = offlineHelp({ ...machine, asleep: true }, beat(10), NOW)
    expect(help.title).toBe('studio is asleep - last heartbeat 5m ago.')
    expect(help.steps.map((s) => s.text)).toEqual([
      'Nothing starts or answers until it wakes. Sessions keep their state and show again.',
      'To reach it with the lid closed, turn on Keep awake with the lid closed in the Tether app (Settings > Power).',
    ])
    expect(help.action).toBeNull()
  })
})
