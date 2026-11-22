import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { clearDraft, hasDraft, loadDraft, MAX_DRAFT_CHARS, pruneDrafts, saveDraft } from './drafts'

const DAY = 24 * 60 * 60 * 1000
let store: Map<string, string>

// Node's own `localStorage` global shadows jsdom's and is unusable here.
beforeEach(() => {
  store = new Map()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, v) },
    removeItem: (k: string) => { store.delete(k) },
    key: (i: number) => [...store.keys()][i] ?? null,
    get length() { return store.size },
  })
})
afterEach(() => vi.unstubAllGlobals())

describe('drafts', () => {
  it('saves, loads and clears a session draft', () => {
    expect(loadDraft(42)).toBeNull()
    expect(hasDraft(42)).toBe(false)
    saveDraft(42, 'half a thought')
    expect(loadDraft(42)).toEqual({ text: 'half a thought', at: expect.any(Number) })
    expect(JSON.parse(store.get('wm.draft.42')!).text).toBe('half a thought')
    expect(hasDraft(42)).toBe(true)
    expect(hasDraft(43)).toBe(false)
    clearDraft(42)
    expect(store.has('wm.draft.42')).toBe(false)
    expect(hasDraft(42)).toBe(false)
  })

  it('saves the new-session form as prompt and title', () => {
    saveDraft('new', { prompt: 'fix the build', title: 'CI' })
    expect(loadDraft('new')).toEqual({ prompt: 'fix the build', title: 'CI', at: expect.any(Number) })
    clearDraft('new')
    expect(loadDraft('new')).toBeNull()
  })

  it('saving nothing removes the draft', () => {
    saveDraft(42, 'x')
    saveDraft(42, '')
    expect(store.has('wm.draft.42')).toBe(false)
    saveDraft('new', { prompt: 'p', title: '' })
    saveDraft('new', { prompt: '', title: '' })
    expect(store.has('wm.draft.new')).toBe(false)
  })

  it('caps a draft at 8192 characters', () => {
    expect(MAX_DRAFT_CHARS).toBe(8192)
    saveDraft(42, 'a'.repeat(9000))
    expect(loadDraft(42)!.text).toHaveLength(8192)
    saveDraft('new', { prompt: 'b'.repeat(9000), title: 't' })
    expect(loadDraft('new')!.prompt).toHaveLength(8192)
  })

  it('prunes drafts older than 30 days and anything that is not a draft', () => {
    const now = Date.UTC(2026, 10, 21)
    store.set('wm.draft.1', JSON.stringify({ text: 'old', at: now - 31 * DAY }))
    store.set('wm.draft.2', JSON.stringify({ text: 'recent', at: now - 29 * DAY }))
    store.set('wm.draft.new', JSON.stringify({ prompt: 'old', title: '', at: now - 40 * DAY }))
    store.set('wm.draft.3', '{broken')
    store.set('wm.draft.zz', JSON.stringify({ text: 'x', at: now }))
    store.set('wm.seen', JSON.stringify({ v: 1 }))
    pruneDrafts(now)
    expect([...store.keys()].sort()).toEqual(['wm.draft.2', 'wm.seen'])
  })

  it('a value of the wrong shape reads as no draft', () => {
    store.set('wm.draft.42', JSON.stringify({ prompt: 'x', at: 1 }))
    store.set('wm.draft.new', JSON.stringify({ text: 'x', at: 1 }))
    expect(loadDraft(42)).toBeNull()
    expect(loadDraft('new')).toBeNull()
  })
})
