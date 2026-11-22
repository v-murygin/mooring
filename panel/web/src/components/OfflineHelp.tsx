import type { Machine } from '@/api/machines'
import { Notice } from '@/components/Notice'

/** What to check when a Mac is offline, with the exact commands (spec P12):
 *  `inline` in a page (New session, the machine's detail), `sheet` from the
 *  dock's "Mac offline" line, where it draws its own "What to check" trigger.
 *
 *  Until F14 fills it, `inline` is the short notice New session always showed
 *  (it lives here so the help replaces it, never repeats it) and `sheet`
 *  renders nothing. */
export function OfflineHelp({ machine, variant }: { machine: Machine; variant: 'inline' | 'sheet' }) {
  if (variant === 'sheet') return null
  return (
    <Notice tone="warn">
      {machine.name} is offline, so a session cannot start there. Wake that Mac and check that its
      agent is running, or choose another machine.
    </Notice>
  )
}
