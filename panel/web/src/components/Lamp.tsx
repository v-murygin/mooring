// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/StatusDot.tsx (MIT)

import { cn } from '@/lib/utils'
import { toneDot, toneText, type Tone } from '@/lib/tone'

export type LampMotion = 'breathe' | 'ping' | 'none'

const SIZE = { sm: 'size-1.5', md: 'size-2.5', lg: 'size-3' } as const

/** A session's state as a dot (DESIGN.md, the lamp): Happy's StatusDot.
 *
 *  Decoration only, always `aria-hidden`: a lamp sits beside the word that
 *  carries the state, and `bad` and `warn` are told apart by that word, never by
 *  the colour.
 *
 *  - `breathe` (starting, running) pulses the dot's opacity 1 -> 0.3, Happy's
 *    1s pulse. Under reduced motion it is a still, solid dot.
 *  - `ping` is one scale pulse when a session arrives at needs input, drawn on
 *    a copy of the dot underneath, so the dot itself never moves.
 *  - `hollow` (ended, machine offline) is a ring in the tone and no fill:
 *    `ring-current` takes the tone from `toneText`, so the ring needs no
 *    colour map of its own.
 *  - `faded` draws it at half strength: Happy's disconnected dot, for a
 *    session whose Mac went silent - its last state is a stale reading.
 *
 *  Three sizes: `sm` beside a word, `md` in a header, `lg` in a list row where
 *  the dot replaces the timestamp. */
export function Lamp({ tone, motion = 'none', hollow = false, faded = false, size = 'sm' }: {
  tone: Tone
  motion?: LampMotion
  hollow?: boolean
  faded?: boolean
  size?: 'sm' | 'md' | 'lg'
}) {
  return (
    <span
      aria-hidden="true"
      data-lamp={tone}
      data-faded={faded || undefined}
      className={cn('relative inline-flex shrink-0', SIZE[size], faded && 'opacity-50')}
    >
      {motion === 'ping' && (
        <span className={cn('absolute inset-0 rounded-full animate-lamp-ping motion-reduce:animate-none', toneDot[tone])} />
      )}
      <span
        className={cn(
          'relative size-full rounded-full',
          hollow ? cn('ring-1 ring-inset ring-current', toneText[tone]) : toneDot[tone],
          motion === 'breathe' && 'animate-pulse-dot motion-reduce:animate-none',
        )}
      />
    </span>
  )
}
