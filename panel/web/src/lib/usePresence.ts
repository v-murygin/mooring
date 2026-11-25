import { useEffect } from 'react'

import type { SessionSocket } from '@/lib/sessionSocket'

/** Input older than this is an owner who looked away: the session is no longer watched. */
export const IDLE_MS = 2 * 60_000
/** While active, the state is said again this often; the relay counts it for 40 s. */
export const HEARTBEAT_MS = 15_000

const INPUT_EVENTS = ['pointerdown', 'pointermove', 'keydown', 'touchstart', 'wheel', 'scroll'] as const

/** Tells the relay, on this screen's socket, whether the owner is watching the session:
 *  the tab is visible and had a pointer, key, touch or scroll in the last IDLE_MS. While
 *  it is watched, the session's own notices arrive without sound and are not pushed.
 *  Said on mount (the socket repeats it on every open), on every change - visibility,
 *  input after idle, the idle timeout, leaving the page - and every HEARTBEAT_MS while
 *  active. Opening the screen counts as input. */
export function usePresence(socket: SessionSocket | null) {
  useEffect(() => {
    if (!socket) return
    let lastInput = Date.now()
    let sent: boolean | undefined
    let idleTimer: number | undefined

    const active = () => document.visibilityState === 'visible' && Date.now() - lastInput < IDLE_MS
    const say = (value: boolean) => {
      sent = value
      socket.setPresence(value)
    }
    const report = () => {
      const now = active()
      if (now !== sent) say(now)
    }
    // One timer at a time, re-armed for what is left when input came meanwhile:
    // a pointermove costs one assignment, not a timer.
    const armIdle = () => {
      if (idleTimer !== undefined) return
      idleTimer = window.setTimeout(() => {
        idleTimer = undefined
        if (Date.now() - lastInput < IDLE_MS) armIdle()
        else report()
      }, Math.max(0, lastInput + IDLE_MS - Date.now()))
    }
    const onInput = () => {
      lastInput = Date.now()
      armIdle()
      if (sent !== true) report()
    }
    const onVisibility = () => report()
    const onPageHide = () => say(false)
    const heartbeat = window.setInterval(() => {
      if (active()) say(true)
      else report()
    }, HEARTBEAT_MS)

    for (const name of INPUT_EVENTS) {
      window.addEventListener(name, onInput, { capture: true, passive: true })
    }
    document.addEventListener('visibilitychange', onVisibility)
    window.addEventListener('pagehide', onPageHide)
    report()
    armIdle()
    return () => {
      for (const name of INPUT_EVENTS) window.removeEventListener(name, onInput, { capture: true })
      document.removeEventListener('visibilitychange', onVisibility)
      window.removeEventListener('pagehide', onPageHide)
      window.clearInterval(heartbeat)
      window.clearTimeout(idleTimer)
      say(false)
    }
  }, [socket])
}
