import { useSyncExternalStore } from 'react'

/** The mode the Mac acked for a mode chip pick, per session for the tab's life, so a
 *  remount of the composer (a reload aside) keeps it. Shift+Tab writes no transcript
 *  line, so until the transcript's mode moves only the ack says where the pane is.
 *  `generation` and `seen` say what it was acked against: a restart, or a newer mode in
 *  the transcript, ends it. */
export type HeldMode = { mode: string; generation: number; seen: string }

const held = new Map<number, HeldMode>()
const listeners = new Set<() => void>()

const subscribe = (cb: () => void) => {
  listeners.add(cb)
  return () => { listeners.delete(cb) }
}

export function useHeldMode(id: number): HeldMode | null {
  return useSyncExternalStore(subscribe, () => held.get(id) ?? null, () => null)
}

/** Holds `value` for the session, or forgets what it held (null). */
export function holdMode(id: number, value: HeldMode | null): void {
  if (value === null) held.delete(id)
  else held.set(id, value)
  for (const cb of [...listeners]) cb()
}
