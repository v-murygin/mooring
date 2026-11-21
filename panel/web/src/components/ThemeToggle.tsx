import { useState } from 'react'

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
 *  literals (`--ground`, `--surface`, `--border`, `--muted-foreground`,
 *  `--st-running`) copied once; change them together. The lamp is running cyan,
 *  not the signal magenta: nothing in a preview is waiting on you. */
const PLANES = {
  light: { ground: '225 25% 96%', surface: '0 0% 100%', border: '225 16% 87%', ink: '226 12% 38%', lamp: '196 90% 28%' },
  dark: { ground: '228 28% 7%', surface: '228 20% 12%', border: '228 14% 21%', ink: '226 14% 68%', lamp: '192 85% 58%' },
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

/** The preview above each word. System is the two halves side by side, light
 *  on the left: a nested `<svg>` clips to its own viewport, so no clipPath id
 *  is needed. */
function Preview({ choice }: { choice: ThemeChoice }) {
  return (
    <svg viewBox="0 0 64 40" aria-hidden="true" className="h-10 w-16 shrink-0 overflow-hidden rounded-sm ring-1 ring-border">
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

/** The theme control on Settings: three cards on a segmented track, each a
 *  64x40 preview above its word.
 *
 *  Buttons with `aria-pressed`, not a radio group: the pressed state is what a
 *  screen reader and the tests both read, and a radio group would announce this
 *  as a required choice when it already has an answer. The preview is
 *  aria-hidden, so each button is named by its word alone - Light, Dark,
 *  System - as it always was.
 *
 *  The pressed card is drawn like `Segmented`'s thumb (surface, a
 *  `border-strong` hairline, the word in the foreground), so the theme picker
 *  and the list filter read as one control. Only one card is ever pressed; that
 *  mutual exclusion is this component's job. */
export function ThemeToggle() {
  const [choice, setChoice] = useState<ThemeChoice>(readTheme)

  function pick(next: ThemeChoice) {
    applyTheme(next)
    setChoice(next)
  }

  return (
    <div role="group" aria-label="Theme" className="grid w-full max-w-md grid-cols-3 gap-1 rounded-lg bg-well p-1">
      {OPTIONS.map((option) => (
        <button
          key={option.choice}
          type="button"
          aria-pressed={choice === option.choice}
          onClick={() => pick(option.choice)}
          className="flex min-w-0 flex-col items-center gap-2 rounded-md px-2 pb-2 pt-2.5 text-meta font-medium text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background aria-pressed:bg-surface aria-pressed:text-foreground aria-pressed:shadow-sm aria-pressed:ring-1 aria-pressed:ring-inset aria-pressed:ring-border-strong"
        >
          <Preview choice={option.choice} />
          {option.label}
        </button>
      ))}
    </div>
  )
}
