import { useCallback, useSyncExternalStore } from 'react'

/** The list for `query`, or null where the browser has no `matchMedia` or
 *  refuses the query. Null reads as "does not match": every caller asks about a
 *  layout it can do without, so the safe answer is the narrow one. */
function list(query: string): MediaQueryList | null {
  try {
    return window.matchMedia?.(query) ?? null
  } catch {
    return null
  }
}

/** Whether `query` matches now, re-rendering when that changes.
 *
 *  Layout belongs to CSS; this is for the few places where the element itself
 *  differs by width (a sheet on a phone, a column on a desktop). False when
 *  `matchMedia` is missing or throws. */
export function useMediaQuery(query: string): boolean {
  const subscribe = useCallback((onChange: () => void) => {
    const mql = list(query)
    if (!mql) return () => {}
    mql.addEventListener('change', onChange)
    return () => mql.removeEventListener('change', onChange)
  }, [query])
  return useSyncExternalStore(subscribe, () => list(query)?.matches ?? false, () => false)
}
