import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render } from '@testing-library/react'

import { useNow } from './clock'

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
