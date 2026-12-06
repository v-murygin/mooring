import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render } from '@testing-library/react'

import { formatDuration, useNow } from './clock'

afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

describe('useNow', () => {
  it('the first render after the tick stopped reads the time now, not the last tick', () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-11-24T10:00:00.000Z'))
    const seen: number[] = []
    function Probe() {
      seen.push(useNow())
      return null
    }
    const first = render(<Probe />)
    first.unmount()
    // No row counts for a minute, so no tick runs.
    vi.setSystemTime(new Date('2026-11-24T10:01:00.000Z'))
    seen.length = 0
    render(<Probe />)
    expect(seen[0]).toBe(Date.parse('2026-11-24T10:01:00.000Z'))
  })
})

describe('formatDuration', () => {
  it('rounds before it splits, so no unit reads 60', () => {
    expect([999, 1200, 59_949, 59_960, 61_000, 119_600, 3_599_700].map(formatDuration))
      .toEqual(['999ms', '1.2s', '59.9s', '1m 0s', '1m 1s', '2m 0s', '60m 0s'])
  })
})
