import { cn } from '@/lib/utils'
import { toneFill, toneHalo, toneText, type Tone } from '@/lib/tone'

export type LampMotion = 'breathe' | 'ping' | 'none'

/** A session's state as a lamp on the switchboard (DESIGN.md, the lamp).
 *
 *  Decoration only, always `aria-hidden`: a lamp sits beside the word that
 *  carries the state, and `bad` and `warn` are told apart by that word, never by
 *  the colour.
 *
 *  Three layers, painted in DOM order: a still halo (a `blocked` lamp, and a ping
 *  that lands on one), the moving halo, then the dot on top. The moving halo's
 *  resting look is a still halo, so with `prefers-reduced-motion` (index.css cuts
 *  every animation) a running lamp is a still dot with a still halo, as the spec
 *  asks, and never a bare dot that looks idle.
 *
 *  Hollow is a ring in the tone and no fill: `ring-current` takes the tone from
 *  `toneText`, so the ring needs no colour map of its own. */
export function Lamp({ tone, motion = 'none', hollow = false, size = 'sm' }: {
  tone: Tone
  motion?: LampMotion
  hollow?: boolean
  size?: 'sm' | 'md'
}) {
  const stillHalo = tone === 'blocked' || motion === 'ping'
  return (
    <span
      aria-hidden="true"
      data-lamp={tone}
      className={cn('relative inline-flex shrink-0', size === 'sm' ? 'size-2' : 'size-2.5')}
    >
      {stillHalo && <span className={cn('absolute -inset-1 rounded-full', toneHalo[tone])} />}
      {motion === 'breathe' && (
        <span className={cn('absolute -inset-0.5 rounded-full animate-lamp-breathe', toneHalo[tone])} />
      )}
      {motion === 'ping' && (
        <span className={cn('absolute inset-0 rounded-full animate-lamp-ping', toneFill[tone])} />
      )}
      <span
        className={cn(
          'relative size-full rounded-full',
          hollow ? cn('ring-1 ring-inset ring-current', toneText[tone]) : toneFill[tone],
        )}
      />
    </span>
  )
}
