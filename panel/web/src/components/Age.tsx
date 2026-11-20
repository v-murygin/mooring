import { durationLabel } from '@/lib/age'
import { cn } from '@/lib/utils'
import { toneText } from '@/lib/tone'

/** Time since a task's last ledger event.
 *
 *  This is what makes an empty column mean something: state/tick.hold, a
 *  sleeping Mac and a genuinely free queue otherwise render as the same calm
 *  board. Past the warning threshold a "running" task is not progress.
 *
 *  A `<time>`, so the exact instant is in the DOM for anything that reads it -
 *  but NOT a `title`: a title is unreachable on touch, and the stated reader is
 *  usually on a phone. Where correlating with a log line actually matters -
 *  Health's beat line, the locks table - the screen renders the absolute time
 *  visibly beside this instead.
 *
 *  `machine` so a column of durations lines up, and the "Xh Ym" shape stays:
 *  Intl.RelativeTimeFormat would say "2 hours ago" where the reader is counting
 *  minutes against a threshold. */
export function Age({ iso, warnAfterMin }: { iso: string | null; warnAfterMin?: number }) {
  // A missing timestamp is a placeholder, not a fact - the one thing the subtle
  // token exists for.
  if (!iso) return <span className="text-subtle">-</span>
  const minutes = Math.max(0, Math.floor((Date.now() - Date.parse(iso)) / 60000))
  const label = durationLabel(minutes)
  const warn = warnAfterMin !== undefined && minutes >= warnAfterMin
  return (
    <time dateTime={iso} className={cn('machine', warn ? toneText.warn : 'text-muted-foreground')}>
      {label}
    </time>
  )
}
