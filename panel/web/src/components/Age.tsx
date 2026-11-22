import { durationLabel, secondsLabel } from '@/lib/age'
import { cn } from '@/lib/utils'
import { toneText } from '@/lib/tone'

/** Time since a value last changed (a session's last activity, a machine's last
 *  heartbeat): what tells a quiet screen from a stuck one. A `<time>`, never a `title`
 *  (unreachable on touch). Tabular sans, "Xh Ym" rather than relative words; `seconds`
 *  counts whole seconds under a minute, for a heartbeat. */
export function Age({ iso, warnAfterMin, seconds = false }: {
  iso: string | null
  warnAfterMin?: number
  seconds?: boolean
}) {
  // A missing timestamp is a placeholder, not a fact - but still a word on
  // screen, so muted (subtle is decoration only, DESIGN.md 2.3).
  if (!iso) return <span className="text-muted-foreground">-</span>
  const elapsed = Math.max(0, (Date.now() - Date.parse(iso)) / 1000)
  const minutes = Math.floor(elapsed / 60)
  const label = seconds ? secondsLabel(Math.floor(elapsed)) : durationLabel(minutes)
  const warn = warnAfterMin !== undefined && minutes >= warnAfterMin
  return (
    <time dateTime={iso} className={cn('num', warn ? toneText.warn : 'text-muted-foreground')}>
      {label}
    </time>
  )
}
