// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/entityColor.ts (MIT)

import { cn } from '@/lib/utils'

// Happy's entity palette WITHOUT its reds, oranges and browns: orange is spent
// only on "waiting on you" and red only on "failed" (DESIGN.md, the orange
// rule), so an avatar may never be mistaken for either.
const PALETTE = [
  '#955cdb', '#40a920', '#309eba', '#368ad1', '#c7508b', '#2d8659',
  '#6366f1', '#a855f7', '#0891b2', '#059669', '#7c3aed', '#0284c7',
]

/** djb2 with a 32-bit finaliser, so neighbouring seeds (two folders in one
 *  repo) land on unrelated colours. */
function hash(seed: string): number {
  let h = 5381
  for (let i = 0; i < seed.length; i++) h = (Math.imul(h, 33) + seed.charCodeAt(i)) >>> 0
  h ^= h >>> 16
  h = Math.imul(h, 0x85ebca6b)
  h ^= h >>> 13
  h = Math.imul(h, 0xc2b2ae35)
  h ^= h >>> 16
  return h >>> 0
}

const SIZE = {
  28: 'size-7 text-meta',
  40: 'size-10 text-body',
  56: 'size-14 text-title',
} as const

/** A project's face in a list: a squircle in a colour picked from `seed`
 *  (`machine_id + ':' + cwd`), with the project's first letter.
 *
 *  Decoration, `aria-hidden`: the project name is always written beside it. The
 *  same seed is the same colour on every screen and every reload. `faded` is
 *  the ended / Mac-offline row: grey and half strength, as Happy draws a
 *  session that is not live. The colour is an inline style because it is data,
 *  not a theme token - and the letter is white on every entry of the palette. */
export function ProjectAvatar({ seed, name, size = 40, faded = false }: {
  seed: string
  name: string
  size?: 28 | 40 | 56
  faded?: boolean
}) {
  const initial = Array.from(name.trim())[0]?.toUpperCase() ?? '?'
  return (
    <span
      aria-hidden="true"
      data-avatar=""
      style={{ backgroundColor: PALETTE[hash(seed) % PALETTE.length], color: '#ffffff' }}
      className={cn(
        'inline-flex shrink-0 select-none items-center justify-center rounded-[28%] font-semibold leading-none',
        SIZE[size],
        faded && 'opacity-50 grayscale',
      )}
    >
      {initial}
    </span>
  )
}
