// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/usage/UsageBar.tsx (MIT)

import { cn } from '@/lib/utils'
import { toneFill } from '@/lib/tone'

/** The bands are "you must act" bands, not a gradient: calm under 70, warn from
 *  70, bad from 90. The calm band is the ink, not a colour, so a screen of
 *  healthy accounts is not a screen of green bars. */
type UsageBand = 'calm' | 'warn' | 'bad'

function usageBand(pct: number): UsageBand {
  if (pct >= 90) return 'bad'
  if (pct >= 70) return 'warn'
  return 'calm'
}

const FILL: Record<UsageBand, string> = {
  calm: 'bg-foreground/70',
  warn: toneFill.warn,
  bad: toneFill.bad,
}

// Colour is never the only signal: the band is also in the meter's spoken value.
const SPOKEN: Record<UsageBand, string> = {
  calm: '',
  warn: ', getting high',
  bad: ', nearly used up',
}

/** One usage window of one account, Happy's compact UsageBar: the label and the
 *  number on one line (so "12%" stays findable and readable by itself), a 4px
 *  track under them. `pct` is the account's raw value (any agent's), or null when there is no
 *  report for the window - then the track is empty and the number is a dash.
 *
 *  The track is `--border`, Happy's divider colour: `--well` on the `--card`
 *  the meter sits on is too close to see where an empty track ends. */
export function UsageMeter({ label, pct }: { label: string; pct: number | null }) {
  const known = pct !== null && Number.isFinite(pct)
  const value = known ? Math.min(100, Math.max(0, Math.round(pct))) : 0
  const band = usageBand(value)
  return (
    <div className="flex min-w-0 flex-col gap-1">
      <div className="flex items-baseline justify-between gap-2 text-caption">
        <span className="text-muted-foreground">{label}</span>
        <span className={cn('num', known ? 'text-foreground' : 'text-muted-foreground')}>
          {known ? `${value}%` : '-'}
        </span>
      </div>
      {known ? (
        <div
          role="meter"
          aria-label={`${label} usage`}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={value}
          aria-valuetext={`${value}%${SPOKEN[band]}`}
          data-band={band}
          className="h-1 min-w-0 overflow-hidden rounded-full bg-border"
        >
          <div className={cn('h-full rounded-full', FILL[band])} style={{ width: `${value}%` }} />
        </div>
      ) : (
        <div aria-hidden="true" className="h-1 min-w-0 rounded-full bg-border" />
      )}
    </div>
  )
}
