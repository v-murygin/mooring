import { cn } from '@/lib/utils'
import { toneChip, type Tone } from '@/lib/tone'

/** One concept, one drawing. A short state word in its status colour, outlined
 *  rather than filled - the fill is spent on the rail and nowhere else.
 *
 *  The glyph is decoration and is marked `aria-hidden`; the LABEL carries the
 *  meaning. That is not politeness, it is the only way `bad` and `warn` are
 *  separable: there is no pair of triplets that keeps both above 4.5:1, keeps
 *  warn recognisably amber, and separates them under deuteranopia in light -
 *  they measure 2.2 dE2000 apart, which is the same colour. So a bad or a warn
 *  without a word beside it is drawn wrong.
 *
 *  The label is a VALUE the machine reported and never a sentence the panel
 *  wrote: `passed`, `failed`, `open`, `superseded`, one of the eight task
 *  statuses, a severity, a scout source. A chip is the drawing for "this is the
 *  word core put in the row", so a seven-word clause in the same outlined
 *  pill makes the panel's commentary and the machine's value indistinguishable -
 *  and only one of the two is a string the reader can search a log for.
 *  A clause goes in a plain toned span beside the chip -
 *  `<span className={toneText.warn}>not dispatched</span>` - which is what
 *  Board.tsx already does for `parked`, `merge failed` and `gate refused`.
 *
 *  The chip shell is written here rather than taken from `ui/badge`: that file
 *  still carries the generated `variant` axis whose default is a SOLID pill, and
 *  `src/components/ui/` is not this layer's to edit. The class string is the one
 *  the design spec gives `badgeVariants`, so the drawing is the same either way.
 *  If the tone axis lands in `ui/badge`, this shell is what it should look like. */
export function StateChip({ label, tone, glyph }: {
  label: string
  tone: Tone
  glyph?: string
}) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-eyebrow font-medium',
        toneChip[tone],
      )}
    >
      {glyph ? <span aria-hidden="true">{glyph}</span> : null}
      <span>{label}</span>
    </span>
  )
}
