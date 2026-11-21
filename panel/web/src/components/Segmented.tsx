import type * as React from 'react'

/** One choice out of a few, drawn as a track with a thumb: the list filter
 *  (Active / Ended / All) and the theme picker.
 *
 *  Toggle's semantics, not a radio group: each option is a button with
 *  `aria-pressed`, named by its own label, so a caller that used to render a row
 *  of Toggles keeps every button name its tests read.
 *
 *  Happy's pill switcher: a round `well` track with a round `surface` thumb.
 *  The thumb keeps a `border-strong` hairline in both themes, which makes it
 *  the white key on the light track and a darker, ringed key on the dark one:
 *  separable either way without a `dark:` colour override. The pressed label
 *  also turns from muted to foreground, so the choice never rests on the fill
 *  alone. */
export function Segmented({ label, value, options, onChange }: {
  label: string
  value: string
  options: { value: string; label: React.ReactNode }[]
  onChange: (v: string) => void
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex max-w-full items-center gap-0.5 rounded-full bg-well p-0.5">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={option.value === value}
          onClick={() => onChange(option.value)}
          className="inline-flex h-8 min-w-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-full px-3 text-body font-medium text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background aria-pressed:bg-surface aria-pressed:text-foreground aria-pressed:shadow-sm aria-pressed:ring-1 aria-pressed:ring-inset aria-pressed:ring-border-strong coarse:h-11 [&_svg]:size-4 [&_svg]:shrink-0"
        >
          {option.label}
        </button>
      ))}
    </div>
  )
}
