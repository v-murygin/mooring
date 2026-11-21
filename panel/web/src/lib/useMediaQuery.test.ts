import { afterEach, describe, expect, it } from 'vitest'
import { act, renderHook } from '@testing-library/react'

import { useMediaQuery } from './useMediaQuery'

const original = window.matchMedia

afterEach(() => {
  window.matchMedia = original
})

/** A matchMedia whose answer the test moves, firing `change` like a browser. */
function fakeMatchMedia(initial: boolean) {
  let matches = initial
  const listeners = new Set<() => void>()
  window.matchMedia = ((query: string) => ({
    get matches() { return matches },
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: (_: string, cb: () => void) => { listeners.add(cb) },
    removeEventListener: (_: string, cb: () => void) => { listeners.delete(cb) },
    dispatchEvent: () => false,
  })) as unknown as typeof window.matchMedia
  return {
    set(next: boolean) {
      matches = next
      for (const cb of listeners) cb()
    },
    listeners,
  }
}

describe('useMediaQuery', () => {
  it('answers what the query matches now', () => {
    fakeMatchMedia(true)
    expect(renderHook(() => useMediaQuery('(min-width: 768px)')).result.current).toBe(true)
    fakeMatchMedia(false)
    expect(renderHook(() => useMediaQuery('(min-width: 768px)')).result.current).toBe(false)
  })

  it('follows a change event and lets go on unmount', () => {
    const mq = fakeMatchMedia(false)
    const { result, unmount } = renderHook(() => useMediaQuery('(min-width: 768px)'))
    expect(result.current).toBe(false)
    act(() => mq.set(true))
    expect(result.current).toBe(true)
    unmount()
    expect(mq.listeners.size).toBe(0)
  })

  it('reads false where there is no matchMedia, or it throws', () => {
    // The narrow layout is the one every caller can do without guessing.
    // @ts-expect-error - a browser without the API
    window.matchMedia = undefined
    expect(renderHook(() => useMediaQuery('(min-width: 768px)')).result.current).toBe(false)
    window.matchMedia = (() => { throw new Error('bad query') }) as typeof window.matchMedia
    expect(renderHook(() => useMediaQuery('(min-width: 768px)')).result.current).toBe(false)
  })
})
