import { afterEach, describe, expect, it, vi } from 'vitest'

import { keysWithPrefix, readJson, removeKey, writeJson } from './storage'

// Node's own `localStorage` global shadows jsdom's and is unusable here.
function memoryStorage() {
  const store = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, v) },
    removeItem: (k: string) => { store.delete(k) },
    key: (i: number) => [...store.keys()][i] ?? null,
    get length() { return store.size },
  })
  return store
}

afterEach(() => vi.unstubAllGlobals())

describe('storage', () => {
  it('a throwing localStorage returns the fallback', () => {
    const denied = () => { throw new Error('denied') }
    vi.stubGlobal('localStorage', {
      getItem: denied, setItem: denied, removeItem: denied, key: denied,
      get length(): number { throw new Error('denied') },
    })
    expect(readJson('wm.x', { a: 1 })).toEqual({ a: 1 })
    expect(() => writeJson('wm.x', { a: 2 })).not.toThrow()
    expect(() => removeKey('wm.x')).not.toThrow()
    expect(keysWithPrefix('wm.')).toEqual([])
  })

  it('a value that is not JSON reads as the fallback', () => {
    const store = memoryStorage()
    store.set('wm.x', '{not json')
    expect(readJson('wm.x', null)).toBeNull()
  })

  it('writes, reads back, lists by prefix and removes', () => {
    const store = memoryStorage()
    writeJson('wm.a', { n: 1 })
    writeJson('wm.b', [1, 2])
    store.set('other', '1')
    expect(readJson('wm.a', null)).toEqual({ n: 1 })
    expect(keysWithPrefix('wm.').sort()).toEqual(['wm.a', 'wm.b'])
    removeKey('wm.a')
    expect(store.has('wm.a')).toBe(false)
    expect(readJson('wm.a', 'gone')).toBe('gone')
  })

  it('a full storage drops the write', () => {
    vi.stubGlobal('localStorage', {
      getItem: () => null,
      setItem: () => { throw new DOMException('full', 'QuotaExceededError') },
      removeItem: () => {},
    })
    expect(() => writeJson('wm.x', 'big')).not.toThrow()
  })
})
