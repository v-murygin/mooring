import { createContext, useContext, useSyncExternalStore } from 'react'

/** Whether the session is running. A running tool row counts its seconds only then: a
 *  call that never got its result, in a session that went idle or ended, would count
 *  up for ever. */
export const SessionRunningContext = createContext(false)

export const useSessionRunning = (): boolean => useContext(SessionRunningContext)

// One 1 s tick shared by every counting row, alive only while one is drawn.
const TICK_MS = 1000
let now = Date.now()
let timer: number | null = null
const listeners = new Set<() => void>()

function subscribe(cb: () => void): () => void {
  listeners.add(cb)
  if (timer === null) {
    now = Date.now()
    timer = window.setInterval(() => {
      now = Date.now()
      for (const listener of [...listeners]) listener()
    }, TICK_MS)
    cb()
  }
  return () => {
    listeners.delete(cb)
    if (listeners.size === 0 && timer !== null) {
      window.clearInterval(timer)
      timer = null
    }
  }
}

/** With no tick running, the time of the last one is stale: the first render of a row
 *  mounted later reads the time now. Within a tick it stays one value, so React's repeated
 *  reads in one render agree. */
function snapshot(): number {
  if (timer === null && Date.now() - now >= TICK_MS) now = Date.now()
  return now
}

/** The time now, moving once a second while a caller is mounted. */
export function useNow(): number {
  return useSyncExternalStore(subscribe, snapshot, snapshot)
}

/** A tool's or a subagent's run time, as the rows print it. */
export function formatDuration(ms: number): string {
  if (ms < 1000) return `${ms}ms`
  // Rounded before it is split, so 59.96 s reads "1m 0s", never "60.0s" or "1m 60s".
  const tenths = Math.round(ms / 100)
  if (tenths < 600) return `${(tenths / 10).toFixed(1)}s`
  const seconds = Math.round(ms / 1000)
  return `${Math.floor(seconds / 60)}m ${seconds % 60}s`
}
