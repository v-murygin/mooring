import { useCallback, useEffect, useRef, useState } from 'react'

const INTERVAL_MS = 15_000        // the tick runs every 600s; nothing changes sub-minute
const STALE_AFTER_MS = 45_000

export function usePoll<T>(fn: () => Promise<T>, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState<Error | null>(null)
  const [fetchedAt, setFetchedAt] = useState<number>(0)
  const [now, setNow] = useState<number>(Date.now())
  const alive = useRef(true)

  const refresh = useCallback(async () => {
    try {
      const next = await fn()
      if (!alive.current) return
      setData(next)
      setError(null)
      setFetchedAt(Date.now())
    } catch (err) {
      if (alive.current) setError(err as Error)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)

  useEffect(() => {
    alive.current = true
    refresh()
    // visibilityState, not focus: a panel on a second monitor is visible and
    // unfocused, and must keep polling.
    const tick = () => { if (document.visibilityState === 'visible') refresh() }
    const timer = window.setInterval(tick, INTERVAL_MS)
    const clock = window.setInterval(() => setNow(Date.now()), 1000)
    document.addEventListener('visibilitychange', tick)
    return () => {
      alive.current = false
      window.clearInterval(timer)
      window.clearInterval(clock)
      document.removeEventListener('visibilitychange', tick)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)

  const ageMs = fetchedAt ? now - fetchedAt : 0
  // Keep the data on screen and mark it, rather than blanking on every tab
  // switch - but never let an old board read as current.
  return { data, error, stale: !!error || ageMs > STALE_AFTER_MS, ageMs, refresh }
}
