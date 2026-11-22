import { listSessions, type SessionRow } from '@/api/sessions'

/** The palette's session list: fetched when it opens, kept for 15 s (spec P7).
 *  Archived rows are left out. */
const CACHE_MS = 15_000
let cache: { at: number; rows: SessionRow[] } | null = null

export async function sessionsForPalette(): Promise<SessionRow[]> {
  if (cache && Date.now() - cache.at < CACHE_MS) return cache.rows
  const rows = (await listSessions({ view: 'all' })).filter((r) => !r.archived_at)
  cache = { at: Date.now(), rows }
  return rows
}

/** After a change (an archive, a fork) the next open reads again. */
export function dropPaletteSessions(): void {
  cache = null
}
