import type { LucideIcon } from 'lucide-react'

import { Lamp, type LampMotion } from '@/components/Lamp'
import { cn } from '@/lib/utils'
import { toneChip, type Tone } from '@/lib/tone'

/** One concept, one drawing: a short state word in a tinted pill, led by a lamp
 *  or by an icon.
 *
 *  The lamp or icon is decoration and is `aria-hidden`; the LABEL carries the
 *  meaning. That is the only way `bad` and `warn` are separable: they measure
 *  2.2 dE2000 apart under deuteranopia in light, which is the same colour. So a
 *  bad or a warn without a word beside it is drawn wrong.
 *
 *  The label is a VALUE the machine reported and never a sentence the panel
 *  wrote: a session state, a machine's `online` / `offline`, a command's
 *  `failed`. A chip is the drawing for "this is the word core put in the row", so
 *  a clause in the same pill makes the panel's commentary and the machine's value
 *  indistinguishable. A clause goes in a plain toned span beside the chip -
 *  `<span className={toneText.warn}>no heartbeat for 3 min</span>`.
 *
 *  THE PILL CARRIES ITS OWN `--surface` BACKING: the tint is drawn on an inner
 *  span over a `bg-surface` shell, so the text-on-tint pair is the one DESIGN.md
 *  2.2 measured (over surface, >= 4.85:1 dark) wherever the chip lands. Composited
 *  straight onto `--raised` (a sheet, a dialog, the dock) the dark /15 tint
 *  measures 4.32:1 for bad, and onto a well it is thinner still.
 *
 *  `glyph` is the old text mark, kept only while Health and Machines still pass
 *  one; it goes once they pass `icon`. */
export function StateChip({
  label, tone, icon: Icon, glyph, motion, hollow, 'data-state': state,
}: {
  label: string
  tone: Tone
  icon?: LucideIcon
  glyph?: string
  motion?: LampMotion
  hollow?: boolean
  'data-state'?: string
}) {
  return (
    <span data-state={state} className="inline-flex shrink-0 rounded-full bg-surface">
      <span
        className={cn(
          'inline-flex h-6 items-center gap-1.5 whitespace-nowrap rounded-full px-2 text-caption font-medium',
          toneChip[tone],
        )}
      >
        {Icon ? (
          <Icon aria-hidden="true" strokeWidth={1.75} className="size-3.5 shrink-0" />
        ) : glyph ? (
          <span aria-hidden="true">{glyph}</span>
        ) : (
          <Lamp tone={tone} motion={motion} hollow={hollow} />
        )}
        <span>{label}</span>
      </span>
    </span>
  )
}
