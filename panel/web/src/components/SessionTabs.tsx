import { useSyncExternalStore } from 'react'

/** The Session screen's tabs, reachable from outside its frame (spec P6, P7):
 *  Session info's "Changes" item (F13) and the palette's Changes action (F14),
 *  which is mounted beside the routes and not inside the frame. The open
 *  Session frame registers here; with no session on screen the hook answers
 *  null. `openTab` switches and remembers the tab as a click on it does; a
 *  tab not in `available` (Changes below agent 0.4.0, Terminal for an ended
 *  or external session) is ignored. */
export type SessionTab = 'chat' | 'terminal' | 'changes'

export type SessionTabs = {
  tab: SessionTab
  available: SessionTab[]
  openTab(tab: SessionTab): void
}

let current: SessionTabs | null = null
const listeners = new Set<() => void>()

const subscribe = (cb: () => void) => {
  listeners.add(cb)
  return () => { listeners.delete(cb) }
}

/** For the Session frame only: what it shows now, or null as it goes. */
export function publishSessionTabs(tabs: SessionTabs | null): void {
  current = tabs
  for (const cb of [...listeners]) cb()
}

export function useSessionTabs(): SessionTabs | null {
  return useSyncExternalStore(subscribe, () => current, () => null)
}
