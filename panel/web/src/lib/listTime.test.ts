import { describe, expect, it } from 'vitest'

import { listTime } from './listTime'

const MIN = 60 * 1000
const HOUR = 60 * MIN
const DAY = 24 * HOUR

// Local wall-clock instants, so the expectations do not move with the zone the
// tests run in.
const NOW = new Date(2026, 10, 21, 12, 0).getTime()
const iso = (ms: number) => new Date(ms).toISOString()

describe('listTime', () => {
  it('writes the clock for the last 24 hours', () => {
    expect(listTime(iso(NOW - 5 * MIN), NOW)).toMatch(/^11:55\sAM$/)
    // 23h59 ago is still a time, even though it was yesterday on the calendar.
    expect(listTime(iso(NOW - (DAY - MIN)), NOW)).toMatch(/^12:01\sPM$/)
  })

  it('reads a stamp slightly in the future as a time', () => {
    expect(listTime(iso(NOW + 2 * MIN), NOW)).toMatch(/^12:02\sPM$/)
  })

  it('writes the weekday from 24 hours up to a week', () => {
    // 2026-11-21 is a Saturday.
    expect(listTime(iso(NOW - DAY), NOW)).toBe('Fri')
    expect(listTime(iso(NOW - 6 * DAY), NOW)).toBe('Sun')
  })

  it('writes MM/DD from a week on, this year', () => {
    expect(listTime(iso(NOW - 7 * DAY), NOW)).toBe('11/14')
    expect(listTime(iso(new Date(2026, 0, 2, 9, 0).getTime()), NOW)).toBe('01/02')
  })

  it('adds the year for a stamp from a year before', () => {
    expect(listTime(iso(new Date(2025, 11, 31, 9, 0).getTime()), NOW)).toBe('12/31/25')
  })

  it('draws the placeholder for a missing or unreadable stamp', () => {
    expect(listTime(null, NOW)).toBe('-')
    expect(listTime('not a date', NOW)).toBe('-')
  })
})
