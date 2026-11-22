import type { LucideIcon } from 'lucide-react'

import { Lamp, type LampMotion } from '@/components/Lamp'
import { cn } from '@/lib/utils'
import { toneText, type Tone } from '@/lib/tone'

/** A short state word in its tone, led by a dot or an icon (Happy's header subtitle). The
 *  lamp is `aria-hidden` and the LABEL carries the meaning: `bad` and `warn` are the same
 *  colour under deuteranopia. The label is a VALUE core reported, never a panel sentence
 *  (a clause goes in a toned span beside it). Never on `--well`; `data-state` holds the raw
 *  value. */
export function StateChip({
  label, tone, icon: Icon, motion, hollow, faded, 'data-state': state,
}: {
  label: string
  tone: Tone
  icon?: LucideIcon
  motion?: LampMotion
  hollow?: boolean
  faded?: boolean
  'data-state'?: string
}) {
  return (
    <span data-state={state} className="inline-flex min-w-0 shrink-0">
      <span
        className={cn(
          'inline-flex items-center gap-1.5 whitespace-nowrap text-meta font-medium',
          toneText[tone],
        )}
      >
        {Icon ? (
          <Icon aria-hidden="true" strokeWidth={1.75} className="size-3.5 shrink-0" />
        ) : (
          <Lamp tone={tone} motion={motion} hollow={hollow} faded={faded} />
        )}
        <span>{label}</span>
      </span>
    </span>
  )
}
