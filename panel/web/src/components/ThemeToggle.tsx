// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/app/(app)/settings/appearance.tsx (MIT)

import { useState } from 'react'

import { Item, ItemGroup } from '@/components/ItemGroup'
import { applyTheme, readTheme, type ThemeChoice } from '@/lib/theme'

/** Three options, not a two-way switch. `system` is a real answer and the most
 *  common one - a switch would force the owner to pick a side at sunset. */
const OPTIONS: { choice: ThemeChoice; label: string }[] = [
  { choice: 'light', label: 'Light' },
  { choice: 'dark', label: 'Dark' },
  { choice: 'system', label: 'System' },
]

/** The planes of each theme, for the previews ONLY. A preview is a picture of
 *  the theme you are NOT in as much as the one you are, so it cannot read the
 *  live tokens - those follow `<html class="dark">`. These are index.css's
 *  literals (`--ground`, `--card`, `--border`, `--muted-foreground`,
 *  `--st-running-dot`) copied once; change them together. The lamp is the
 *  running blue, not the orange: nothing in a preview is waiting on you. */
const PLANES = {
  light: { ground: '0 0% 100%', surface: '240 8.3% 95.3%', border: '240 10.6% 90.8%', ink: '240 1.5% 39.4%', lamp: '211.7 75.7% 50%' },
  dark: { ground: '0 0% 0%', surface: '240 3.4% 11.4%', border: '240 1.8% 22.4%', ink: '240 3.5% 61%', lamp: '210.1 100% 52%' },
}

/** One theme drawn at 64x40: the ground, a card with a lamp and two lines of
 *  text on it, the corner of a second card below. */
function Scene({ theme }: { theme: 'light' | 'dark' }) {
  const c = PLANES[theme]
  const hsl = (v: string) => `hsl(${v})`
  return (
    <>
      <rect width="64" height="40" fill={hsl(c.ground)} />
      <rect x="6.5" y="6.5" width="51" height="17" rx="3.5" fill={hsl(c.surface)} stroke={hsl(c.border)} />
      <circle cx="13" cy="15" r="2.5" fill={hsl(c.lamp)} />
      <rect x="19" y="11.5" width="24" height="3" rx="1.5" fill={hsl(c.ink)} />
      <rect x="19" y="16.5" width="15" height="2.5" rx="1.25" fill={hsl(c.ink)} fillOpacity=".5" />
      <rect x="6.5" y="28.5" width="51" height="17" rx="3.5" fill={hsl(c.surface)} stroke={hsl(c.border)} />
    </>
  )
}

/** The preview beside each word. System is the two halves side by side, light
 *  on the left: a nested `<svg>` clips to its own viewport, so no clipPath id
 *  is needed. */
function Preview({ choice }: { choice: ThemeChoice }) {
  return (
    <svg viewBox="0 0 64 40" aria-hidden="true" className="h-7 w-11 shrink-0 overflow-hidden rounded-sm ring-1 ring-border">
      {choice === 'system' ? (
        <>
          <svg width="32" height="40" viewBox="0 0 32 40"><Scene theme="light" /></svg>
          <svg x="32" width="32" height="40" viewBox="32 0 32 40"><Scene theme="dark" /></svg>
        </>
      ) : (
        <Scene theme={choice} />
      )}
    </svg>
  )
}

/** The theme control on Settings: an "Appearance" group of three `Item`s, each
 *  a button with a small preview at its end and a check on the one in force.
 *
 *  Buttons with `aria-pressed`, not a radio group: the pressed state is what a
 *  screen reader and the tests both read, and a radio group would announce this
 *  as a required choice when it already has an answer. The preview is
 *  aria-hidden, so each button is named by its word alone - Light, Dark,
 *  System. Only one is ever pressed; that mutual exclusion is this component's
 *  job. */
export function ThemeToggle() {
  const [choice, setChoice] = useState<ThemeChoice>(readTheme)

  function pick(next: ThemeChoice) {
    applyTheme(next)
    setChoice(next)
  }

  return (
    <ItemGroup title="Appearance">
      {OPTIONS.map((option) => (
        <Item
          key={option.choice}
          title={option.label}
          right={<Preview choice={option.choice} />}
          selected={choice === option.choice}
          aria-pressed={choice === option.choice}
          onClick={() => pick(option.choice)}
        />
      ))}
    </ItemGroup>
  )
}
