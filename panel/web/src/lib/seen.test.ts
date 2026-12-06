import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook } from '@testing-library/react'

import type { SessionRow } from '@/api/sessions'
import { isUnread, loadSeen, markAllRead, markSeen, MAX_SEEN_IDS, useSeen, type Seen } from './seen'

let store: Map<string, string>

// Node's own `localStorage` global shadows jsdom's and is unusable here.
beforeEach(() => {
  store = new Map()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, v) },
    removeItem: (k: string) => { store.delete(k) },
  })
})
afterEach(() => vi.unstubAllGlobals())

function row(id: number, over: Partial<SessionRow> = {}): SessionRow {
  return {
    id, machine_id: 1, machine_name: 'studio', online: true, account: 1, origin: 'platform',
    title: null, cwd: '/x', model: 'opus', effort: 'high', permission_mode: 'auto',
    state: 'idle', display_state: 'idle', needs_input_kind: null, markers: [], agent: 'claude', generation: 1,
    meta: {}, created_at: '2026-11-20T08:00:00Z', last_activity_at: '2026-11-20T10:00:00Z',
    ended_at: null, end_reason: null, tmux_name: null, archived_at: null, ...over,
  }
}

const seenAt = (since: string, ids: Record<string, string> = {}): Seen => ({ v: 1, since, ids })
const stored = () => JSON.parse(store.get('wm.seen')!) as Seen

describe('seen', () => {
  it('first run seeds since from the newest row, so an existing list is all read', () => {
    const rows = [
      row(1, { last_activity_at: '2026-11-20T10:00:00Z' }),
      row(2, { last_activity_at: '2026-11-20T12:30:00+00:00' }),
      row(3, { last_activity_at: null }),
    ]
    const seen = loadSeen(rows)
    expect(seen).toEqual(seenAt('2026-11-20T12:30:00+00:00'))
    expect(stored()).toEqual(seen)
    expect(rows.some((r) => isUnread(r, seen, null))).toBe(false)
  })

  it('first run with no rows yet stores nothing and nothing is unread', () => {
    const seen = loadSeen([])
    expect(store.has('wm.seen')).toBe(false)
    expect(isUnread(row(1, { last_activity_at: '2000-01-01T00:00:00Z' }), seen, null)).toBe(false)
  })

  it('an idle or ended session newer than what was seen is unread', () => {
    const seen = seenAt('2026-11-20T10:00:00Z', { 2: '2026-11-20T11:00:00Z' })
    expect(isUnread(row(1, { last_activity_at: '2026-11-20T10:00:01Z' }), seen, null)).toBe(true)
    expect(isUnread(row(1, { state: 'ended', last_activity_at: '2026-11-20T10:05:00Z' }), seen, null)).toBe(true)
    expect(isUnread(row(1, { last_activity_at: '2026-11-20T10:00:00Z' }), seen, null)).toBe(false)
    // Its own mark wins over `since`.
    expect(isUnread(row(2, { last_activity_at: '2026-11-20T10:30:00Z' }), seen, null)).toBe(false)
    expect(isUnread(row(2, { last_activity_at: '2026-11-20T11:00:01Z' }), seen, null)).toBe(true)
    // Times compare as instants, whatever offset they are written in.
    expect(isUnread(row(1, { last_activity_at: '2026-11-20T11:00:00+02:00' }), seen, null)).toBe(false)
  })

  it('a running or needs-input session is never unread', () => {
    const seen = seenAt('2026-11-20T09:00:00Z')
    for (const state of ['running', 'needs_input', 'starting'] as const) {
      expect(isUnread(row(1, { state }), seen, null)).toBe(false)
    }
  })

  it('the current session is never unread', () => {
    const seen = seenAt('2026-11-20T09:00:00Z')
    expect(isUnread(row(7), seen, 7)).toBe(false)
    expect(isUnread(row(7), seen, 8)).toBe(true)
  })

  it('an archived session is never unread', () => {
    const seen = seenAt('2026-11-20T09:00:00Z')
    expect(isUnread(row(1, { state: 'ended', archived_at: '2026-11-20T10:01:00Z' }), seen, null)).toBe(false)
  })

  it('markSeen moves one session forward only', () => {
    store.set('wm.seen', JSON.stringify(seenAt('2026-11-20T09:00:00Z')))
    markSeen(5, '2026-11-20T10:00:00Z')
    expect(stored().ids['5']).toBe('2026-11-20T10:00:00Z')
    markSeen(5, '2026-11-20T09:30:00Z')
    expect(stored().ids['5']).toBe('2026-11-20T10:00:00Z')
    // Older than `since`: already read, nothing to keep.
    markSeen(6, '2026-11-20T08:00:00Z')
    expect(stored().ids['6']).toBeUndefined()
  })

  it('keeps only the 500 newest ids', () => {
    expect(MAX_SEEN_IDS).toBe(500)
    store.set('wm.seen', JSON.stringify(seenAt('2026-01-01T00:00:00Z')))
    const base = Date.UTC(2026, 10, 20)
    for (let i = 1; i <= 505; i++) markSeen(i, new Date(base + i * 1000).toISOString())
    const ids = stored().ids
    expect(Object.keys(ids)).toHaveLength(500)
    expect(ids['1']).toBeUndefined()
    expect(ids['5']).toBeUndefined()
    expect(ids['6']).toBeDefined()
    expect(ids['505']).toBeDefined()
  })

  it('mark all read moves since to the newest row and clears the ids', () => {
    store.set('wm.seen', JSON.stringify(seenAt('2026-11-20T09:00:00Z', { 3: '2026-11-20T09:30:00Z' })))
    const rows = [row(1, { last_activity_at: '2026-11-20T10:00:00Z' }), row(2, { last_activity_at: '2026-11-20T11:00:00Z' })]
    expect(rows.every((r) => isUnread(r, loadSeen(rows), null))).toBe(true)
    markAllRead(rows)
    expect(stored()).toEqual(seenAt('2026-11-20T11:00:00Z'))
    expect(rows.some((r) => isUnread(r, loadSeen(rows), null))).toBe(false)
  })

  it('mark all read in a filtered list never un-reads a session read elsewhere', () => {
    // Session 7 ended at 12:05 and was read; the active list's newest row is 11:40.
    store.set('wm.seen', JSON.stringify(seenAt('2026-11-20T09:00:00Z', { 7: '2026-11-20T12:05:00Z' })))
    const active = [row(1, { last_activity_at: '2026-11-20T11:40:00Z' })]
    markAllRead(active)
    const ended7 = row(7, { state: 'ended', last_activity_at: '2026-11-20T12:05:00Z' })
    expect(isUnread(ended7, loadSeen([ended7]), null)).toBe(false)
    expect(isUnread(active[0], loadSeen(active), null)).toBe(false)
    expect(stored().ids).toEqual({})
  })

  it('storage that throws leaves nothing unread', () => {
    const denied = () => { throw new Error('denied') }
    vi.stubGlobal('localStorage', { getItem: denied, setItem: denied, removeItem: denied })
    const rows = [row(1, { last_activity_at: '2026-11-20T10:00:00Z' }), row(2, { last_activity_at: '2026-11-20T11:00:00Z' })]
    markSeen(1, '2026-11-20T10:00:00Z')
    expect(rows.some((r) => isUnread(r, loadSeen(rows), null))).toBe(false)
  })

  it('useSeen reads again when this tab or another one writes', () => {
    store.set('wm.seen', JSON.stringify(seenAt('2026-11-20T09:00:00Z')))
    const rows = [row(1, { last_activity_at: '2026-11-20T10:00:00Z' })]
    const { result } = renderHook(() => useSeen(rows))
    expect(isUnread(rows[0], result.current, null)).toBe(true)
    act(() => markSeen(1, '2026-11-20T10:00:00Z'))
    expect(isUnread(rows[0], result.current, null)).toBe(false)

    store.set('wm.seen', JSON.stringify(seenAt('2026-11-20T09:00:00Z')))
    act(() => { window.dispatchEvent(new StorageEvent('storage', { key: 'wm.seen' })) })
    expect(isUnread(rows[0], result.current, null)).toBe(true)
  })
})
