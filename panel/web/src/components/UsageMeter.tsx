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

/** One usage window of one account: a label, a 6px track with a fill, and the
 *  number as text beside it (so "12%" stays findable and readable by itself).
 *  `pct` is cswap's raw value, or null when there is no report for the window. */
export function UsageMeter({ label, pct }: { label: string; pct: number | null }) {
  const known = pct !== null && Number.isFinite(pct)
  const value = known ? Math.min(100, Math.max(0, Math.round(pct))) : 0
  const band = usageBand(value)
  return (
    <div className="flex min-w-0 items-center gap-2">
      <span className="w-7 shrink-0 text-caption text-muted-foreground">{label}</span>
      {known ? (
        <div
          role="meter"
          aria-label={`${label} usage`}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={value}
          aria-valuetext={`${value}%${SPOKEN[band]}`}
          data-band={band}
          className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-well"
        >
          <div className={cn('h-full rounded-full', FILL[band])} style={{ width: `${value}%` }} />
        </div>
      ) : (
        <div aria-hidden="true" className="h-1.5 min-w-0 flex-1 rounded-full bg-well" />
      )}
      <span className="num w-10 shrink-0 text-right text-meta">
        {known ? `${value}%` : <span className="text-subtle">-</span>}
      </span>
    </div>
  )
}
