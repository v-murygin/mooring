import { useState } from 'react'

import { Toggle } from '@/components/Toggle'
import { applyTheme, readTheme, type ThemeChoice } from '@/lib/theme'

/** Three options, not a two-way switch. `system` is a real answer and the most
 *  common one - a switch would force the owner to pick a side at sunset. */
const OPTIONS: { choice: ThemeChoice; label: string }[] = [
  { choice: 'light', label: 'Light' },
  { choice: 'dark', label: 'Dark' },
  { choice: 'system', label: 'System' },
]

/** The theme control, for the Panel section at the bottom of Settings.
 *
 *  Three `Toggle` pills rather than ui/toggle-group: the pressed state is what a
 *  screen reader and the tests both read, and a radio group would announce this
 *  as a required choice when it already has an answer.
 *
 *  The pressed styling lives in `Toggle`, not here. This used to carry its own
 *  copy of that class string, identical to the shared one character for
 *  character, which meant the next change to the pressed state would have
 *  landed in one file and left these three buttons behind.
 *
 *  Only one pill is ever pressed, which is the one thing `Toggle` does not
 *  enforce - it is a pressed/unpressed pill, and mutual exclusion is this
 *  component's job. `role="group"` and not `role="radiogroup"`, for the same
 *  reason the comment above gives. */
export function ThemeToggle() {
  const [choice, setChoice] = useState<ThemeChoice>(readTheme)

  function pick(next: ThemeChoice) {
    applyTheme(next)
    setChoice(next)
  }

  return (
    <div role="group" aria-label="Theme" className="flex flex-wrap gap-2">
      {OPTIONS.map((option) => (
        <Toggle
          key={option.choice}
          size="sm"
          pressed={choice === option.choice}
          onToggle={() => pick(option.choice)}
        >
          {option.label}
        </Toggle>
      ))}
    </div>
  )
}
