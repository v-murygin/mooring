import type { LucideIcon } from 'lucide-react'

import { Lamp, type LampMotion } from '@/components/Lamp'
import { cn } from '@/lib/utils'
import { toneText, type Tone } from '@/lib/tone'

/** One concept, one drawing: a short state word in its tone, led by a dot or
 *  by an icon - Happy's header subtitle (`o needs input`), with no pill fill.
 *
 *  The lamp or icon is decoration and is `aria-hidden`; the LABEL carries the
 *  meaning. That is the only way `bad` and `warn` are separable: they measure
 *  2.2 dE2000 apart under deuteranopia in light, which is the same colour. So a
 *  bad or a warn without a word beside it is drawn wrong.
 *
 *  The label is a VALUE the machine reported and never a sentence the panel
 *  wrote: a session state, a machine's `online` / `offline`, a command's
 *  `failed`. A chip is the drawing for "this is the word core put in the row", so
 *  a clause in the same chip makes the panel's commentary and the machine's
 *  value indistinguishable. A clause goes in a plain toned span beside the chip -
 *  `<span className={toneText.warn}>no heartbeat for 3 min</span>`.
 *
 *  The word is status text straight on the plane under it, measured on ground,
 *  sidebar and card (every status colour >= 4.66:1, DESIGN.md 2.2). Never on
 *  `--well` - and `--raised` in dark is the well's colour, so on a floating
 *  layer the chip sits on a `--surface` element inside it. The raw value sits
 *  on the outer span (`data-state`); the inner span carries the tone. */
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
