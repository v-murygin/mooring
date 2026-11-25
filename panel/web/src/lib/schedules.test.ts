import { describe, expect, it } from 'vitest'

import type { Schedule } from '@/api/schedules'
import { matchesFilter, scheduleFilter, type ScheduleFilter } from './schedules'

type Row = Pick<Schedule, 'enabled' | 'recurrence' | 'last_run' | 'tz' | 'machine_id'>

const daily: Row = {
  enabled: true, machine_id: 4, tz: 'America/New_York', last_run: null,
  recurrence: { kind: 'daily', time: '09:00', days: [] },
}
const paused: Row = { ...daily, enabled: false }
// 09:00 in New York on Nov 19 is 14:00Z.
const once: Row = { ...daily, enabled: false, recurrence: { kind: 'once', date: '2026-11-19', time: '09:00' } }
const waiting: Row = { ...once, last_run: { status: 'waiting', due_at: '2026-11-19T14:00:00Z', session_id: null, reason: 'offline' } }
const elsewhere: Row = { ...daily, machine_id: 6 }

const BEFORE = Date.parse('2026-11-19T13:59:00Z')
const AFTER = Date.parse('2026-11-19T14:00:00Z')

const f = (state: ScheduleFilter['state'], machine: number | null = null): ScheduleFilter => ({ state, machine })

describe('matchesFilter', () => {
  it('All takes every row', () => {
    for (const row of [daily, paused, once, waiting, elsewhere]) expect(matchesFilter(row, f('all'), AFTER)).toBe(true)
  })

  it('On takes an enabled schedule and a once still waiting for its Mac', () => {
    expect(matchesFilter(daily, f('on'), AFTER)).toBe(true)
    expect(matchesFilter(waiting, f('on'), AFTER)).toBe(true)
    expect(matchesFilter(paused, f('on'), AFTER)).toBe(false)
    expect(matchesFilter(once, f('on'), AFTER)).toBe(false)
  })

  it('a disabled once is paused before its time and finished from it, on its own clock', () => {
    expect(matchesFilter(once, f('paused'), BEFORE)).toBe(true)
    expect(matchesFilter(once, f('finished'), BEFORE)).toBe(false)
    expect(matchesFilter(once, f('paused'), AFTER)).toBe(false)
    expect(matchesFilter(once, f('finished'), AFTER)).toBe(true)
    expect(matchesFilter(paused, f('paused'), AFTER)).toBe(true)
    expect(matchesFilter(paused, f('finished'), AFTER)).toBe(false)
  })

  it('a machine narrows, and adds up with the state', () => {
    expect(matchesFilter(daily, f('all', 6), AFTER)).toBe(false)
    expect(matchesFilter(elsewhere, f('all', 6), AFTER)).toBe(true)
    expect(matchesFilter(elsewhere, f('paused', 6), AFTER)).toBe(false)
  })
})

describe('scheduleFilter', () => {
  it('reads state and machine, and drops what is not one', () => {
    expect(scheduleFilter(new URLSearchParams('state=finished&machine=6'))).toEqual({ state: 'finished', machine: 6 })
    expect(scheduleFilter(new URLSearchParams(''))).toEqual({ state: 'all', machine: null })
    expect(scheduleFilter(new URLSearchParams('state=waiting&machine=0'))).toEqual({ state: 'all', machine: null })
    expect(scheduleFilter(new URLSearchParams('state=all&machine=x6'))).toEqual({ state: 'all', machine: null })
  })
})
