// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/StatusDot.tsx (MIT)

import { cn } from '@/lib/utils'
import { toneDot, toneText, type Tone } from '@/lib/tone'

export type LampMotion = 'breathe' | 'ping' | 'none'

const SIZE = { sm: 'size-1.5', md: 'size-2.5', lg: 'size-3' } as const

/** A session's state as a dot (Happy's StatusDot), always `aria-hidden` beside the word.
 *  `breathe` pulses (still under reduced motion), `ping` pulses once on a copy underneath,
 *  `hollow` is a ring in the tone (`ring-current`), `faded` is half strength for a silent
 *  Mac. Sizes: `sm` beside a word, `md` in a header, `lg` in a list row. */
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
