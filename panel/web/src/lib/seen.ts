import { useEffect, useMemo, useState } from 'react'

import type { SessionRow } from '@/api/sessions'
import { readJson, writeJson } from '@/lib/storage'

/** What this browser has read (spec P1), in `wm.seen`: `ids` maps a session
 *  id to the newest `last_activity_at` seen while it was open, `since` covers
 *  every session not in `ids`. Both are core's times, never this browser's
 *  clock, so a skewed clock cannot mark everything unread. */
export type Seen = { v: 1; since: string; ids: Record<string, string> }

const KEY = 'wm.seen'
/** Only the 500 newest ids are kept. */
export const MAX_SEEN_IDS = 500
/** Said in this tab when it writes `wm.seen`: the `storage` event reaches
 *  only the other tabs. */
const CHANGED = 'wm-seen-changed'

/** Core's times as instants: two ISO strings with different offsets or
 *  precision do not compare as text. Unreadable is the far past. */
const at = (iso: string | null | undefined) => {
  const t = iso ? Date.parse(iso) : NaN
  return Number.isNaN(t) ? -Infinity : t
}

function newest(rows: SessionRow[]): string | null {
  let best: string | null = null
  for (const row of rows) {
    if (row.last_activity_at && at(row.last_activity_at) > at(best)) best = row.last_activity_at
  }
  return best
}

function stored(): Seen | null {
  const raw = readJson<unknown>(KEY, null)
  if (!raw || typeof raw !== 'object') return null
  const s = raw as Partial<Seen>
  if (s.v !== 1 || typeof s.since !== 'string' || !s.ids || typeof s.ids !== 'object') return null
  const ids: Record<string, string> = {}
  for (const [id, iso] of Object.entries(s.ids)) if (typeof iso === 'string') ids[id] = iso
  return { v: 1, since: s.since, ids }
}

function save(seen: Seen): void {
  writeJson(KEY, seen)
  window.dispatchEvent(new Event(CHANGED))
}

function trim(ids: Record<string, string>): Record<string, string> {
  const entries = Object.entries(ids)
  if (entries.length <= MAX_SEEN_IDS) return ids
  entries.sort((a, b) => at(b[1]) - at(a[1]))
  return Object.fromEntries(entries.slice(0, MAX_SEEN_IDS))
}

/** The stored marks. On a first run (no key) `since` is the newest activity
 *  in `rows`, so an existing list starts all read, and that is written; with
 *  no rows to read a time from yet, nothing is written and nothing is unread.
 *  A blocked storage never stores, so it seeds again each time: nothing is
 *  ever unread there. */
export function loadSeen(rows: SessionRow[]): Seen {
  const have = stored()
  if (have) return have
  const since = newest(rows)
  if (since === null) return { v: 1, since: new Date().toISOString(), ids: {} }
  const seen: Seen = { v: 1, since, ids: {} }
  writeJson(KEY, seen)
  return seen
}

/** The open session is read up to `lastActivity` (core's time). Before the
 *  first run has seeded `since` from a list there is nothing to mark: that
 *  seed covers this session too, and seeding from this one session alone
 *  would make every busier one unread. */
export function markSeen(id: number, lastActivity: string): void {
  const have = stored()
  if (!have) return
  const key = String(id)
  if (at(lastActivity) <= at(have.ids[key] ?? have.since)) return
  save({ ...have, ids: trim({ ...have.ids, [key]: lastActivity }) })
}

/** Everything in `rows` is read: `since` moves to the newest of their
 *  activity, the stored `since` and every per-session mark, and the marks go.
 *  The marks count because `rows` may be a filtered list: a session read
 *  elsewhere, newer than anything shown, must stay read. */
export function markAllRead(rows: SessionRow[]): void {
  const have = stored()
  let since = newest(rows)
  for (const iso of have ? [have.since, ...Object.values(have.ids)] : []) {
    if (at(iso) > at(since)) since = iso
  }
  save({ v: 1, since: since ?? new Date().toISOString(), ids: {} })
}

/** Spec P1's rule. A working session is not unread (it shimmers), a waiting
 *  one is orange, the open one and an archived one never are. */
export function isUnread(row: SessionRow, seen: Seen, currentId: number | null): boolean {
  return row.id !== currentId
    && (row.state === 'idle' || row.state === 'ended')
    && !row.archived_at
    && row.last_activity_at != null
    && at(row.last_activity_at) > at(seen.ids[String(row.id)] ?? seen.since)
}

/** `loadSeen(rows)`, read again whenever this tab or another one writes it. */
export function useSeen(rows: SessionRow[]): Seen {
  const [version, setVersion] = useState(0)
  useEffect(() => {
    const bump = () => setVersion((v) => v + 1)
    const onStorage = (e: StorageEvent) => { if (e.key === KEY || e.key === null) bump() }
    window.addEventListener('storage', onStorage)
    window.addEventListener(CHANGED, bump)
    return () => {
      window.removeEventListener('storage', onStorage)
      window.removeEventListener(CHANGED, bump)
    }
  }, [])
  return useMemo(() => {
    void version // a write anywhere bumps it, and the read runs again
    return loadSeen(rows)
  }, [rows, version])
}
