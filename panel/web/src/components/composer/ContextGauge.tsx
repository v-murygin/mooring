// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/AgentInput.tsx (MIT)

import { contextWindow } from '@/lib/contextWindow'
import { toneText } from '@/lib/tone'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { cn } from '@/lib/utils'

/** "You must act" bands, as the usage meter's: calm under 70, warn from 70,
 *  bad from 90. Calm is the muted ink, never a colour, and never orange. */
type Band = 'calm' | 'warn' | 'bad'

const BAND_TEXT: Record<Band, string> = {
  calm: 'text-muted-foreground',
  warn: toneText.warn,
  bad: toneText.bad,
}

const SIZE = 16
const STROKE = 2.5
const RADIUS = (SIZE - STROKE) / 2
const CIRCUMFERENCE = 2 * Math.PI * RADIUS

function band(pct: number): Band {
  if (pct >= 90) return 'bad'
  if (pct >= 70) return 'warn'
  return 'calm'
}

/** 124000 -> "124k", 1000000 -> "1M". */
function tokens(n: number): string {
  if (n >= 1_000_000) return `${Number((n / 1_000_000).toFixed(1))}M`
  if (n >= 1000) return `${Math.round(n / 1000)}k`
  return String(n)
}

/** How full the context window is (Happy's ContextGaugeIcon): a 16px
 *  ring, the percentage beside it from md, and the whole sentence for a
 *  reader and as the title. An estimate: the last reply's input, read from
 *  the transcript. Nothing at all while the tokens are unknown (no reply yet,
 *  or just compacted), and below md nothing while it is calm: a short arc
 *  there reads as one more spinner, and the chips need the room. */
export function ContextGauge({ tokens: used, liveModel, rowModel }: {
  tokens: number | null
  liveModel: string | null
  rowModel: string | null
}) {
  const wide = useMediaQuery('(min-width: 768px)')
  if (used === null) return null
  const size = contextWindow(liveModel, rowModel)
  const pct = Math.min(100, Math.max(0, Math.round((used / size) * 100)))
  const level = band(pct)
  if (level === 'calm' && !wide) return null
  const text = `Context about ${pct}% used (${tokens(used)} of ${tokens(size)} tokens, estimate)`
  return (
    <span
      title={text}
      data-band={level}
      className={cn('inline-flex shrink-0 items-center gap-1 px-1', BAND_TEXT[level])}
    >
      <svg
        aria-hidden="true"
        width={SIZE}
        height={SIZE}
        viewBox={`0 0 ${SIZE} ${SIZE}`}
        className="shrink-0 -rotate-90"
      >
        <circle cx={SIZE / 2} cy={SIZE / 2} r={RADIUS} fill="none" strokeWidth={STROKE} className="stroke-border" />
        <circle
          cx={SIZE / 2}
          cy={SIZE / 2}
          r={RADIUS}
          fill="none"
          stroke="currentColor"
          strokeWidth={STROKE}
          strokeLinecap="round"
          strokeDasharray={CIRCUMFERENCE}
          strokeDashoffset={CIRCUMFERENCE * (1 - pct / 100)}
        />
      </svg>
      <span aria-hidden="true" className="num hidden text-caption md:inline">{pct}%</span>
      <span className="sr-only">{text}</span>
    </span>
  )
}
