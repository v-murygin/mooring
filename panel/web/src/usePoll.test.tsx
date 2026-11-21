import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, renderHook } from '@testing-library/react'

import { usePoll } from './usePoll'

function setVisibility(state: 'visible' | 'hidden') {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state })
}

beforeEach(() => {
  vi.useFakeTimers()
  setVisibility('visible')
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  // Drop the own-property override so the next test sees jsdom's default.
  delete (document as unknown as Record<string, unknown>).visibilityState
})

describe('usePoll', () => {
  it('fetches on mount, then every 15 s while the page is visible', async () => {
    const fn = vi.fn().mockResolvedValue('x')
    renderHook(() => usePoll(fn))
    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
    expect(fn).toHaveBeenCalledTimes(1)

    await act(async () => { await vi.advanceTimersByTimeAsync(14_000) })
    expect(fn).toHaveBeenCalledTimes(1)
    await act(async () => { await vi.advanceTimersByTimeAsync(1_000) })
    expect(fn).toHaveBeenCalledTimes(2)
    await act(async () => { await vi.advanceTimersByTimeAsync(15_000) })
    expect(fn).toHaveBeenCalledTimes(3)
  })

  it('does not poll while the page is hidden and refreshes the moment it is visible again', async () => {
    const fn = vi.fn().mockResolvedValue('x')
    renderHook(() => usePoll(fn))
    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
    expect(fn).toHaveBeenCalledTimes(1)

    setVisibility('hidden')
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000) })
    expect(fn).toHaveBeenCalledTimes(1)

    setVisibility('visible')
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')) })
    expect(fn).toHaveBeenCalledTimes(2)
  })

  it('a hidden event does not refresh', async () => {
    const fn = vi.fn().mockResolvedValue('x')
    renderHook(() => usePoll(fn))
    await act(async () => { await vi.advanceTimersByTimeAsync(0) })
    setVisibility('hidden')
    await act(async () => { document.dispatchEvent(new Event('visibilitychange')) })
    expect(fn).toHaveBeenCalledTimes(1)
  })
})
