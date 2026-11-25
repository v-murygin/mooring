import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, renderHook } from '@testing-library/react'

import type { SessionSocket } from './sessionSocket'
import { HEARTBEAT_MS, IDLE_MS, usePresence } from './usePresence'

function setVisibility(state: 'visible' | 'hidden') {
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => state })
  document.dispatchEvent(new Event('visibilitychange'))
}

function fakeSocket() {
  const setPresence = vi.fn<(active: boolean) => void>()
  return { socket: { setPresence } as unknown as SessionSocket, said: () => setPresence.mock.calls.map(([v]) => v) }
}

const advance = (ms: number) => act(() => { vi.advanceTimersByTime(ms) })
const input = (type = 'pointerdown') => act(() => { window.dispatchEvent(new Event(type)) })

beforeEach(() => {
  vi.useFakeTimers()
  Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'visible' })
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
  delete (document as unknown as Record<string, unknown>).visibilityState
})

describe('usePresence', () => {
  it('says active on mount and nothing without a socket', () => {
    renderHook(() => usePresence(null))
    const { socket, said } = fakeSocket()
    renderHook(() => usePresence(socket))
    expect(said()).toEqual([true])
  })

  it('goes inactive when the tab is hidden and active again when it is shown', () => {
    const { socket, said } = fakeSocket()
    renderHook(() => usePresence(socket))
    act(() => setVisibility('hidden'))
    expect(said()).toEqual([true, false])
    act(() => setVisibility('visible'))
    expect(said()).toEqual([true, false, true])
  })

  it('goes inactive after two minutes without input, and input brings it back', () => {
    const { socket, said } = fakeSocket()
    renderHook(() => usePresence(socket))
    advance(IDLE_MS - 1)
    expect(said().at(-1)).toBe(true)
    advance(1)
    expect(said().at(-1)).toBe(false)
    input('keydown')
    expect(said().at(-1)).toBe(true)
  })

  it('input meanwhile pushes the idle timeout back', () => {
    const { socket, said } = fakeSocket()
    renderHook(() => usePresence(socket))
    advance(IDLE_MS - 10_000)
    input('scroll')
    advance(IDLE_MS - 1)
    expect(said()).not.toContain(false)
    advance(1)
    expect(said().at(-1)).toBe(false)
  })

  it('repeats active every 15 s and stays quiet while inactive', () => {
    const { socket, said } = fakeSocket()
    renderHook(() => usePresence(socket))
    advance(HEARTBEAT_MS)
    advance(HEARTBEAT_MS)
    expect(said()).toEqual([true, true, true])
    act(() => setVisibility('hidden'))
    advance(HEARTBEAT_MS * 3)
    expect(said()).toEqual([true, true, true, false])
  })

  it('says inactive when the page is left and when the screen unmounts', () => {
    const { socket, said } = fakeSocket()
    const { unmount } = renderHook(() => usePresence(socket))
    act(() => { window.dispatchEvent(new Event('pagehide')) })
    expect(said()).toEqual([true, false])
    unmount()
    expect(said()).toEqual([true, false, false])
    input()
    advance(HEARTBEAT_MS * 2)
    expect(said()).toEqual([true, false, false])     // every listener and timer is gone
  })
})
